"""Transactional PostgreSQL persistence, sync settings, and atomic publication for
GMES/OQC."""

from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.authorization import ActorContext, AuthorizationRepository
from app.business_rules import RULE_CATALOG
from app.execution import PIPELINE_VERSION
from app.gmes_contract import (
    GMES_CONTRACT_VERSION,
    GmesError,
    calendar_month_window,
    digest,
)
from app.gmes_reconciliation import ReconciliationResult
from app.gmes_storage import read_gmes_artifact, write_gmes_artifact
from app.nfp_repository import (
    TransactionalImportRepository,
    _write_pipeline_artifacts,
)
from app.pipeline import read_source, run_pipeline
from app.total_decision_spec import SOURCE as TOTAL_DECISION_SOURCE

GMES_ADAPTER_VERSION = "total_decision@1.0.0"
TERMINAL_COLLECTION_STATES = (
    "cancelled",
    "completed",
    "completed_with_errors",
    "validation_failed",
    "incomplete",
)
MAX_RECOVERY_ATTEMPTS = 3


def _canonical_fact_payload(fact: Any) -> dict[str, Any]:
    def _dec(v: Any) -> str | None:
        if v is None:
            return None
        normalized = v.normalize()
        if normalized == 0:
            return "0"
        return format(normalized, "f")

    return {
        "identity_sha256": fact.identity_sha256,
        "external_organization": fact.external_organization,
        "schedule_group_name": fact.schedule_group_name,
        "wip_line_code": fact.wip_line_code,
        "workorder_id": fact.workorder_id,
        "workorder_number": fact.workorder_number,
        "model_name": fact.model_name,
        "suffix_name": fact.suffix_name,
        "wo_qty": _dec(fact.wo_qty),
        "plan_qty": _dec(fact.plan_qty),
        "finish_qty": _dec(fact.finish_qty),
        "complete_qty": _dec(fact.complete_qty),
        "wo_result_qty": _dec(fact.wo_result_qty),
        "oqc_rslt_raw": fact.oqc_rslt_raw,
        "oqc_ok_qty": _dec(fact.oqc_ok_qty),
        "oqc_hold_qty": _dec(fact.oqc_hold_qty),
        "oqc_ng_qty": _dec(fact.oqc_ng_qty),
        "oqc_rework_qty": _dec(fact.oqc_rework_qty),
        "wms_transfer_qty": _dec(fact.wms_transfer_qty),
        "erp_transfer_qty": _dec(fact.erp_transfer_qty),
        "reconciliation_status": fact.reconciliation_status,
    }


def _compute_next_run(timezone_name: str, daily_time: str, now: datetime) -> datetime:
    try:
        tz = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError:
        raise GmesError("gmes_configuration", "Fuso horário IANA inválido.") from None
    reference = now.astimezone(UTC)
    hour, minute = (int(part) for part in daily_time.split(":"))
    local_now = reference.astimezone(tz)
    candidate = datetime.combine(local_now.date(), time(hour, minute), tzinfo=tz)
    if candidate.astimezone(UTC) <= reference:
        candidate = datetime.combine(
            local_now.date() + timedelta(days=1), time(hour, minute), tzinfo=tz
        )
    return candidate.astimezone(UTC)


class GmesRepository:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    def connect(self) -> psycopg.Connection:
        return psycopg.connect(self.database_url, row_factory=dict_row)

    @staticmethod
    def _lock_idempotency(
        c: psycopg.Connection, organization_id: UUID, idempotency_key: UUID
    ) -> None:
        c.execute(
            (
                "SELECT pg_advisory_xact_lock(249, hashtext('gmes_idem:' || %s || ':' "
                "|| %s))"
            ),
            (str(organization_id), str(idempotency_key)),
        )

    @staticmethod
    def _lock_publication(
        c: psycopg.Connection, organization_id: UUID, fingerprint: str
    ) -> None:
        c.execute(
            (
                "SELECT pg_advisory_xact_lock(249, hashtext('gmes_pub:' || %s || ':' "
                "|| %s))"
            ),
            (str(organization_id), fingerprint),
        )

    def _audit(
        self,
        c: psycopg.Connection,
        *,
        action: str,
        actor_user_id: UUID,
        session_id: UUID,
        organization_id: UUID,
        entity_id: str,
        correlation_id: UUID,
        payload: dict[str, Any] | None = None,
    ) -> None:
        c.execute(
            """INSERT INTO synergia.identity_access_events (
                event_key, actor_user_id, session_id,
                organization_id, entity_type, entity_id,
                correlation_id, payload
            ) VALUES (%s, %s, %s, %s, 'gmes_collection', %s, %s, %s)""",
            (
                f"gmes.{action}",
                actor_user_id,
                session_id,
                organization_id,
                entity_id,
                correlation_id,
                Jsonb(payload or {}),
            ),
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
            "SELECT 1 FROM synergia.iam_organizations WHERE id = %s AND is_active",
            (organization_id,),
        ).fetchone()
        if active_org is None:
            raise GmesError("gmes_delegation_revoked")
        if sync_run_id is not None:
            setting = c.execute(
                """SELECT s.* FROM synergia.gmes_sync_settings s
                JOIN synergia.gmes_sync_runs r
                  ON r.organization_id = s.organization_id AND r.revision = s.revision
                JOIN synergia.iam_organizations o
                  ON o.id = s.organization_id AND o.is_active
                WHERE r.id = %s AND r.state = 'running' AND s.enabled
                FOR SHARE OF s, r""",
                (sync_run_id,),
            ).fetchone()
            if setting is None:
                raise GmesError("gmes_delegation_revoked")
            user_id = setting["configured_by"]
            session_id = setting["session_id"]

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
            raise GmesError("gmes_delegation_revoked")
        if sync_run_id is not None and not live_actor.allows(
            "import.read", organization_id
        ):
            raise GmesError("gmes_delegation_revoked")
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
                sync_run_id=UUID(str(collection["sync_run_id"]))
                if collection.get("sync_run_id")
                else None,
                now=ts,
            )

    # --- Synchronization settings & runs ---

    def get_sync_status(
        self, organization_id: UUID, now: datetime | None = None
    ) -> dict[str, Any]:
        ts = now or datetime.now(UTC)
        with self.connect() as c:
            setting = c.execute(
                "SELECT * FROM synergia.gmes_sync_settings WHERE organization_id = %s",
                (organization_id,),
            ).fetchone()
            tz_name = setting["timezone"] if setting else "America/Manaus"
            try:
                local_today = ts.astimezone(ZoneInfo(tz_name)).date()
            except ZoneInfoNotFoundError:
                local_today = ts.date()
            win_from, win_to = calendar_month_window(local_today)

            active_run = c.execute(
                """SELECT * FROM synergia.gmes_sync_runs
                WHERE organization_id = %s AND state = 'running'
                ORDER BY created_at DESC LIMIT 1""",
                (organization_id,),
            ).fetchone()
            last_collection = c.execute(
                """SELECT * FROM synergia.gmes_collections
                WHERE organization_id = %s
                ORDER BY created_at DESC, id DESC LIMIT 1""",
                (organization_id,),
            ).fetchone()
            last_published = c.execute(
                """SELECT id, execution_id, finished_at, rpa_state, api_state,
                reconciliation_summary
                FROM synergia.gmes_collections
                WHERE organization_id = %s AND execution_id IS NOT NULL
                ORDER BY finished_at DESC NULLS LAST, created_at DESC LIMIT 1""",
                (organization_id,),
            ).fetchone()

        return {
            "organization_id": organization_id,
            "configured": setting is not None,
            "enabled": bool(setting["enabled"]) if setting else False,
            "timezone": setting["timezone"] if setting else "America/Manaus",
            "daily_time": setting["daily_time"] if setting else "06:00",
            "revision": int(setting["revision"]) if setting else 0,
            "next_run_at": setting["next_run_at"] if setting else None,
            "error_code": setting["error_code"] if setting else None,
            "window_from": win_from,
            "window_to": win_to,
            "active_run": active_run,
            "last_collection": self._format_collection(last_collection, [])
            if last_collection
            else None,
            "last_published_collection_id": last_published["id"]
            if last_published
            else None,
            "last_published_execution_id": last_published["execution_id"]
            if last_published
            else None,
            "last_published_at": last_published["finished_at"]
            if last_published
            else None,
        }

    def upsert_sync_settings(
        self,
        *,
        actor: ActorContext,
        organization_id: UUID,
        enabled: bool,
        timezone_name: str,
        daily_time: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        ts = now or datetime.now(UTC)
        next_run = _compute_next_run(timezone_name, daily_time, ts) if enabled else None
        with self.connect() as c:
            active_org = c.execute(
                "SELECT 1 FROM synergia.iam_organizations WHERE id = %s AND is_active",
                (organization_id,),
            ).fetchone()
            if active_org is None:
                raise GmesError("gmes_not_found")

            existing = c.execute(
                (
                    "SELECT * FROM synergia.gmes_sync_settings WHERE organization_id = "
                    "%s FOR UPDATE"
                ),
                (organization_id,),
            ).fetchone()
            was_enabled = bool(existing["enabled"]) if existing is not None else False
            if existing is None:
                new_rev = 1
                c.execute(
                    """INSERT INTO synergia.gmes_sync_settings (
                        organization_id, enabled, timezone, daily_time,
                        configured_by, session_id, revision, next_run_at, error_code,
                        updated_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, 1, %s, NULL, %s)""",
                    (
                        organization_id,
                        enabled,
                        timezone_name,
                        daily_time,
                        actor.user_id,
                        actor.session_id,
                        next_run,
                        ts,
                    ),
                )
            else:
                new_rev = int(existing["revision"]) + 1
                c.execute(
                    """UPDATE synergia.gmes_sync_settings
                    SET enabled = %s, timezone = %s, daily_time = %s,
                        configured_by = %s, session_id = %s, revision = %s,
                        next_run_at = %s, error_code = NULL, updated_at = %s
                    WHERE organization_id = %s""",
                    (
                        enabled,
                        timezone_name,
                        daily_time,
                        actor.user_id,
                        actor.session_id,
                        new_rev,
                        next_run,
                        ts,
                        organization_id,
                    ),
                )
                # Abandon any active sync_run from the previous revision (whether
                # disabling or editing an enabled schedule) so stale runs cannot
                # block new rounds or publish under superseded settings.
                abandoned = c.execute(
                    """UPDATE synergia.gmes_sync_runs
                    SET state = 'abandoned', finished_at = %s
                    WHERE organization_id = %s AND state = 'running'
                    RETURNING id""",
                    (ts, organization_id),
                ).fetchall()
                if abandoned:
                    abandoned_ids = [r["id"] for r in abandoned]
                    c.execute(
                        """UPDATE synergia.gmes_collections
                        SET state = 'cancelled',
                            rpa_state = CASE
                                WHEN rpa_state = 'pending' THEN 'skipped'
                                ELSE rpa_state
                            END,
                            api_state = CASE
                                WHEN api_state = 'pending' THEN 'skipped'
                                ELSE api_state
                            END,
                            error_code = 'gmes_cancelled',
                            updated_at = %s,
                            finished_at = %s
                        WHERE sync_run_id = ANY(%s)
                          AND NOT (state = ANY(%s))""",
                        (ts, ts, abandoned_ids, list(TERMINAL_COLLECTION_STATES)),
                    )
            # Immediate first round upon activation (disabled/new -> enabled).
            if enabled and not was_enabled:
                try:
                    local_today = ts.astimezone(ZoneInfo(timezone_name)).date()
                except ZoneInfoNotFoundError:
                    local_today = ts.date()
                win_from, win_to = calendar_month_window(local_today)
                run_id = uuid4()
                col_id = uuid4()
                idem_key = uuid4()
                req_hash = digest(
                    {
                        "organization_id": str(organization_id),
                        "from_date": win_from.isoformat(),
                        "to_date": win_to.isoformat(),
                        "sync_run_id": str(run_id),
                    }
                )
                c.execute(
                    """INSERT INTO synergia.gmes_sync_runs (
                        id, organization_id, revision, from_date, to_date,
                        state, created_at
                    ) VALUES (%s, %s, %s, %s, %s, 'running', %s)""",
                    (run_id, organization_id, new_rev, win_from, win_to, ts),
                )
                c.execute(
                    """INSERT INTO synergia.gmes_collections (
                        id, organization_id, requested_by, session_id, correlation_id,
                        executor, idempotency_key, request_hash, from_date, to_date,
                        state, rpa_state, api_state, contract_version, adapter_version,
                        pipeline_version, rule_catalog_version, sync_run_id,
                        created_at, updated_at
                    ) VALUES (
                        %s, %s, %s, %s, %s, 'gmes-worker:hybrid', %s, %s, %s, %s,
                        'queued', 'pending', 'pending', %s, %s, %s, %s, %s, %s, %s
                    )""",
                    (
                        col_id,
                        organization_id,
                        actor.user_id,
                        actor.session_id,
                        actor.correlation_id,
                        idem_key,
                        req_hash,
                        win_from,
                        win_to,
                        GMES_CONTRACT_VERSION,
                        GMES_ADAPTER_VERSION,
                        PIPELINE_VERSION,
                        RULE_CATALOG["version"],
                        run_id,
                        ts,
                        ts,
                    ),
                )
            self._audit(
                c,
                action="sync_configured",
                actor_user_id=actor.user_id,
                session_id=actor.session_id,
                organization_id=organization_id,
                entity_id=str(organization_id),
                correlation_id=actor.correlation_id,
                payload={
                    "enabled": enabled,
                    "timezone": timezone_name,
                    "daily_time": daily_time,
                },
            )
            c.commit()
        return self.get_sync_status(organization_id, now=ts)

    def trigger_sync_run(
        self,
        *,
        actor: ActorContext,
        organization_id: UUID,
        executor: str = "gmes-worker:hybrid",
        from_date: date | None = None,
        to_date: date | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        ts = now or datetime.now(UTC)
        with self.connect() as c:
            setting = c.execute(
                (
                    "SELECT * FROM synergia.gmes_sync_settings WHERE organization_id = "
                    "%s FOR UPDATE"
                ),
                (organization_id,),
            ).fetchone()
            tz_name = setting["timezone"] if setting else "America/Manaus"
            try:
                local_today = ts.astimezone(ZoneInfo(tz_name)).date()
            except ZoneInfoNotFoundError:
                local_today = ts.date()
            win_from, win_to = (
                (from_date, to_date)
                if from_date is not None and to_date is not None
                else calendar_month_window(local_today)
            )
            if win_to < win_from or (win_to - win_from).days > 31:
                raise GmesError(
                    "gmes_response_contract",
                    "Janela deve ter entre 1 dia e 1 mês-calendário.",
                )

            sync_run_id: UUID | None = None
            if setting is not None:
                active = c.execute(
                    """SELECT * FROM synergia.gmes_sync_runs
                    WHERE organization_id = %s AND state = 'running'
                    ORDER BY created_at DESC LIMIT 1""",
                    (organization_id,),
                ).fetchone()
                if active is not None:
                    existing_col = c.execute(
                        """SELECT * FROM synergia.gmes_collections
                        WHERE sync_run_id = %s ORDER BY created_at DESC LIMIT 1""",
                        (active["id"],),
                    ).fetchone()
                    if existing_col is not None:
                        return self._format_collection(
                            existing_col, self._load_units(c, existing_col["id"])
                        )
                    sync_run_id = active["id"]
                else:
                    sync_run_id = uuid4()
                    c.execute(
                        """INSERT INTO synergia.gmes_sync_runs (
                            id, organization_id, revision, from_date, to_date, state,
                            created_at
                        ) VALUES (%s, %s, %s, %s, %s, 'running', %s)""",
                        (
                            sync_run_id,
                            organization_id,
                            setting["revision"],
                            win_from,
                            win_to,
                            ts,
                        ),
                    )

            col_id = uuid4()
            idem_key = uuid4()
            req_hash = digest(
                {
                    "organization_id": str(organization_id),
                    "from_date": win_from.isoformat(),
                    "to_date": win_to.isoformat(),
                    "executor": executor,
                    "sync_run_id": str(sync_run_id) if sync_run_id else None,
                }
            )
            row = c.execute(
                """INSERT INTO synergia.gmes_collections (
                    id, organization_id, requested_by, session_id, correlation_id,
                    executor, idempotency_key, request_hash, from_date, to_date,
                    state, rpa_state, api_state, contract_version, adapter_version,
                    pipeline_version, rule_catalog_version, sync_run_id, created_at,
                    updated_at
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    'queued', 'pending', 'pending', %s, %s, %s, %s, %s, %s, %s
                ) RETURNING *""",
                (
                    col_id,
                    organization_id,
                    actor.user_id,
                    actor.session_id,
                    actor.correlation_id,
                    executor,
                    idem_key,
                    req_hash,
                    win_from,
                    win_to,
                    GMES_CONTRACT_VERSION,
                    GMES_ADAPTER_VERSION,
                    PIPELINE_VERSION,
                    RULE_CATALOG["version"],
                    sync_run_id,
                    ts,
                    ts,
                ),
            ).fetchone()
            self._audit(
                c,
                action="collection_queued",
                actor_user_id=actor.user_id,
                session_id=actor.session_id,
                organization_id=organization_id,
                entity_id=str(col_id),
                correlation_id=actor.correlation_id,
                payload={
                    "executor": executor,
                    "from_date": win_from.isoformat(),
                    "to_date": win_to.isoformat(),
                },
            )
            c.commit()
            return self._format_collection(row, [])

    # --- Collections query, resume, replay ---

    def list_collections(
        self,
        *,
        organization_ids: list[UUID],
        limit: int = 25,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        if not organization_ids:
            return []
        with self.connect() as c:
            rows = c.execute(
                """SELECT * FROM synergia.gmes_collections
                WHERE organization_id = ANY(%s)
                ORDER BY created_at DESC, id DESC
                LIMIT %s OFFSET %s""",
                (organization_ids, limit, offset),
            ).fetchall()
            return [
                self._format_collection(r, self._load_units(c, r["id"])) for r in rows
            ]

    def get_collection(
        self, collection_id: UUID, organization_ids: list[UUID] | None = None
    ) -> dict[str, Any]:
        with self.connect() as c:
            row = c.execute(
                "SELECT * FROM synergia.gmes_collections WHERE id = %s",
                (collection_id,),
            ).fetchone()
            if row is None:
                raise GmesError("gmes_not_found")
            if organization_ids is not None and UUID(
                str(row["organization_id"])
            ) not in set(organization_ids):
                raise GmesError("gmes_not_found")
            units = self._load_units(c, collection_id)
            return self._format_collection(row, units)

    def list_production_facts(
        self,
        *,
        collection_id: UUID,
        organization_ids: list[UUID],
        page: int = 1,
        page_size: int = 50,
        matched_only: bool = False,
    ) -> dict[str, Any]:
        with self.connect() as c:
            col = c.execute(
                """SELECT id, organization_id, execution_id
                FROM synergia.gmes_collections
                WHERE id = %s""",
                (collection_id,),
            ).fetchone()
            if col is None or UUID(str(col["organization_id"])) not in set(
                organization_ids
            ):
                raise GmesError("gmes_not_found")
            filter_sql = (
                " AND reconciliation_status IN"
                " ('matched_rpa', 'oqc_rslt_masked_conflict')"
                if matched_only
                else ""
            )
            if col.get("execution_id"):
                scope_col = "execution_id"
                scope_val: Any = str(col["execution_id"])
            else:
                scope_col = "collection_id"
                scope_val = collection_id
            total = int(
                c.execute(
                    f"""SELECT COUNT(*) AS n
                    FROM synergia.gmes_production_facts
                    WHERE {scope_col} = %s{filter_sql}""",
                    (scope_val,),
                ).fetchone()["n"]
            )
            items = c.execute(
                f"""SELECT * FROM synergia.gmes_production_facts
                WHERE {scope_col} = %s{filter_sql}
                ORDER BY id ASC LIMIT %s OFFSET %s""",
                (scope_val, page_size, (page - 1) * page_size),
            ).fetchall()
        return {"items": items, "total": total, "page": page, "page_size": page_size}

    def resume_collection(
        self, *, actor: ActorContext, collection_id: UUID
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        with self.connect() as c:
            row = c.execute(
                "SELECT * FROM synergia.gmes_collections WHERE id = %s FOR UPDATE",
                (collection_id,),
            ).fetchone()
            if row is None or not actor.allows(
                "import.create", UUID(str(row["organization_id"]))
            ):
                raise GmesError("gmes_not_found")
            if row["state"] not in {"incomplete", "awaiting_authentication"}:
                raise GmesError("gmes_resume_not_allowed")
            org_id = UUID(str(row["organization_id"]))
            if int(row.get("recovery_attempts") or 0) >= MAX_RECOVERY_ATTEMPTS:
                raise GmesError(
                    "gmes_resume_not_allowed",
                    "Orçamento de tentativas de retomada esgotado.",
                )
            failed_units = c.execute(
                """SELECT attempts FROM synergia.gmes_collection_units
                WHERE collection_id = %s
                  AND state IN ('failed', 'awaiting_authentication')""",
                (collection_id,),
            ).fetchall()
            if failed_units and all(
                int(u.get("attempts") or 0) >= MAX_RECOVERY_ATTEMPTS
                for u in failed_units
            ):
                raise GmesError(
                    "gmes_resume_not_allowed",
                    "Orçamento de tentativas das unidades esgotado.",
                )
            if row.get("sync_run_id") is not None:
                sr = c.execute(
                    """SELECT id, state, revision
                    FROM synergia.gmes_sync_runs WHERE id = %s FOR UPDATE""",
                    (row["sync_run_id"],),
                ).fetchone()
                settings = c.execute(
                    """SELECT enabled, revision
                    FROM synergia.gmes_sync_settings WHERE organization_id = %s""",
                    (org_id,),
                ).fetchone()
                if (
                    sr is None
                    or settings is None
                    or not settings["enabled"]
                    or settings["revision"] != sr["revision"]
                ):
                    raise GmesError(
                        "gmes_delegation_revoked",
                        "Agendamento alterado ou desabilitado; inicie nova coleta.",
                    )
                if sr["state"] != "running":
                    other_running = c.execute(
                        """SELECT id FROM synergia.gmes_sync_runs
                        WHERE organization_id = %s AND state = 'running'
                          AND id <> %s""",
                        (org_id, sr["id"]),
                    ).fetchone()
                    if other_running is not None:
                        raise GmesError("gmes_sync_run_active")
                    c.execute(
                        """UPDATE synergia.gmes_sync_runs
                        SET state = 'running', finished_at = NULL
                        WHERE id = %s""",
                        (sr["id"],),
                    )
            c.execute(
                """UPDATE synergia.gmes_collections
                SET state = 'queued',
                    error_code = NULL,
                    claimed_by = NULL,
                    lease_expires_at = NULL,
                    finished_at = NULL,
                    recovery_attempts = recovery_attempts + 1,
                    updated_at = %s
                WHERE id = %s""",
                (now, collection_id),
            )
            c.execute(
                """UPDATE synergia.gmes_collection_units
                SET state = 'pending', error_code = NULL, updated_at = %s
                WHERE collection_id = %s
                  AND state IN ('failed', 'awaiting_authentication')
                  AND attempts < %s""",
                (now, collection_id, MAX_RECOVERY_ATTEMPTS),
            )
            self._audit(
                c,
                action="collection_resumed",
                actor_user_id=actor.user_id,
                session_id=actor.session_id,
                organization_id=UUID(str(row["organization_id"])),
                entity_id=str(collection_id),
                correlation_id=actor.correlation_id,
            )
            updated = c.execute(
                "SELECT * FROM synergia.gmes_collections WHERE id = %s",
                (collection_id,),
            ).fetchone()
            units = self._load_units(c, collection_id)
            c.commit()
            return self._format_collection(updated, units)

    # --- Worker persistence operations ---

    def enqueue_due_synchronizations(self, now: datetime | None = None) -> int:
        """Enqueue due scheduled GMES/OQC sync runs and advance next_run_at."""
        ts = now or datetime.now(UTC)
        enqueued = 0
        with self.connect() as c:
            due_rows = c.execute(
                """SELECT * FROM synergia.gmes_sync_settings
                WHERE enabled AND next_run_at IS NOT NULL AND next_run_at <= %s
                ORDER BY next_run_at ASC
                FOR UPDATE SKIP LOCKED""",
                (ts,),
            ).fetchall()
            for setting in due_rows:
                org_id = UUID(str(setting["organization_id"]))
                next_at = _compute_next_run(
                    str(setting["timezone"]), str(setting["daily_time"]), ts
                )
                c.execute(
                    """UPDATE synergia.gmes_sync_settings
                    SET next_run_at = %s, updated_at = %s
                    WHERE organization_id = %s""",
                    (next_at, ts, org_id),
                )
                try:
                    actor = self._assert_live_authorization(
                        c,
                        organization_id=org_id,
                        user_id=UUID(str(setting["configured_by"])),
                        session_id=UUID(str(setting["session_id"])),
                        correlation_id=uuid4(),
                        sync_run_id=None,
                        now=ts,
                    )
                except GmesError as exc:
                    c.execute(
                        """UPDATE synergia.gmes_sync_settings
                        SET error_code = %s, updated_at = %s
                        WHERE organization_id = %s""",
                        (exc.code, ts, org_id),
                    )
                    continue
                active = c.execute(
                    """SELECT id FROM synergia.gmes_sync_runs
                    WHERE organization_id = %s AND state = 'running' LIMIT 1""",
                    (org_id,),
                ).fetchone()
                if active is not None:
                    continue
                try:
                    local_today = ts.astimezone(ZoneInfo(setting["timezone"])).date()
                except ZoneInfoNotFoundError:
                    local_today = ts.date()
                win_from, win_to = calendar_month_window(local_today)
                run_id = uuid4()
                col_id = uuid4()
                idem_key = uuid4()
                req_hash = digest(
                    {
                        "organization_id": str(org_id),
                        "from_date": win_from.isoformat(),
                        "to_date": win_to.isoformat(),
                        "sync_run_id": str(run_id),
                    }
                )
                c.execute(
                    """INSERT INTO synergia.gmes_sync_runs (
                        id, organization_id, revision, from_date, to_date,
                        state, created_at
                    ) VALUES (%s, %s, %s, %s, %s, 'running', %s)""",
                    (run_id, org_id, setting["revision"], win_from, win_to, ts),
                )
                c.execute(
                    """INSERT INTO synergia.gmes_collections (
                        id, organization_id, requested_by, session_id, correlation_id,
                        executor, idempotency_key, request_hash, from_date, to_date,
                        state, rpa_state, api_state, contract_version, adapter_version,
                        pipeline_version, rule_catalog_version, sync_run_id,
                        created_at, updated_at
                    ) VALUES (
                        %s, %s, %s, %s, %s, 'gmes-worker:hybrid', %s, %s, %s, %s,
                        'queued', 'pending', 'pending', %s, %s, %s, %s, %s, %s, %s
                    )""",
                    (
                        col_id,
                        org_id,
                        actor.user_id,
                        actor.session_id,
                        actor.correlation_id,
                        idem_key,
                        req_hash,
                        win_from,
                        win_to,
                        GMES_CONTRACT_VERSION,
                        GMES_ADAPTER_VERSION,
                        PIPELINE_VERSION,
                        RULE_CATALOG["version"],
                        run_id,
                        ts,
                        ts,
                    ),
                )
                enqueued += 1
            c.commit()
        return enqueued

    def recover_expired_leases(self, *, now: datetime | None = None) -> int:
        """Requeue or fail collections whose worker lease expired after a crash."""
        ts = now or datetime.now(UTC)
        recovered = 0
        with self.connect() as c:
            stale = c.execute(
                """SELECT id, sync_run_id, recovery_attempts
                FROM synergia.gmes_collections
                WHERE state IN (
                    'collecting_rpa', 'collecting_api', 'reconciling', 'processing'
                )
                  AND (
                      (lease_expires_at IS NOT NULL AND lease_expires_at < %s)
                      OR (lease_expires_at IS NULL AND updated_at < %s)
                  )
                FOR UPDATE SKIP LOCKED""",
                (ts, ts - timedelta(seconds=300)),
            ).fetchall()
            for row in stale:
                attempts = int(row["recovery_attempts"] or 0)
                if attempts < MAX_RECOVERY_ATTEMPTS:
                    c.execute(
                        """UPDATE synergia.gmes_collections
                        SET state = 'queued',
                            claimed_by = NULL,
                            lease_expires_at = NULL,
                            recovery_attempts = recovery_attempts + 1,
                            updated_at = %s
                        WHERE id = %s""",
                        (ts, row["id"]),
                    )
                else:
                    c.execute(
                        """UPDATE synergia.gmes_collections
                        SET state = 'incomplete',
                            claimed_by = NULL,
                            lease_expires_at = NULL,
                            error_code = 'gmes_timeout',
                            updated_at = %s,
                            finished_at = %s
                        WHERE id = %s""",
                        (ts, ts, row["id"]),
                    )
                    if row.get("sync_run_id") is not None:
                        c.execute(
                            """UPDATE synergia.gmes_sync_runs
                            SET state = 'abandoned', finished_at = %s
                            WHERE id = %s AND state = 'running'""",
                            (ts, row["sync_run_id"]),
                        )
                recovered += 1
            c.commit()
        return recovered

    def claim_next_queued(
        self,
        *,
        worker_id: str | None = None,
        lease_seconds: int = 720,
        now: datetime | None = None,
    ) -> dict[str, Any] | None:
        ts = now or datetime.now(UTC)
        owner = worker_id or f"gmes-worker:{os.getpid()}:{uuid4().hex[:8]}"
        self.recover_expired_leases(now=ts)
        lease_until = ts + timedelta(seconds=max(30, lease_seconds))
        with self.connect() as c:
            row = c.execute(
                """SELECT * FROM synergia.gmes_collections
                WHERE state = 'queued'
                ORDER BY created_at ASC, id ASC
                FOR UPDATE SKIP LOCKED LIMIT 1"""
            ).fetchone()
            if row is None:
                return None
            updated = c.execute(
                """UPDATE synergia.gmes_collections
                SET state = 'collecting_rpa',
                    claimed_by = %s,
                    lease_expires_at = %s,
                    updated_at = %s
                WHERE id = %s
                RETURNING *""",
                (owner, lease_until, ts, row["id"]),
            ).fetchone()
            c.commit()
            return dict(updated)

    def renew_lease(
        self,
        collection_id: UUID,
        *,
        worker_id: str,
        lease_seconds: int = 720,
        now: datetime | None = None,
    ) -> bool:
        ts = now or datetime.now(UTC)
        lease_until = ts + timedelta(seconds=max(30, lease_seconds))
        with self.connect() as c:
            cur = c.execute(
                """UPDATE synergia.gmes_collections
                SET lease_expires_at = %s, updated_at = %s
                WHERE id = %s
                  AND claimed_by = %s
                  AND (lease_expires_at IS NULL OR lease_expires_at > %s)
                  AND NOT (state = ANY(%s))""",
                (
                    lease_until,
                    ts,
                    collection_id,
                    worker_id,
                    ts,
                    list(TERMINAL_COLLECTION_STATES),
                ),
            )
            c.commit()
            return cur.rowcount > 0

    def record_unit(
        self,
        *,
        collection_id: UUID,
        channel: str,
        unit_key: str,
        external_organization: str,
        from_date: date,
        to_date: date,
        state: str,
        attempts: int,
        row_count: int | None = None,
        error_code: str | None = None,
        source_sha256: str | None = None,
        artifact_sha256: str | None = None,
        artifact_key: str | None = None,
        size_bytes: int | None = None,
        duration_ms: int = 0,
        metadata: dict[str, Any] | None = None,
        expected_owner: str | None = None,
    ) -> bool:
        now = datetime.now(UTC)
        qfp = digest(
            {
                "channel": channel,
                "unit_key": unit_key,
                "external_organization": external_organization,
                "from_date": from_date.isoformat(),
                "to_date": to_date.isoformat(),
            }
        )
        with self.connect() as c:
            if expected_owner is not None:
                owner_ok = c.execute(
                    """SELECT 1 FROM synergia.gmes_collections
                    WHERE id = %s
                      AND claimed_by = %s
                      AND (lease_expires_at IS NULL OR lease_expires_at > %s)
                      AND NOT (state = ANY(%s))
                    FOR SHARE""",
                    (
                        collection_id,
                        expected_owner,
                        now,
                        list(TERMINAL_COLLECTION_STATES),
                    ),
                ).fetchone()
                if owner_ok is None:
                    return False
            c.execute(
                """INSERT INTO synergia.gmes_collection_units (
                    collection_id, channel, unit_key, external_organization,
                    from_date, to_date, state, attempts, budget_used, row_count,
                    error_code, query_fingerprint, source_sha256, artifact_sha256,
                    artifact_key, size_bytes, duration_ms, metadata, updated_at
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, LEAST(%s, 3), %s,
                    %s, %s, %s, %s, %s, %s, %s, %s, %s
                )
                ON CONFLICT (collection_id, channel, unit_key) DO UPDATE SET
                    state = EXCLUDED.state,
                    attempts = (
                        synergia.gmes_collection_units.attempts + EXCLUDED.attempts
                    ),
                    budget_used = LEAST(
                        synergia.gmes_collection_units.attempts + EXCLUDED.attempts, 3
                    ),
                    row_count = EXCLUDED.row_count,
                    error_code = EXCLUDED.error_code,
                    source_sha256 = EXCLUDED.source_sha256,
                    artifact_sha256 = EXCLUDED.artifact_sha256,
                    artifact_key = EXCLUDED.artifact_key,
                    size_bytes = EXCLUDED.size_bytes,
                    duration_ms = EXCLUDED.duration_ms,
                    metadata = EXCLUDED.metadata,
                    updated_at = EXCLUDED.updated_at""",
                (
                    collection_id,
                    channel,
                    unit_key,
                    external_organization,
                    from_date,
                    to_date,
                    state,
                    attempts,
                    attempts,
                    row_count,
                    error_code,
                    qfp,
                    source_sha256,
                    artifact_sha256,
                    artifact_key,
                    size_bytes,
                    duration_ms,
                    Jsonb(metadata) if metadata is not None else None,
                    now,
                ),
            )
            c.commit()
            return True

    def update_collection_progress(
        self,
        collection_id: UUID,
        *,
        state: str,
        rpa_state: str | None = None,
        api_state: str | None = None,
        error_code: str | None = None,
        source_organizations: list[str] | None = None,
        rpa_manifest: dict[str, Any] | None = None,
        reconciliation_summary: dict[str, Any] | None = None,
        finished: bool = False,
        expected_owner: str | None = None,
    ) -> bool:
        now = datetime.now(UTC)
        with self.connect() as c:
            owner_clause = (
                " AND claimed_by = %s"
                " AND (lease_expires_at IS NULL OR lease_expires_at > %s)"
                if expected_owner is not None
                else ""
            )
            params: list[Any] = [
                state,
                rpa_state,
                api_state,
                error_code,
                Jsonb(source_organizations)
                if source_organizations is not None
                else None,
                Jsonb(rpa_manifest) if rpa_manifest is not None else None,
                Jsonb(reconciliation_summary)
                if reconciliation_summary is not None
                else None,
                now,
                finished,
                now,
                finished,
                finished,
                collection_id,
                list(TERMINAL_COLLECTION_STATES),
            ]
            if expected_owner is not None:
                params.extend([expected_owner, now])
            cur = c.execute(
                f"""UPDATE synergia.gmes_collections
                SET state = %s,
                    rpa_state = COALESCE(%s, rpa_state),
                    api_state = COALESCE(%s, api_state),
                    error_code = %s,
                    source_organizations = COALESCE(%s, source_organizations),
                    rpa_manifest = COALESCE(%s, rpa_manifest),
                    reconciliation_summary = COALESCE(%s, reconciliation_summary),
                    updated_at = %s,
                    finished_at = CASE WHEN %s THEN %s ELSE finished_at END,
                    claimed_by = CASE WHEN %s THEN NULL ELSE claimed_by END,
                    lease_expires_at = CASE
                        WHEN %s THEN NULL ELSE lease_expires_at
                    END
                WHERE id = %s
                  AND NOT (state = ANY(%s)){owner_clause}""",
                tuple(params),
            )
            updated = cur.rowcount > 0
            if updated and finished and state == "incomplete":
                row = c.execute(
                    "SELECT sync_run_id FROM synergia.gmes_collections WHERE id = %s",
                    (collection_id,),
                ).fetchone()
                if row and row.get("sync_run_id") is not None:
                    c.execute(
                        """UPDATE synergia.gmes_sync_runs
                        SET state = 'abandoned', finished_at = %s
                        WHERE id = %s AND state = 'running'""",
                        (now, row["sync_run_id"]),
                    )
            c.commit()
            return updated

    def publish_collection(
        self,
        *,
        collection: dict[str, Any],
        xlsx_bytes: bytes,
        rpa_manifest: dict[str, Any],
        reconciliation: ReconciliationResult,
        storage_root: Path,
        api_state: str,
        revalidate_actor: bool = True,
        expected_owner: str | None = None,
    ) -> dict[str, Any]:
        """Atomically publish validated Total Decision XLSX and API facts into
        Synergia."""
        now = datetime.now(UTC)
        collection_id = UUID(str(collection["id"]))
        organization_id = UUID(str(collection["organization_id"]))
        sync_run_id = (
            UUID(str(collection["sync_run_id"]))
            if collection.get("sync_run_id")
            else None
        )
        xlsx_sha = digest(xlsx_bytes)
        canonical_facts = sorted(
            (_canonical_fact_payload(f) for f in reconciliation.facts),
            key=lambda item: (
                item["identity_sha256"],
                item["external_organization"],
                item["workorder_number"],
            ),
        )
        facts_digest = digest(canonical_facts)
        pub_fingerprint = digest(
            {
                "contract": GMES_CONTRACT_VERSION,
                "adapter": GMES_ADAPTER_VERSION,
                "pipeline": PIPELINE_VERSION,
                "rules": RULE_CATALOG["version"],
                "xlsx_sha256": xlsx_sha,
                "facts_digest": facts_digest,
                "from_date": str(collection["from_date"]),
                "to_date": str(collection["to_date"]),
            }
        )

        with self.connect() as c:
            # Atomic state, cancellation, ownership, lease, and sync_run guard.
            locked_col = c.execute(
                """SELECT state, claimed_by, lease_expires_at, sync_run_id
                FROM synergia.gmes_collections
                WHERE id = %s FOR UPDATE""",
                (collection_id,),
            ).fetchone()
            if locked_col is None:
                raise GmesError("gmes_not_found")
            if locked_col["state"] == "cancelled":
                raise GmesError("gmes_cancelled")
            if locked_col["state"] in TERMINAL_COLLECTION_STATES:
                raise GmesError("gmes_cancel_not_allowed")
            if expected_owner is not None:
                lease_exp = locked_col.get("lease_expires_at")
                if locked_col.get("claimed_by") != expected_owner or (
                    lease_exp is not None and lease_exp <= now
                ):
                    raise GmesError(
                        "gmes_delegation_revoked",
                        "Reserva da coleta expirada ou perdida para outro worker.",
                    )
            if sync_run_id is not None:
                sr = c.execute(
                    "SELECT state FROM synergia.gmes_sync_runs WHERE id = %s",
                    (sync_run_id,),
                ).fetchone()
                if sr is None or sr["state"] != "running":
                    raise GmesError("gmes_cancelled")

            if revalidate_actor:
                actor = self._assert_live_authorization(
                    c,
                    organization_id=organization_id,
                    user_id=UUID(str(collection["requested_by"])),
                    session_id=UUID(str(collection["session_id"])),
                    correlation_id=UUID(str(collection["correlation_id"])),
                    sync_run_id=sync_run_id,
                    now=now,
                )
            else:
                actor = ActorContext(
                    user_id=UUID(str(collection["requested_by"])),
                    session_id=UUID(str(collection["session_id"])),
                    token_id=None,
                    permissions={},
                    correlation_id=UUID(str(collection["correlation_id"])),
                )

            self._lock_publication(c, organization_id, pub_fingerprint)
            previous = c.execute(
                """SELECT execution_id, collection_id FROM synergia.gmes_publications
                WHERE organization_id = %s AND fingerprint = %s""",
                (organization_id, pub_fingerprint),
            ).fetchone()

            accepted_count = 0
            rejected_count = 0
            duplicates_count = 0

            if previous is not None:
                execution_id = str(previous["execution_id"])
                exec_row = c.execute(
                    "SELECT status FROM synergia.executions WHERE id = %s",
                    (execution_id,),
                ).fetchone()
                final_state = str(exec_row["status"]) if exec_row else "completed"
                prev_col = c.execute(
                    """SELECT accepted, rejected, duplicates
                    FROM synergia.gmes_collections WHERE id = %s""",
                    (previous["collection_id"],),
                ).fetchone()
                if prev_col is not None:
                    accepted_count = int(prev_col["accepted"] or 0)
                    rejected_count = int(prev_col["rejected"] or 0)
                    duplicates_count = int(prev_col["duplicates"] or 0)
            else:
                execution_id = str(uuid4())
                repo = TransactionalImportRepository(self.database_url, c)
                repo.start(
                    execution_id,
                    TOTAL_DECISION_SOURCE,
                    "technical",
                    str(collection.get("executor") or "gmes-worker:hybrid"),
                    organization_id=organization_id,
                    user_id=actor.user_id,
                    session_id=actor.session_id,
                    pipeline_version=PIPELINE_VERSION,
                    rule_catalog_version=RULE_CATALOG["version"],
                )
                directory = (
                    storage_root / "accepted" / TOTAL_DECISION_SOURCE / execution_id
                )
                directory.mkdir(parents=True, mode=0o700, exist_ok=True)
                xlsx_target = directory / "total-decision.xlsx"
                xlsx_target.write_bytes(xlsx_bytes)
                os.chmod(xlsx_target, 0o600)
                storage_key = xlsx_target.relative_to(storage_root).as_posix()

                file_id, _ = repo.claim_file(
                    execution_id,
                    file_name="total-decision.xlsx",
                    extension="xlsx",
                    size_bytes=len(xlsx_bytes),
                    digest=xlsx_sha,
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    detected_media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    storage_key=storage_key,
                    source=TOTAL_DECISION_SOURCE,
                )

                tables, read_issues = read_source(
                    xlsx_target, ".xlsx", TOTAL_DECISION_SOURCE
                )
                pipeline_result = run_pipeline(
                    execution_id=execution_id,
                    file_name="total-decision.xlsx",
                    source=TOTAL_DECISION_SOURCE,
                    repository=repo,
                    tables=tables,
                    read_issues=read_issues,
                    source_file_id=file_id,
                    classified_at=now.isoformat(),
                    prepare_commit=lambda result: _write_pipeline_artifacts(
                        directory, result
                    ),
                )
                summary = pipeline_result.get("summary") or {}
                accepted_count = int(
                    summary.get("normalized_records", summary.get("normalized", 0))
                )
                rejected_count = int(
                    summary.get("rejected_records", summary.get("rejected", 0))
                )
                issues = pipeline_result.get("issues") or []
                duplicates_count = sum(
                    1 for item in issues if item.get("code") == "duplicate_row"
                )

                exec_row = c.execute(
                    "SELECT status FROM synergia.executions WHERE id = %s",
                    (execution_id,),
                ).fetchone()
                final_state = str(exec_row["status"]) if exec_row else "completed"

                for fact in reconciliation.facts:
                    c.execute(
                        """INSERT INTO synergia.gmes_production_facts (
                            execution_id, source_file_id, collection_id,
                            identity_sha256,
                            external_organization, schedule_group_name, wip_line_code,
                            workorder_id, workorder_number, model_name, suffix_name,
                            wo_qty, plan_qty, finish_qty, complete_qty, wo_result_qty,
                            oqc_rslt_raw, oqc_ok_qty, oqc_hold_qty, oqc_ng_qty,
                            oqc_rework_qty,
                            wms_transfer_qty, erp_transfer_qty, reconciliation_status,
                            source_values, origins
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                        ) ON CONFLICT (execution_id, identity_sha256) DO NOTHING""",
                        (
                            execution_id,
                            file_id,
                            collection_id,
                            fact.identity_sha256,
                            fact.external_organization,
                            fact.schedule_group_name,
                            fact.wip_line_code,
                            fact.workorder_id,
                            fact.workorder_number,
                            fact.model_name,
                            fact.suffix_name,
                            fact.wo_qty,
                            fact.plan_qty,
                            fact.finish_qty,
                            fact.complete_qty,
                            fact.wo_result_qty,
                            fact.oqc_rslt_raw,
                            fact.oqc_ok_qty,
                            fact.oqc_hold_qty,
                            fact.oqc_ng_qty,
                            fact.oqc_rework_qty,
                            fact.wms_transfer_qty,
                            fact.erp_transfer_qty,
                            fact.reconciliation_status,
                            Jsonb(fact.source_values),
                            Jsonb(fact.origins),
                        ),
                    )

                c.execute(
                    """INSERT INTO synergia.gmes_publications (
                        organization_id, fingerprint, collection_id, execution_id,
                        created_at
                    ) VALUES (%s, %s, %s, %s, %s)""",
                    (
                        organization_id,
                        pub_fingerprint,
                        collection_id,
                        execution_id,
                        now,
                    ),
                )

            c.execute(
                """UPDATE synergia.gmes_collections
                SET state = %s,
                    rpa_state = 'done',
                    api_state = %s,
                    source_organizations = %s,
                    rpa_manifest = %s,
                    reconciliation_summary = %s,
                    execution_id = %s,
                    error_code = NULL,
                    accepted = %s,
                    rejected = %s,
                    duplicates = %s,
                    updated_at = %s,
                    finished_at = %s
                WHERE id = %s""",
                (
                    final_state
                    if final_state
                    in {"completed", "completed_with_errors", "validation_failed"}
                    else "completed",
                    api_state,
                    Jsonb(rpa_manifest.get("discovered_organizations") or []),
                    Jsonb(rpa_manifest),
                    Jsonb(reconciliation.summary),
                    execution_id,
                    accepted_count,
                    rejected_count,
                    duplicates_count,
                    now,
                    now,
                    collection_id,
                ),
            )
            if sync_run_id is not None:
                # RPA Total Decision is the primary channel; when it publishes
                # successfully, the sync run is completed even if the
                # complementary GMES API was temporarily unavailable.
                c.execute(
                    """UPDATE synergia.gmes_sync_runs
                    SET state = 'completed', finished_at = %s
                    WHERE id = %s AND state = 'running'""",
                    (now, sync_run_id),
                )

            self._audit(
                c,
                action="collection_published",
                actor_user_id=actor.user_id,
                session_id=actor.session_id,
                organization_id=organization_id,
                entity_id=str(collection_id),
                correlation_id=actor.correlation_id,
                payload={
                    "execution_id": execution_id,
                    "record_count": accepted_count,
                    "matched_workorders": reconciliation.summary["api_coverage"][
                        "matched_with_rpa"
                    ],
                    "masked_conflicts": reconciliation.summary["conflicts"][
                        "oqc_rslt_masked_by_api"
                    ],
                },
            )
            updated = c.execute(
                "SELECT * FROM synergia.gmes_collections WHERE id = %s",
                (collection_id,),
            ).fetchone()
            units = self._load_units(c, collection_id)
            c.commit()
            return self._format_collection(updated, units)

    def replay_collection(
        self,
        *,
        actor: ActorContext,
        source_collection_id: UUID,
        idempotency_key: UUID,
        storage_root: Path,
    ) -> dict[str, Any]:
        """Offline replay from persisted RPA XLSX and API artifacts without
        calls."""
        now = datetime.now(UTC)
        with self.connect() as c:
            source = c.execute(
                "SELECT * FROM synergia.gmes_collections WHERE id = %s",
                (source_collection_id,),
            ).fetchone()
            if source is None:
                raise GmesError("gmes_not_found")
            org_id = UUID(str(source["organization_id"]))
            if not (
                actor.allows("execution.reprocess", org_id)
                and actor.allows("import.create", org_id)
            ):
                raise GmesError("gmes_not_found")
            rpa_unit = c.execute(
                """SELECT * FROM synergia.gmes_collection_units
                WHERE collection_id = %s AND channel = 'rpa' AND state = 'done'
                ORDER BY updated_at DESC LIMIT 1""",
                (source_collection_id,),
            ).fetchone()
            if (
                rpa_unit is None
                or not rpa_unit.get("artifact_key")
                or not rpa_unit.get("artifact_sha256")
            ):
                raise GmesError("gmes_replay_not_supported")
            all_api_units = c.execute(
                """SELECT * FROM synergia.gmes_collection_units
                WHERE collection_id = %s AND channel = 'api'""",
                (source_collection_id,),
            ).fetchall()
            api_units = [u for u in all_api_units if u.get("state") == "done"]

        xlsx_bytes = read_gmes_artifact(
            storage_root, rpa_unit["artifact_key"], rpa_unit["artifact_sha256"]
        )
        from app.gmes_reconciliation import (
            ReconciledProductionFact,
            reconcile_gmes_channels,
        )

        source_exec_id = source.get("execution_id")
        persisted_facts: list[dict[str, Any]] = []
        if source_exec_id:
            with self.connect() as c:
                persisted_facts = c.execute(
                    """SELECT * FROM synergia.gmes_production_facts
                    WHERE execution_id = %s ORDER BY id ASC""",
                    (source_exec_id,),
                ).fetchall()

        if persisted_facts:
            reconciliation = ReconciliationResult(
                facts=[
                    ReconciledProductionFact(
                        identity_sha256=f["identity_sha256"],
                        external_organization=f["external_organization"],
                        schedule_group_name=f["schedule_group_name"],
                        wip_line_code=f["wip_line_code"],
                        workorder_id=f["workorder_id"],
                        workorder_number=f["workorder_number"],
                        model_name=f["model_name"],
                        suffix_name=f["suffix_name"],
                        wo_qty=f["wo_qty"],
                        plan_qty=f["plan_qty"],
                        finish_qty=f["finish_qty"],
                        complete_qty=f["complete_qty"],
                        wo_result_qty=f["wo_result_qty"],
                        oqc_rslt_raw=f["oqc_rslt_raw"],
                        oqc_ok_qty=f["oqc_ok_qty"],
                        oqc_hold_qty=f["oqc_hold_qty"],
                        oqc_ng_qty=f["oqc_ng_qty"],
                        oqc_rework_qty=f["oqc_rework_qty"],
                        wms_transfer_qty=f["wms_transfer_qty"],
                        erp_transfer_qty=f["erp_transfer_qty"],
                        reconciliation_status=f["reconciliation_status"],
                        source_values=dict(f["source_values"] or {}),
                        origins=list(f["origins"] or []),
                    )
                    for f in persisted_facts
                ],
                summary=dict(source.get("reconciliation_summary") or {}),
            )
        elif source.get("reconciliation_summary") and not api_units:
            reconciliation = ReconciliationResult(
                facts=[],
                summary=dict(source["reconciliation_summary"]),
            )
        else:
            selected_units = [
                u
                for u in api_units
                if str(u.get("unit_key") or "").startswith("api:complementary:")
            ] or api_units
            api_ps_rows = []
            api_pw_rows = []
            for u in selected_units:
                if u.get("artifact_key") and u.get("artifact_sha256"):
                    raw = read_gmes_artifact(
                        storage_root, u["artifact_key"], u["artifact_sha256"]
                    )
                    parsed = json.loads(raw.decode("utf-8"))
                    api_ps_rows.extend(parsed.get("prod_status") or [])
                    api_pw_rows.extend(parsed.get("pom_wo") or [])
            reconciliation = reconcile_gmes_channels(
                rpa_lots=[],
                api_prod_status_rows=api_ps_rows,
                api_pom_wo_rows=api_pw_rows,
                rpa_available=True,
                api_available=bool(selected_units),
            )
            if source.get("reconciliation_summary"):
                reconciliation = ReconciliationResult(
                    facts=reconciliation.facts,
                    summary=dict(source["reconciliation_summary"]),
                )

        with self.connect() as c:
            self._lock_idempotency(c, org_id, idempotency_key)
            req_hash = digest({"replay_of": str(source_collection_id)})
            col_id = uuid4()
            inserted = c.execute(
                """INSERT INTO synergia.gmes_collections (
                    id, organization_id, requested_by, session_id, correlation_id,
                    executor, idempotency_key, request_hash, from_date, to_date,
                    state, rpa_state, api_state, contract_version, adapter_version,
                    pipeline_version, rule_catalog_version, replay_of, created_at,
                    updated_at
                ) VALUES (
                    %s, %s, %s, %s, %s, 'gmes-replay:offline', %s, %s, %s, %s,
                    'processing', 'done', %s, %s, %s, %s, %s, %s, %s, %s
                ) ON CONFLICT (organization_id, idempotency_key) DO NOTHING RETURNING
                *""",
                (
                    col_id,
                    org_id,
                    actor.user_id,
                    actor.session_id,
                    actor.correlation_id,
                    idempotency_key,
                    req_hash,
                    source["from_date"],
                    source["to_date"],
                    "done" if api_units else "skipped",
                    GMES_CONTRACT_VERSION,
                    GMES_ADAPTER_VERSION,
                    PIPELINE_VERSION,
                    RULE_CATALOG["version"],
                    source_collection_id,
                    now,
                    now,
                ),
            ).fetchone()
            if inserted is None:
                existing = c.execute(
                    (
                        "SELECT * FROM synergia.gmes_collections WHERE organization_id "
                        "= %s AND idempotency_key = %s"
                    ),
                    (org_id, idempotency_key),
                ).fetchone()
                if existing["request_hash"] != req_hash:
                    raise GmesError("gmes_idempotency_conflict")
                return self._format_collection(
                    existing, self._load_units(c, existing["id"])
                )
            c.commit()

        # Copy staged artifact reference and publish
        art_key, art_sha, art_size = write_gmes_artifact(
            storage_root, col_id, "rpa", "total-decision.xlsx", xlsx_bytes
        )
        self.record_unit(
            collection_id=col_id,
            channel="rpa",
            unit_key=f"rpa:replay:{source['from_date']}..{source['to_date']}",
            external_organization=str(
                (source.get("rpa_manifest") or {}).get("organization") or "ALL"
            ),
            from_date=source["from_date"],
            to_date=source["to_date"],
            state="done",
            attempts=1,
            row_count=rpa_unit.get("row_count") or 0,
            source_sha256=art_sha,
            artifact_sha256=art_sha,
            artifact_key=art_key,
            size_bytes=art_size,
        )
        for u in all_api_units:
            if u.get("state") == "done" and (
                not u.get("artifact_key") or not u.get("artifact_sha256")
            ):
                continue
            self.record_unit(
                collection_id=col_id,
                channel="api",
                unit_key=str(u["unit_key"]),
                external_organization=str(u["external_organization"]),
                from_date=u["from_date"],
                to_date=u["to_date"],
                state=str(u["state"]),
                attempts=int(u.get("attempts") or 1),
                row_count=u.get("row_count"),
                error_code=u.get("error_code"),
                source_sha256=u.get("source_sha256"),
                artifact_sha256=u.get("artifact_sha256"),
                artifact_key=u.get("artifact_key"),
                size_bytes=u.get("size_bytes"),
            )
        replay_api_state = str(
            source.get("api_state") or ("done" if api_units else "skipped")
        )
        return self.publish_collection(
            collection=dict(inserted),
            xlsx_bytes=xlsx_bytes,
            rpa_manifest=source.get("rpa_manifest") or {},
            reconciliation=reconciliation,
            storage_root=storage_root,
            api_state=replay_api_state,
            revalidate_actor=True,
        )

    def is_collection_cancelled(self, collection_id: UUID) -> bool:
        with self.connect() as c:
            row = c.execute(
                "SELECT state FROM synergia.gmes_collections WHERE id = %s",
                (collection_id,),
            ).fetchone()
            return bool(row and row["state"] == "cancelled")

    def cancel_collection(
        self, *, actor: ActorContext, collection_id: UUID
    ) -> dict[str, Any]:
        cancellable_states = {
            "queued",
            "collecting_rpa",
            "collecting_api",
            "reconciling",
            "processing",
            "awaiting_authentication",
        }
        now = datetime.now(UTC)
        with self.connect() as c:
            row = c.execute(
                "SELECT * FROM synergia.gmes_collections WHERE id = %s FOR UPDATE",
                (collection_id,),
            ).fetchone()
            if row is None:
                raise GmesError("gmes_not_found")
            org_id = UUID(str(row["organization_id"]))
            if not actor.allows("import.create", org_id):
                raise GmesError("gmes_not_found")
            if row["state"] == "cancelled":
                return self._format_collection(row, self._load_units(c, collection_id))
            if row["state"] not in cancellable_states:
                raise GmesError("gmes_cancel_not_allowed")
            updated = c.execute(
                """UPDATE synergia.gmes_collections
                SET state = 'cancelled',
                    rpa_state = CASE
                        WHEN rpa_state = 'pending' THEN 'skipped'
                        ELSE rpa_state
                    END,
                    api_state = CASE
                        WHEN api_state = 'pending' THEN 'skipped'
                        ELSE api_state
                    END,
                    error_code = 'gmes_cancelled',
                    updated_at = %s,
                    finished_at = %s
                WHERE id = %s
                RETURNING *""",
                (now, now, collection_id),
            ).fetchone()
            if row.get("sync_run_id") is not None:
                c.execute(
                    """UPDATE synergia.gmes_sync_runs
                    SET state = 'cancelled', finished_at = %s
                    WHERE id = %s AND state = 'running'""",
                    (now, row["sync_run_id"]),
                )
            self._audit(
                c,
                action="collection_cancelled",
                actor_user_id=actor.user_id,
                session_id=actor.session_id,
                organization_id=org_id,
                entity_id=str(collection_id),
                correlation_id=actor.correlation_id,
                payload={"previous_state": row["state"]},
            )
            units = self._load_units(c, collection_id)
            c.commit()
            return self._format_collection(updated, units)

    @staticmethod
    def _load_units(c: psycopg.Connection, collection_id: UUID) -> list[dict[str, Any]]:
        rows = c.execute(
            """SELECT * FROM synergia.gmes_collection_units
            WHERE collection_id = %s ORDER BY channel ASC, unit_key ASC""",
            (collection_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _format_collection(
        row: dict[str, Any], units: list[dict[str, Any]]
    ) -> dict[str, Any]:
        return {
            "id": row["id"],
            "organization_id": row["organization_id"],
            "executor": row["executor"],
            "from_date": row["from_date"],
            "to_date": row["to_date"],
            "state": row["state"],
            "rpa_state": row["rpa_state"],
            "api_state": row["api_state"],
            "source_organizations": row.get("source_organizations") or [],
            "rpa_manifest": row.get("rpa_manifest"),
            "reconciliation_summary": row.get("reconciliation_summary"),
            "execution_id": row.get("execution_id"),
            "error_code": row.get("error_code"),
            "replay_of": row.get("replay_of"),
            "accepted": int(row.get("accepted") or 0),
            "rejected": int(row.get("rejected") or 0),
            "duplicates": int(row.get("duplicates") or 0),
            "units_expected": len(units),
            "units_done": sum(1 for u in units if u["state"] == "done"),
            "units_failed": sum(1 for u in units if u["state"] == "failed"),
            "units": units,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "finished_at": row.get("finished_at"),
        }
