"""Durable, idempotent PostgreSQL persistence for N-FP RPA fallback ingestion."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.authorization import ActorContext, AuthorizationRepository
from app.business_rules import RULE_CATALOG
from app.execution import PIPELINE_VERSION
from app.nfp_contract import NfpError, canonical, digest
from app.nfp_repository import (
    TransactionalImportRepository,
    _write_pipeline_artifacts,
)
from app.nfp_rpa_contract import RPA_ADAPTER, adapt_rpa_batch, rpa_pipeline_input
from app.nfp_storage import write_artifact
from app.nfp_sync import SyncRepository
from app.pipeline import run_pipeline_batch


class NfpRpaRepository:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    def connect(self) -> psycopg.Connection:
        return psycopg.connect(self.database_url, row_factory=dict_row)

    @staticmethod
    def _lock_idempotency(
        c: psycopg.Connection, organization_id: UUID, idempotency_key: UUID
    ) -> None:
        c.execute(
            "SELECT pg_advisory_xact_lock("
            "234, hashtext('rpa_idem:' || %s || ':' || %s))",
            (str(organization_id), str(idempotency_key)),
        )

    @staticmethod
    def _lock_publication(
        c: psycopg.Connection, organization_id: UUID, fingerprint: str
    ) -> None:
        c.execute(
            "SELECT pg_advisory_xact_lock("
            "234, hashtext('rpa_pub:' || %s || ':' || %s))",
            (str(organization_id), fingerprint),
        )

    def _assert_live_authorization(
        self,
        c: psycopg.Connection,
        *,
        organization_id: UUID,
        user_id: UUID,
        session_id: UUID,
        correlation_id: UUID,
        sync_run_id: UUID | None,
        now: datetime,
    ) -> ActorContext:
        active_org = c.execute(
            "SELECT 1 FROM synergia.iam_organizations WHERE id=%s AND is_active",
            (organization_id,),
        ).fetchone()
        if active_org is None:
            raise NfpError("nfp_delegation_revoked")
        if sync_run_id is not None:
            setting = c.execute(
                """SELECT s.* FROM synergia.nfp_sync_settings s
                JOIN synergia.nfp_sync_runs r
                  ON r.organization_id = s.organization_id AND r.revision = s.revision
                JOIN synergia.iam_organizations o
                  ON o.id = s.organization_id AND o.is_active
                WHERE r.id = %s AND r.state = 'running' AND s.enabled
                FOR SHARE OF s, r""",
                (sync_run_id,),
            ).fetchone()
            if setting is None:
                raise NfpError("nfp_delegation_revoked")
            delegated = SyncRepository(self.database_url).delegation(setting, now)
            if delegated is None:
                raise NfpError("nfp_delegation_revoked")
            return ActorContext(
                user_id=delegated.user_id,
                session_id=delegated.session_id,
                token_id=None,
                permissions=delegated.permissions,
                correlation_id=correlation_id,
            )
        grants = AuthorizationRepository(self.database_url).delegated_permissions(
            user_id, now
        )
        live_actor = ActorContext(
            user_id=user_id,
            session_id=session_id,
            token_id=None,
            permissions=grants or {},
            correlation_id=correlation_id,
        )
        if not live_actor.allows("import.create", organization_id):
            raise NfpError("nfp_delegation_revoked")
        return live_actor

    def revalidate_collection_actor(
        self, collection: dict[str, Any], now: datetime | None = None
    ) -> ActorContext:
        ts = now or datetime.now(UTC)
        with self.connect() as c:
            return self._assert_live_authorization(
                c,
                organization_id=UUID(str(collection["organization_id"])),
                user_id=UUID(str(collection["requested_by"])),
                session_id=UUID(str(collection["session_id"])),
                correlation_id=UUID(str(collection["correlation_id"])),
                sync_run_id=(
                    UUID(str(collection["sync_run_id"]))
                    if collection.get("sync_run_id")
                    else None
                ),
                now=ts,
            )

    def _event(
        self,
        connection: psycopg.Connection,
        collection: dict[str, Any],
        action: str,
        *,
        record_count: int | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "collection_id": str(collection["id"]),
            "transport": "rpa",
        }
        if record_count is not None:
            payload["record_count"] = int(record_count)
        connection.execute(
            """INSERT INTO synergia.identity_access_events (
                event_key, actor_user_id, session_id,
                organization_id, entity_type, entity_id,
                correlation_id, payload
            ) VALUES (%s, %s, %s, %s, 'nfp_collection', %s, %s, %s)""",
            (
                f"nfp.{action}",
                collection["requested_by"],
                collection["session_id"],
                collection["organization_id"],
                str(collection["id"]),
                collection["correlation_id"],
                Jsonb(payload),
            ),
        )

    def ingest(
        self,
        *,
        actor: ActorContext,
        organization_id: UUID,
        idempotency_key: UUID,
        reference_date: date,
        batch: dict[str, Any],
        storage_root: Path,
        sync_run_id: UUID | None = None,
        revalidate_actor: bool = False,
    ) -> dict[str, Any]:
        if not actor.allows("import.create", organization_id):
            raise NfpError("nfp_access_denied")

        reconciled = adapt_rpa_batch(batch, reference_date)
        fingerprint = digest(
            {
                "transport": "rpa",
                "adapter": RPA_ADAPTER,
                "organization_id": str(organization_id),
                "pipeline": PIPELINE_VERSION,
                "rules": RULE_CATALOG["version"],
                "versions": reconciled["versions"],
                "accepted": [item["values"] for item in reconciled["accepted"]],
                "rejected": sorted(
                    [
                        {
                            "code": item["code"],
                            "organizations": sorted(
                                {orig["organization"] for orig in item["origins"]}
                            ),
                        }
                        for item in reconciled["rejected"]
                    ],
                    key=canonical,
                ),
            }
        )
        request_hash = digest(
            {
                "transport": "rpa",
                "adapter": RPA_ADAPTER,
                "organization_id": str(organization_id),
                "reference_date": reference_date.isoformat(),
                "source_digests": reconciled["source_digests"],
                "fingerprint": fingerprint,
            }
        )

        with self.connect() as c:
            if revalidate_actor or sync_run_id is not None:
                actor = self._assert_live_authorization(
                    c,
                    organization_id=organization_id,
                    user_id=actor.user_id,
                    session_id=actor.session_id,
                    correlation_id=actor.correlation_id,
                    sync_run_id=sync_run_id,
                    now=datetime.now(UTC),
                )
            else:
                active_org = c.execute(
                    "SELECT 1 FROM synergia.iam_organizations "
                    "WHERE id=%s AND is_active",
                    (organization_id,),
                ).fetchone()
                if active_org is None:
                    raise NfpError("nfp_access_denied")

            self._lock_idempotency(c, organization_id, idempotency_key)
            collection_id = uuid4()
            discovery_sha = digest(reconciled["requested_plants"])
            # Keep sync_run_id NULL on the fallback row so it never collides
            # with unique index nfp_sync_day(sync_run_id, from_date).
            # Authorization and sync-revision locking were enforced above.
            inserted = c.execute(
                """INSERT INTO synergia.nfp_collections (
                    id, organization_id, requested_by, session_id,
                    correlation_id, executor, idempotency_key, request_hash,
                    from_date, to_date, state, adapter_version,
                    pipeline_version, rule_catalog_version,
                    organizations, discovery_sha256
                ) VALUES (
                    %s, %s, %s, %s, %s, 'nfp-rpa:fallback', %s, %s,
                    %s, %s, 'processing', %s, %s, %s, %s, %s
                ) ON CONFLICT (organization_id, idempotency_key) DO NOTHING
                RETURNING *""",
                (
                    collection_id,
                    organization_id,
                    actor.user_id,
                    actor.session_id,
                    actor.correlation_id,
                    idempotency_key,
                    request_hash,
                    reference_date,
                    reference_date,
                    RPA_ADAPTER,
                    PIPELINE_VERSION,
                    RULE_CATALOG["version"],
                    Jsonb(reconciled["requested_plants"]),
                    discovery_sha,
                ),
            ).fetchone()
            if inserted is None:
                existing = c.execute(
                    """SELECT * FROM synergia.nfp_collections
                    WHERE organization_id=%s AND idempotency_key=%s""",
                    (organization_id, idempotency_key),
                ).fetchone()
                if existing["request_hash"] != request_hash:
                    raise NfpError("nfp_idempotency_conflict")
                return {
                    "collection_id": existing["id"],
                    "execution_id": existing["execution_id"],
                    "state": existing["state"],
                    "reused_execution": True,
                    "accepted": existing["accepted"],
                    "rejected": existing["rejected"],
                    "duplicates": existing["duplicates"],
                    "warnings": reconciled["warnings"],
                    "requested_plants": reconciled["requested_plants"],
                }
            collection = inserted

            self._lock_publication(c, organization_id, fingerprint)
            previous = c.execute(
                """SELECT execution_id FROM synergia.nfp_publications
                WHERE organization_id=%s AND fingerprint=%s""",
                (organization_id, fingerprint),
            ).fetchone()

            reused_execution = previous is not None
            if previous is not None:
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
                    "nfp-rpa:fallback",
                    organization_id=organization_id,
                    user_id=actor.user_id,
                    session_id=actor.session_id,
                    pipeline_version=PIPELINE_VERSION,
                    rule_catalog_version=RULE_CATALOG["version"],
                )
                directory = storage_root / "accepted" / "N-FP" / execution_id
                directory.mkdir(parents=True, mode=0o700, exist_ok=True)
                manifest = {
                    "transport": "rpa",
                    "adapter": RPA_ADAPTER,
                    "reference_date": reference_date.isoformat(),
                    "reconciled": reconciled,
                }
                key, _ = write_artifact(
                    storage_root,
                    manifest,
                    prefix=f"accepted/N-FP/{execution_id}",
                )
                file_id, _ = repo.claim_file(
                    execution_id,
                    file_name="nfp-rpa.json",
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
                    inputs=[rpa_pipeline_input(reconciled, file_id)],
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
                        """INSERT INTO synergia.nfp_plan_buckets (
                            execution_id, source_file_id, collection_id,
                            identity_sha256, plant, target_id, demand_id,
                            workorder_number, production_line, day, quantity,
                            source_values, origins
                        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (
                            execution_id,
                            file_id,
                            collection_id,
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
                    """INSERT INTO synergia.nfp_publications (
                        organization_id, fingerprint, collection_id, execution_id
                    ) VALUES (%s, %s, %s, %s)
                    ON CONFLICT (organization_id, fingerprint) DO NOTHING""",
                    (organization_id, fingerprint, collection_id, execution_id),
                )

            c.execute(
                """UPDATE synergia.nfp_collections
                SET execution_id=%s, state=%s, accepted=%s, rejected=%s,
                    duplicates=%s, error_code=NULL,
                    updated_at=clock_timestamp(), finished_at=clock_timestamp()
                WHERE id=%s""",
                (
                    execution_id,
                    state,
                    len(reconciled["accepted"]),
                    len(reconciled["rejected"]),
                    reconciled["duplicates"],
                    collection_id,
                ),
            )
            self._event(
                c,
                collection,
                "rpa_ingested",
                record_count=len(reconciled["accepted"]),
            )
            self._event(
                c,
                collection,
                "completed",
                record_count=len(reconciled["accepted"]),
            )

        return {
            "collection_id": collection_id,
            "execution_id": execution_id,
            "state": state,
            "reused_execution": reused_execution,
            "accepted": len(reconciled["accepted"]),
            "rejected": len(reconciled["rejected"]),
            "duplicates": reconciled["duplicates"],
            "warnings": reconciled["warnings"],
            "requested_plants": reconciled["requested_plants"],
        }

    def enqueue_manual(
        self,
        *,
        actor: ActorContext,
        organization_id: UUID,
        idempotency_key: UUID,
        reference_date: date,
    ) -> dict[str, Any]:
        if not actor.allows("import.create", organization_id):
            raise NfpError("nfp_access_denied")
        request_hash = digest(
            {
                "transport": "rpa_manual_trigger",
                "adapter": RPA_ADAPTER,
                "organization_id": str(organization_id),
                "reference_date": reference_date.isoformat(),
            }
        )
        with self.connect() as c:
            active_org = c.execute(
                "SELECT 1 FROM synergia.iam_organizations WHERE id=%s AND is_active",
                (organization_id,),
            ).fetchone()
            if active_org is None:
                raise NfpError("nfp_access_denied")
            self._lock_idempotency(c, organization_id, idempotency_key)
            collection_id = uuid4()
            inserted = c.execute(
                """INSERT INTO synergia.nfp_collections (
                    id, organization_id, requested_by, session_id,
                    correlation_id, executor, idempotency_key, request_hash,
                    from_date, to_date, state, adapter_version,
                    pipeline_version, rule_catalog_version
                ) VALUES (
                    %s, %s, %s, %s, %s, 'nfp-rpa:fallback', %s, %s,
                    %s, %s, 'queued', %s, %s, %s
                ) ON CONFLICT (organization_id, idempotency_key) DO NOTHING
                RETURNING *""",
                (
                    collection_id,
                    organization_id,
                    actor.user_id,
                    actor.session_id,
                    actor.correlation_id,
                    idempotency_key,
                    request_hash,
                    reference_date,
                    reference_date,
                    RPA_ADAPTER,
                    PIPELINE_VERSION,
                    RULE_CATALOG["version"],
                ),
            ).fetchone()
            if inserted is None:
                existing = c.execute(
                    """SELECT * FROM synergia.nfp_collections
                    WHERE organization_id=%s AND idempotency_key=%s""",
                    (organization_id, idempotency_key),
                ).fetchone()
                if existing["request_hash"] != request_hash:
                    raise NfpError("nfp_idempotency_conflict")
                return {
                    "collection_id": existing["id"],
                    "state": existing["state"],
                }
            self._event(c, inserted, "rpa_manual_queued")
        return {"collection_id": collection_id, "state": "queued"}

    def complete_queued(
        self,
        *,
        collection: dict[str, Any],
        batch: dict[str, Any],
        storage_root: Path,
    ) -> str:
        organization_id = UUID(str(collection["organization_id"]))
        collection_id = UUID(str(collection["id"]))
        sync_run_id = (
            UUID(str(collection["sync_run_id"]))
            if collection.get("sync_run_id")
            else None
        )
        ref_date = collection["to_date"]
        if isinstance(ref_date, str):
            ref_date = date.fromisoformat(ref_date)
        reconciled = adapt_rpa_batch(batch, ref_date)
        fingerprint = digest(
            {
                "transport": "rpa",
                "adapter": RPA_ADAPTER,
                "organization_id": str(organization_id),
                "pipeline": PIPELINE_VERSION,
                "rules": RULE_CATALOG["version"],
                "versions": reconciled["versions"],
                "accepted": [item["values"] for item in reconciled["accepted"]],
                "rejected": sorted(
                    [
                        {
                            "code": item["code"],
                            "organizations": sorted(
                                {orig["organization"] for orig in item["origins"]}
                            ),
                        }
                        for item in reconciled["rejected"]
                    ],
                    key=canonical,
                ),
            }
        )
        with self.connect() as c:
            self._assert_live_authorization(
                c,
                organization_id=organization_id,
                user_id=UUID(str(collection["requested_by"])),
                session_id=UUID(str(collection["session_id"])),
                correlation_id=UUID(str(collection["correlation_id"])),
                sync_run_id=sync_run_id,
                now=datetime.now(UTC),
            )
            self._lock_publication(c, organization_id, fingerprint)
            previous = c.execute(
                """SELECT execution_id FROM synergia.nfp_publications
                WHERE organization_id=%s AND fingerprint=%s""",
                (organization_id, fingerprint),
            ).fetchone()
            if previous is not None:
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
                    "nfp-rpa:fallback",
                    organization_id=organization_id,
                    user_id=collection["requested_by"],
                    session_id=collection["session_id"],
                    pipeline_version=PIPELINE_VERSION,
                    rule_catalog_version=RULE_CATALOG["version"],
                )
                directory = storage_root / "accepted" / "N-FP" / execution_id
                directory.mkdir(parents=True, mode=0o700, exist_ok=True)
                manifest = {
                    "transport": "rpa",
                    "adapter": RPA_ADAPTER,
                    "reference_date": ref_date.isoformat(),
                    "reconciled": reconciled,
                }
                key, _ = write_artifact(
                    storage_root,
                    manifest,
                    prefix=f"accepted/N-FP/{execution_id}",
                )
                file_id, _ = repo.claim_file(
                    execution_id,
                    file_name="nfp-rpa.json",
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
                    inputs=[rpa_pipeline_input(reconciled, file_id)],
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
                        """INSERT INTO synergia.nfp_plan_buckets (
                            execution_id, source_file_id, collection_id,
                            identity_sha256, plant, target_id, demand_id,
                            workorder_number, production_line, day, quantity,
                            source_values, origins
                        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (
                            execution_id,
                            file_id,
                            collection_id,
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
                    """INSERT INTO synergia.nfp_publications (
                        organization_id, fingerprint, collection_id, execution_id
                    ) VALUES (%s, %s, %s, %s)
                    ON CONFLICT (organization_id, fingerprint) DO NOTHING""",
                    (organization_id, fingerprint, collection_id, execution_id),
                )
            c.execute(
                """UPDATE synergia.nfp_collections
                SET execution_id=%s, state=%s, accepted=%s, rejected=%s,
                    duplicates=%s, organizations=%s, discovery_sha256=%s,
                    error_code=NULL, updated_at=clock_timestamp(),
                    finished_at=clock_timestamp()
                WHERE id=%s""",
                (
                    execution_id,
                    state,
                    len(reconciled["accepted"]),
                    len(reconciled["rejected"]),
                    reconciled["duplicates"],
                    Jsonb(reconciled["requested_plants"]),
                    digest(reconciled["requested_plants"]),
                    collection_id,
                ),
            )
            self._event(
                c,
                collection,
                "rpa_ingested",
                record_count=len(reconciled["accepted"]),
            )
            self._event(
                c,
                collection,
                "completed",
                record_count=len(reconciled["accepted"]),
            )
        return execution_id
