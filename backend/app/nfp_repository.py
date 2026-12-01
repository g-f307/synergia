"""Durable queue and atomic publication, sharing the existing import pipeline."""
# SQL blocks retain aligned statements for review.
# ruff: noqa: E501

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.business_rules import RULE_CATALOG
from app.execution import PIPELINE_VERSION
from app.imports import PostgresImportRepository, _write_pipeline_artifacts
from app.nfp_contract import (
    VERSION,
    NfpError,
    canonical,
    digest,
    pipeline_input,
    plan_filters,
)
from app.pipeline import run_pipeline_batch

TERMINAL = {"completed", "completed_with_errors", "validation_failed"}


class TransactionalImportRepository(PostgresImportRepository):
    def __init__(self, database_url, connection):
        super().__init__(database_url)
        self.connection = connection

    @contextmanager
    def _connect(self):
        with self.connection.transaction():
            yield self.connection


class NfpRepository:
    def __init__(self, database_url: str):
        self.database_url = database_url

    def connect(self, **options):
        return psycopg.connect(self.database_url, row_factory=dict_row, **options)

    def event(self, c, collection, action, **counts):
        payload = {
            k: v
            for k, v in counts.items()
            if k in {"record_count", "attempt_number", "duration_ms", "error_code"}
        }
        c.execute(
            """INSERT INTO synergia.identity_access_events
            (event_key,actor_user_id,session_id,organization_id,entity_type,
             entity_id,correlation_id,payload)
            VALUES (%s,%s,%s,%s,'nfp_collection',%s,%s,%s)""",
            (
                "nfp." + action,
                collection["requested_by"],
                collection["session_id"],
                collection["organization_id"],
                str(collection["id"]),
                collection["correlation_id"],
                Jsonb(payload),
            ),
        )

    def create(
        self,
        *,
        actor,
        organization_id,
        from_date,
        to_date,
        idempotency_key,
        max_days=7,
        replay_of=None,
    ):
        if not actor.allows("import.create", organization_id):
            raise NfpError("nfp_access_denied")
        if (
            not isinstance(from_date, date)
            or not isinstance(to_date, date)
            or not 0 <= (to_date - from_date).days < min(max_days, 7)
        ):
            raise NfpError("nfp_invalid_period")
        request_hash = digest(
            {
                "from": str(from_date),
                "to": str(to_date),
                "contract": VERSION,
                "replay": str(replay_of),
            }
        )
        with self.connect() as c:
            if (
                c.execute(
                    "SELECT 1 FROM synergia.iam_organizations WHERE id=%s AND is_active",
                    (organization_id,),
                ).fetchone()
                is None
            ):
                raise NfpError("nfp_access_denied")
            inserted = c.execute(
                """INSERT INTO synergia.nfp_collections
                (id,organization_id,requested_by,session_id,correlation_id,
                 idempotency_key,request_hash,from_date,to_date,pipeline_version,
                 rule_catalog_version,replay_of)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (organization_id,idempotency_key) DO NOTHING RETURNING *""",
                (
                    uuid4(),
                    organization_id,
                    actor.user_id,
                    actor.session_id,
                    actor.correlation_id,
                    idempotency_key,
                    request_hash,
                    from_date,
                    to_date,
                    PIPELINE_VERSION,
                    RULE_CATALOG["version"],
                    replay_of,
                ),
            ).fetchone()
            existing = (
                inserted
                or c.execute(
                    "SELECT * FROM synergia.nfp_collections WHERE organization_id=%s AND idempotency_key=%s",
                    (organization_id, idempotency_key),
                ).fetchone()
            )
            if existing["request_hash"] != request_hash:
                raise NfpError("nfp_idempotency_conflict")
            if inserted:
                self.event(c, existing, "requested")
            return existing

    def get(self, collection_id, scopes):
        with self.connect() as c:
            row = c.execute(
                """SELECT * FROM synergia.nfp_collections
                WHERE id=%s AND (%s OR organization_id=ANY(%s))""",
                (collection_id, scopes is None, list(scopes or [])),
            ).fetchone()
            if row is None:
                return None
            units = c.execute(
                """SELECT external_organization,day,state,attempts,
                row_count,error_code,plan_version,duration_ms FROM synergia.nfp_collection_units
                WHERE collection_id=%s ORDER BY external_organization,day""",
                (collection_id,),
            ).fetchall()
            row.update(
                units=units,
                units_expected=len(units),
                units_done=sum(u["state"] == "done" for u in units),
                units_empty=sum(
                    u["state"] == "done" and u["row_count"] == 0 for u in units
                ),
                units_failed=sum(u["state"] == "failed" for u in units),
            )
            return row

    def resume(self, collection_id, actor):
        with self.connect() as c:
            row = c.execute(
                "SELECT * FROM synergia.nfp_collections WHERE id=%s FOR UPDATE",
                (collection_id,),
            ).fetchone()
            if row is None or not actor.allows("import.create", row["organization_id"]):
                raise NfpError("nfp_not_found")
            if row["state"] != "incomplete" or row["error_code"] in {
                "nfp_version_changed",
                "nfp_artifact_integrity",
                "nfp_contract_version",
            }:
                raise NfpError("nfp_not_resumable")
            c.execute(
                """UPDATE synergia.nfp_collection_units SET state='pending',
                budget_used=0,error_code=NULL WHERE collection_id=%s AND state<>'done'""",
                (collection_id,),
            )
            c.execute(
                "UPDATE synergia.nfp_collections SET state='queued',error_code=NULL,discovery_budget_used=0,updated_at=clock_timestamp() WHERE id=%s",
                (collection_id,),
            )
            self.event(c, row, "resumed")
        return self.get(collection_id, actor.scope_filter("import.create"))

    def replay(self, collection_id, actor, idempotency_key):
        row = self.get(collection_id, actor.scope_filter("execution.reprocess"))
        if row is None or not actor.allows(
            "execution.reprocess", row["organization_id"]
        ):
            raise NfpError("nfp_not_found")
        if row.get("executor") == "nfp-rpa:fallback":
            raise NfpError("nfp_replay_not_supported")
        if row["state"] not in TERMINAL:
            raise NfpError("nfp_not_resumable")
        replay = self.create(
            actor=actor,
            organization_id=row["organization_id"],
            from_date=row["from_date"],
            to_date=row["to_date"],
            idempotency_key=idempotency_key,
            replay_of=row["id"],
        )
        # Worker copies references under its global collector lock, not in memory.
        return replay

    def discover(self, collection, codes, sha256):
        with self.connect() as c:
            c.execute(
                "UPDATE synergia.nfp_collections SET organizations=%s,discovery_sha256=%s WHERE id=%s AND organizations IS NULL",
                (Jsonb(codes), sha256, collection["id"]),
            )
            day = collection["from_date"]
            while day <= collection["to_date"]:
                for code in codes:
                    c.execute(
                        """INSERT INTO synergia.nfp_collection_units
                        (collection_id,external_organization,day,query_fingerprint)
                        VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                        (collection["id"], code, day, digest(plan_filters(code, day))),
                    )
                day += timedelta(days=1)
            self.event(c, collection, "discovered", record_count=len(codes))

    def set_incomplete(self, collection, code):
        with self.connect() as c:
            c.execute(
                "UPDATE synergia.nfp_collections SET state='incomplete',error_code=%s,updated_at=clock_timestamp() WHERE id=%s",
                (code, collection["id"]),
            )
            self.event(c, collection, "failed", error_code=code)

    def publish(self, collection, reconciled, root):
        fingerprint = digest(
            {
                "adapter": VERSION,
                "period": [str(collection["from_date"]), str(collection["to_date"])],
                "pipeline": collection["pipeline_version"],
                "rules": collection["rule_catalog_version"],
                "versions": reconciled["versions"],
                "accepted": [x["values"] for x in reconciled["accepted"]],
                "rejected": sorted(
                    [
                        {
                            "code": x["code"],
                            "organizations": sorted(
                                {o["organization"] for o in x["origins"]}
                            ),
                        }
                        for x in reconciled["rejected"]
                    ],
                    key=canonical,
                ),
            }
        )
        with self.connect() as c:
            if collection.get('sync_run_id'):
                # Serialize publication with disabling/reconfiguring this destination.
                setting = c.execute('''SELECT s.organization_id FROM synergia.nfp_sync_settings s
                    JOIN synergia.nfp_sync_runs r ON r.organization_id=s.organization_id AND r.revision=s.revision
                    WHERE r.id=%s AND r.state='running' AND s.enabled FOR SHARE OF s,r''',
                    (collection['sync_run_id'],)).fetchone()
                if setting is None:
                    raise NfpError('nfp_delegation_revoked')
            previous = c.execute(
                "SELECT execution_id FROM synergia.nfp_publications WHERE organization_id=%s AND fingerprint=%s",
                (collection["organization_id"], fingerprint),
            ).fetchone()
            if previous:
                execution_id = previous["execution_id"]
                state = c.execute(
                    "SELECT status FROM synergia.executions WHERE id=%s",
                    (execution_id,),
                ).fetchone()["status"]
            else:
                execution_id = str(uuid4())
                repo = TransactionalImportRepository(self.database_url, c)
                repo.start(
                    execution_id,
                    "N-FP",
                    "technical",
                    "nfp-worker:delegated",
                    organization_id=collection["organization_id"],
                    user_id=collection["requested_by"],
                    session_id=collection["session_id"],
                    pipeline_version=collection["pipeline_version"],
                    rule_catalog_version=collection["rule_catalog_version"],
                )
                directory = root / "accepted" / "N-FP" / execution_id
                directory.mkdir(parents=True, mode=0o700, exist_ok=True)
                manifest = {
                    "transport": "api",
                    "adapter": VERSION,
                    "reconciled": reconciled,
                }
                from app.nfp_storage import write_artifact

                key, _ = write_artifact(
                    root, manifest, prefix=f"accepted/N-FP/{execution_id}"
                )
                file_id, _ = repo.claim_file(
                    execution_id,
                    file_name="nfp-api.json",
                    extension="json",
                    size_bytes=len(canonical(manifest)),
                    digest=digest(manifest),
                    media_type="application/json",
                    detected_media_type="application/json",
                    storage_key=key,
                    source="N-FP",
                )
                run_pipeline_batch(
                    execution_id=execution_id,
                    inputs=[pipeline_input(reconciled, file_id)],
                    repository=repo,
                    classified_at=datetime.now(UTC).isoformat(),
                    prepare_commit=lambda result: _write_pipeline_artifacts(
                        directory, result
                    ),
                )
                state = c.execute(
                    "SELECT status FROM synergia.executions WHERE id=%s",
                    (execution_id,),
                ).fetchone()["status"]
                for item in reconciled["accepted"]:
                    v = item["values"]
                    c.execute(
                        """INSERT INTO synergia.nfp_plan_buckets
                        (execution_id,source_file_id,collection_id,identity_sha256,
                         plant,target_id,demand_id,workorder_number,production_line,
                         day,quantity,source_values,origins)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (
                            execution_id,
                            file_id,
                            collection["id"],
                            digest(item["identity"]),
                            v["plant"],
                            v["nfp_target_id"],
                            v["demand_id"],
                            v["workorder_number"],
                            v["production_line"],
                            v["bucket_date"],
                            v["nfp_daily_quantity"],
                            Jsonb(v),
                            Jsonb(item["origins"]),
                        ),
                    )
                c.execute(
                    "INSERT INTO synergia.nfp_publications (organization_id,fingerprint,collection_id,execution_id) VALUES (%s,%s,%s,%s)",
                    (
                        collection["organization_id"],
                        fingerprint,
                        collection["id"],
                        execution_id,
                    ),
                )
            c.execute(
                """UPDATE synergia.nfp_collections SET execution_id=%s,state=%s,
                accepted=%s,rejected=%s,duplicates=%s,error_code=NULL,
                updated_at=clock_timestamp(),finished_at=clock_timestamp() WHERE id=%s""",
                (
                    execution_id,
                    state,
                    len(reconciled["accepted"]),
                    len(reconciled["rejected"]),
                    reconciled["duplicates"],
                    collection["id"],
                ),
            )
            for key, action in (
                ("duplicates", "duplicates_reconciled"),
                ("rejected", "records_rejected"),
            ):
                count = reconciled[key] if key == "duplicates" else len(reconciled[key])
                if count:
                    self.event(c, collection, action, record_count=count)
            self.event(
                c, collection, "completed", record_count=len(reconciled["accepted"])
            )
        return execution_id
