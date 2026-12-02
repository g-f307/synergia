"""PostgreSQL persistence for GERP OQC WIP Check scheduling, progress, and results."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from datetime import time as clock_time
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import psycopg
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.authorization import ActorContext, AuthorizationRepository
from app.errors import ApiError
from app.gerp_rpa_contract import DEFAULT_RESPONSIBILITIES, ProgressUpdate

ACTIVE_STATES = ("queued", "collecting", "publishing")
DEFAULT_TIMEZONE = "America/Manaus"
DEFAULT_DAILY_TIME = "08:00"
DEFAULT_LOOKBACK_DAYS = 1


class GerpDelegationError(RuntimeError):
    """Raised when the delegated user or organization is no longer authorized."""


def compute_next_run_at(
    timezone: str, daily_time: str, now: datetime | None = None
) -> datetime:
    reference = (now or datetime.now(UTC)).astimezone(UTC)
    zone = ZoneInfo(timezone)
    local = reference.astimezone(zone)
    hour, minute = (int(part) for part in daily_time.split(":", 1))
    candidate = datetime.combine(local.date(), clock_time(hour, minute), tzinfo=zone)
    # Compare instants in UTC, not wall times: fold=0 selects the first repeated hour;
    # a skipped local hour normalizes forward through the UTC conversion.
    if candidate.astimezone(UTC) <= reference:
        candidate = datetime.combine(
            local.date() + timedelta(days=1),
            clock_time(hour, minute),
            tzinfo=zone,
        )
    return candidate.astimezone(UTC)


def require_delegation(
    connection: psycopg.Connection, actor_id: UUID, organization_id: UUID
) -> None:
    with connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            """
            SELECT 1 FROM synergia.identity_users
            WHERE id = %s AND status = 'active' FOR SHARE
            """,
            (actor_id,),
        )
        if cursor.fetchone() is None:
            raise GerpDelegationError("gerp_delegation_revoked")
        cursor.execute(
            """
            SELECT 1 FROM synergia.iam_organizations
            WHERE id = %s AND is_active FOR SHARE
            """,
            (organization_id,),
        )
        if cursor.fetchone() is None:
            raise GerpDelegationError("gerp_delegation_revoked")
        permissions = AuthorizationRepository._permissions(
            cursor, actor_id, datetime.now(UTC)
        )
        for permission in ("import.create", "import.read"):
            scopes = permissions.get(permission, ())
            if None not in scopes and organization_id not in scopes:
                raise GerpDelegationError("gerp_delegation_revoked")


def record_audit(
    connection: psycopg.Connection,
    actor_id: UUID,
    organization_id: UUID,
    entity_id: str,
    event: str,
    **data: Any,
) -> None:
    connection.execute(
        """
        INSERT INTO synergia.identity_access_events
            (event_key, actor_user_id, organization_id, entity_type, entity_id, payload)
        VALUES (%s, %s, %s, 'gerp_rpa_run', %s, %s)
        """,
        (f"gerp.{event}", actor_id, organization_id, entity_id, Jsonb(data)),
    )


class GerpRpaRepository:
    def __init__(self, database_url: str) -> None:
        self._database_url = database_url

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(self._database_url, row_factory=dict_row)

    def list_organizations(self, actor: ActorContext) -> list[dict[str, Any]]:
        scopes = actor.scopes_for("import.read")
        if not scopes:
            return []
        with self._connect() as conn, conn.cursor() as cursor:
            if None in scopes:
                cursor.execute(
                    """
                    SELECT id, organization_code, display_name
                    FROM synergia.iam_organizations
                    WHERE is_active
                    ORDER BY display_name, organization_code
                    """
                )
            else:
                cursor.execute(
                    """
                    SELECT id, organization_code, display_name
                    FROM synergia.iam_organizations
                    WHERE is_active AND id = ANY(%s)
                    ORDER BY display_name, organization_code
                    """,
                    (list(scopes),),
                )
            return list(cursor.fetchall())

    def get_sync_status(
        self, organization_id: UUID, actor: ActorContext
    ) -> dict[str, Any]:
        with self._connect() as conn, conn.cursor() as cursor:
            cursor.execute(
                "SELECT id FROM synergia.iam_organizations WHERE id = %s AND is_active",
                (organization_id,),
            )
            if cursor.fetchone() is None:
                raise ApiError(
                    404, "gerp_organization_not_found", "Organização não encontrada"
                )
            cursor.execute(
                """
                SELECT enabled, timezone, daily_time, lookback_days, responsibilities,
                       next_run_at, updated_at
                FROM synergia.gerp_rpa_schedules
                WHERE organization_id = %s
                """,
                (organization_id,),
            )
            schedule = cursor.fetchone()
            cursor.execute(
                """
                SELECT r.id, r.organization_id, r.trigger_type, r.scheduled_day,
                       r.from_date, r.to_date, r.responsibilities, r.state, r.stage,
                       r.progress_percent, r.current_organization,
                       r.completed_organizations, r.total_organizations,
                       r.attempts, r.error_code, r.created_at, r.started_at,
                       r.finished_at, r.updated_at,
                       (p.document ->> 'status') AS result_status,
                       (p.document ->> 'total_registros')::integer AS total_records
                FROM synergia.gerp_rpa_runs r
                LEFT JOIN synergia.gerp_rpa_publications p
                    ON p.organization_id = r.organization_id
                   AND p.fingerprint = r.fingerprint
                WHERE r.organization_id = %s
                ORDER BY r.created_at DESC
                LIMIT 10
                """,
                (organization_id,),
            )
            runs = list(cursor.fetchall())

        active_run = next((row for row in runs if row["state"] in ACTIVE_STATES), None)
        latest_run = runs[0] if runs else None
        can_manage = actor.allows("import.create", organization_id)
        can_read_holds = actor.allows("business.read", organization_id)
        return {
            "organization_id": organization_id,
            "enabled": schedule["enabled"] if schedule else False,
            "timezone": schedule["timezone"] if schedule else DEFAULT_TIMEZONE,
            "daily_time": schedule["daily_time"] if schedule else DEFAULT_DAILY_TIME,
            "lookback_days": (
                schedule["lookback_days"] if schedule else DEFAULT_LOOKBACK_DAYS
            ),
            "responsibilities": (
                list(schedule["responsibilities"])
                if schedule
                else list(DEFAULT_RESPONSIBILITIES)
            ),
            "next_run_at": schedule["next_run_at"] if schedule else None,
            "updated_at": schedule["updated_at"] if schedule else None,
            "can_manage": can_manage,
            "can_read_holds": can_read_holds,
            "active_run": active_run,
            "latest_run": latest_run,
            "recent_runs": runs,
        }

    def upsert_schedule(
        self,
        organization_id: UUID,
        actor: ActorContext,
        *,
        enabled: bool,
        timezone: str,
        daily_time: str,
        lookback_days: int,
        responsibilities: list[str],
    ) -> dict[str, Any]:
        next_run_at = compute_next_run_at(timezone, daily_time) if enabled else None
        with self._connect() as conn:
            with conn.transaction():
                with conn.cursor() as cursor:
                    cursor.execute(
                        "SELECT id FROM synergia.iam_organizations "
                        "WHERE id = %s AND is_active",
                        (organization_id,),
                    )
                    if cursor.fetchone() is None:
                        raise ApiError(
                            404,
                            "gerp_organization_not_found",
                            "Organização não encontrada",
                        )
                    cursor.execute(
                        """
                        INSERT INTO synergia.gerp_rpa_schedules AS schedule (
                            organization_id, enabled, timezone, daily_time,
                            lookback_days, responsibilities, configured_by,
                            next_run_at, updated_at
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, clock_timestamp())
                        ON CONFLICT (organization_id) DO UPDATE
                        SET enabled = EXCLUDED.enabled,
                            timezone = EXCLUDED.timezone,
                            daily_time = EXCLUDED.daily_time,
                            lookback_days = EXCLUDED.lookback_days,
                            responsibilities = EXCLUDED.responsibilities,
                            configured_by = EXCLUDED.configured_by,
                            next_run_at = EXCLUDED.next_run_at,
                            updated_at = clock_timestamp()
                        WHERE (schedule.enabled, schedule.timezone, schedule.daily_time,
                               schedule.lookback_days, schedule.responsibilities,
                               schedule.configured_by)
                              IS DISTINCT FROM
                              (EXCLUDED.enabled, EXCLUDED.timezone, EXCLUDED.daily_time,
                               EXCLUDED.lookback_days, EXCLUDED.responsibilities,
                               EXCLUDED.configured_by)
                        """,
                        (
                            organization_id,
                            enabled,
                            timezone,
                            daily_time,
                            lookback_days,
                            sorted(responsibilities),
                            actor.user_id,
                            next_run_at,
                        ),
                    )
                    if cursor.rowcount:
                        cancelled = cursor.execute(
                            """
                            UPDATE synergia.gerp_rpa_runs
                            SET state = 'cancelled', stage = 'cancelled',
                                error_code = 'gerp_schedule_changed',
                                finished_at = clock_timestamp(),
                                updated_at = clock_timestamp()
                            WHERE organization_id = %s AND trigger_type = 'scheduled'
                              AND state IN ('queued', 'collecting', 'publishing')
                            RETURNING id
                            """,
                            (organization_id,),
                        ).fetchall()
                        for run in cancelled:
                            record_audit(
                                conn,
                                actor.user_id,
                                organization_id,
                                str(run["id"]),
                                "collection_cancelled",
                                reason="schedule_changed",
                            )
                record_audit(
                    conn,
                    actor.user_id,
                    organization_id,
                    str(organization_id),
                    "schedule_updated",
                    enabled=enabled,
                    timezone=timezone,
                    daily_time=daily_time,
                    lookback_days=lookback_days,
                    responsibilities=sorted(responsibilities),
                )
        return self.get_sync_status(organization_id, actor)

    def enqueue_manual_run(
        self,
        organization_id: UUID,
        actor: ActorContext,
        *,
        from_date: date | None = None,
        to_date: date | None = None,
    ) -> dict[str, Any]:
        run_id = uuid4()
        with self._connect() as conn:
            try:
                with conn.transaction():
                    with conn.cursor() as cursor:
                        cursor.execute(
                            "SELECT id FROM synergia.iam_organizations "
                            "WHERE id = %s AND is_active",
                            (organization_id,),
                        )
                        if cursor.fetchone() is None:
                            raise ApiError(
                                404,
                                "gerp_organization_not_found",
                                "Organização não encontrada",
                            )
                        cursor.execute(
                            """
                            SELECT timezone, lookback_days, responsibilities
                            FROM synergia.gerp_rpa_schedules
                            WHERE organization_id = %s
                            """,
                            (organization_id,),
                        )
                        schedule = cursor.fetchone()
                        tz_name = schedule["timezone"] if schedule else DEFAULT_TIMEZONE
                        lookback = (
                            schedule["lookback_days"]
                            if schedule
                            else DEFAULT_LOOKBACK_DAYS
                        )
                        responsibilities = (
                            list(schedule["responsibilities"])
                            if schedule
                            else list(DEFAULT_RESPONSIBILITIES)
                        )
                        today = datetime.now(ZoneInfo(tz_name)).date()
                        end = to_date or today
                        start = from_date or (end - timedelta(days=lookback - 1))
                        if start > end:
                            raise ApiError(
                                422,
                                "gerp_invalid_period",
                                "Data inicial deve ser anterior ou igual à final",
                            )
                        cursor.execute(
                            """
                            INSERT INTO synergia.gerp_rpa_runs
                                (id, organization_id, requested_by, trigger_type,
                                 scheduled_day, from_date, to_date, responsibilities,
                                 state, stage, progress_percent, total_organizations)
                            VALUES (%s, %s, %s, 'manual', %s, %s, %s, %s,
                                    'queued', 'queued', 0, %s)
                            """,
                            (
                                run_id,
                                organization_id,
                                actor.user_id,
                                end,
                                start,
                                end,
                                sorted(responsibilities),
                                len(responsibilities),
                            ),
                        )
                    record_audit(
                        conn,
                        actor.user_id,
                        organization_id,
                        str(run_id),
                        "manual_run_queued",
                        from_date=start.isoformat(),
                        to_date=end.isoformat(),
                        responsibilities=sorted(responsibilities),
                    )
            except UniqueViolation:
                raise ApiError(
                    409,
                    "gerp_run_already_active",
                    "Já existe uma coleta GERP em andamento para esta organização",
                ) from None
        return self.get_sync_status(organization_id, actor)

    def enqueue_due_scheduled_runs(self, now: datetime | None = None) -> int:
        current = now or datetime.now(UTC)
        enqueued = 0
        with self._connect() as conn, conn.transaction():
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT organization_id, timezone, daily_time, lookback_days,
                           responsibilities, configured_by
                    FROM synergia.gerp_rpa_schedules
                    WHERE enabled AND next_run_at IS NOT NULL AND next_run_at <= %s
                    ORDER BY organization_id
                    FOR UPDATE SKIP LOCKED
                    """,
                    (current,),
                )
                due = list(cursor.fetchall())
            for item in due:
                org_id = item["organization_id"]
                actor_id = item["configured_by"]
                tz = ZoneInfo(item["timezone"])
                day = current.astimezone(tz).date()
                start = day - timedelta(days=item["lookback_days"] - 1)
                next_at = compute_next_run_at(
                    item["timezone"], item["daily_time"], current
                )
                run_id = uuid4()
                try:
                    with conn.transaction():
                        require_delegation(conn, actor_id, org_id)
                        conn.execute(
                            """
                            INSERT INTO synergia.gerp_rpa_runs
                                (id, organization_id, requested_by, trigger_type,
                                 scheduled_day, from_date, to_date, responsibilities,
                                 state, stage, progress_percent, total_organizations)
                            VALUES (%s, %s, %s, 'scheduled', %s, %s, %s, %s,
                                    'queued', 'queued', 0, %s)
                            """,
                            (
                                run_id,
                                org_id,
                                actor_id,
                                day,
                                start,
                                day,
                                sorted(item["responsibilities"]),
                                len(item["responsibilities"]),
                            ),
                        )
                        conn.execute(
                            """
                            UPDATE synergia.gerp_rpa_schedules
                            SET next_run_at = %s, updated_at = clock_timestamp()
                            WHERE organization_id = %s
                            """,
                            (next_at, org_id),
                        )
                        record_audit(
                            conn,
                            actor_id,
                            org_id,
                            str(run_id),
                            "scheduled_run_queued",
                            scheduled_day=day.isoformat(),
                        )
                    enqueued += 1
                except (UniqueViolation, GerpDelegationError):
                    with conn.transaction():
                        conn.execute(
                            """
                            UPDATE synergia.gerp_rpa_schedules
                            SET next_run_at = %s, updated_at = clock_timestamp()
                            WHERE organization_id = %s
                            """,
                            (next_at, org_id),
                        )
        return enqueued

    def claim_next_queued_run(self) -> dict[str, Any] | None:
        with self._connect() as conn:
            with conn.transaction():
                with conn.cursor() as cursor:
                    cursor.execute(
                        """
                        SELECT id, organization_id, requested_by, trigger_type,
                               scheduled_day, from_date, to_date,
                               responsibilities, attempts
                        FROM synergia.gerp_rpa_runs
                        WHERE state = 'queued'
                        ORDER BY created_at ASC
                        LIMIT 1
                        FOR UPDATE SKIP LOCKED
                        """
                    )
                    job = cursor.fetchone()
                    if job is None:
                        return None
                    try:
                        require_delegation(
                            conn, job["requested_by"], job["organization_id"]
                        )
                    except GerpDelegationError as exc:
                        cursor.execute(
                            """
                            UPDATE synergia.gerp_rpa_runs
                            SET state = 'failed', stage = 'failed', error_code = %s,
                                finished_at = clock_timestamp(),
                                updated_at = clock_timestamp()
                            WHERE id = %s
                            """,
                            (str(exc), job["id"]),
                        )
                        record_audit(
                            conn,
                            job["requested_by"],
                            job["organization_id"],
                            str(job["id"]),
                            "collection_failed",
                            error_code=str(exc),
                        )
                        return None
                    cursor.execute(
                        """
                        UPDATE synergia.gerp_rpa_runs
                        SET state = 'collecting',
                            stage = 'starting',
                            progress_percent = 5,
                            attempts = attempts + 1,
                            error_code = NULL,
                            started_at = COALESCE(started_at, clock_timestamp()),
                            updated_at = clock_timestamp()
                        WHERE id = %s
                        RETURNING id, organization_id, requested_by, trigger_type,
                                  scheduled_day, from_date, to_date, responsibilities,
                                  attempts
                        """,
                        (job["id"],),
                    )
                    claimed = cursor.fetchone()
                    record_audit(
                        conn,
                        claimed["requested_by"],
                        claimed["organization_id"],
                        str(claimed["id"]),
                        "collection_started",
                        attempt=claimed["attempts"],
                        trigger_type=claimed["trigger_type"],
                    )
                    return claimed

    def fail_interrupted_runs(self) -> None:
        """Called with the worker's exclusive advisory lock before claiming a run."""
        with self._connect() as conn, conn.transaction():
            rows = conn.execute(
                """
                UPDATE synergia.gerp_rpa_runs
                SET state = 'failed', stage = 'failed',
                    error_code = 'gerp_worker_interrupted',
                    finished_at = clock_timestamp(), updated_at = clock_timestamp()
                WHERE state IN ('collecting', 'publishing')
                RETURNING id, organization_id, requested_by
                """
            ).fetchall()
            for row in rows:
                record_audit(
                    conn,
                    row["requested_by"],
                    row["organization_id"],
                    str(row["id"]),
                    "collection_failed",
                    error_code="gerp_worker_interrupted",
                )

    def update_progress(self, run_id: UUID, update: ProgressUpdate) -> None:
        state = "publishing" if update.stage == "publishing" else "collecting"
        with self._connect() as conn:
            with conn.transaction():
                conn.execute(
                    """
                    UPDATE synergia.gerp_rpa_runs
                    SET state = %s,
                        stage = %s,
                        progress_percent = %s,
                        current_organization = COALESCE(%s, current_organization),
                        completed_organizations = COALESCE(%s, completed_organizations),
                        total_organizations = COALESCE(%s, total_organizations),
                        updated_at = clock_timestamp()
                    WHERE id = %s AND state IN ('collecting', 'publishing')
                    """,
                    (
                        state,
                        update.stage,
                        update.percent,
                        update.organization,
                        update.completed_organizations,
                        update.total_organizations,
                        run_id,
                    ),
                )

    def complete_run(
        self,
        run_id: UUID,
        organization_id: UUID,
        actor_id: UUID,
        document: dict[str, Any],
        fingerprint: str,
    ) -> bool:
        total_orgs = len(document.get("organizacoes", []))
        with self._connect() as conn:
            with conn.transaction():
                require_delegation(conn, actor_id, organization_id)
                with conn.cursor() as cursor:
                    cursor.execute(
                        """
                        SELECT state FROM synergia.gerp_rpa_runs
                        WHERE id = %s AND organization_id = %s AND requested_by = %s
                        FOR UPDATE
                        """,
                        (run_id, organization_id, actor_id),
                    )
                    current = cursor.fetchone()
                    if current is None or current["state"] != "publishing":
                        return False
                conn.execute(
                    """
                    INSERT INTO synergia.gerp_rpa_publications
                        (organization_id, fingerprint, document)
                    VALUES (%s, %s, %s)
                    ON CONFLICT DO NOTHING
                    """,
                    (organization_id, fingerprint, Jsonb(document)),
                )
                conn.execute(
                    """
                    UPDATE synergia.gerp_rpa_runs
                    SET state = 'completed',
                        stage = 'completed',
                        progress_percent = 100,
                        current_organization = NULL,
                        completed_organizations = %s,
                        total_organizations = %s,
                        fingerprint = %s,
                        error_code = NULL,
                        finished_at = clock_timestamp(),
                        updated_at = clock_timestamp()
                    WHERE id = %s
                    """,
                    (total_orgs, total_orgs, fingerprint, run_id),
                )
                record_audit(
                    conn,
                    actor_id,
                    organization_id,
                    str(run_id),
                    "collection_completed",
                    records=document["total_registros"],
                    responsibilities=total_orgs,
                )
        return True

    def cancel_active_run(
        self, organization_id: UUID, actor: ActorContext
    ) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.transaction():
                with conn.cursor() as cursor:
                    cursor.execute(
                        """
                        UPDATE synergia.gerp_rpa_runs
                        SET state = 'cancelled',
                            stage = 'cancelled',
                            error_code = 'gerp_cancelled_by_user',
                            finished_at = clock_timestamp(),
                            updated_at = clock_timestamp()
                        WHERE organization_id = %s
                          AND state IN ('queued', 'collecting', 'publishing')
                        RETURNING id
                        """,
                        (organization_id,),
                    )
                    cancelled = cursor.fetchone()
                if cancelled is not None:
                    record_audit(
                        conn,
                        actor.user_id,
                        organization_id,
                        str(cancelled["id"]),
                        "collection_cancelled",
                    )
        return self.get_sync_status(organization_id, actor)

    def is_run_cancelled(self, run_id: UUID) -> bool:
        with self._connect() as conn, conn.cursor() as cursor:
            cursor.execute(
                "SELECT state FROM synergia.gerp_rpa_runs WHERE id = %s",
                (run_id,),
            )
            row = cursor.fetchone()
            return row is None or row["state"] == "cancelled"

    def fail_run(
        self,
        run_id: UUID,
        organization_id: UUID,
        actor_id: UUID,
        error_code: str,
    ) -> None:
        with self._connect() as conn:
            with conn.transaction():
                failure = conn.execute(
                    """
                    UPDATE synergia.gerp_rpa_runs
                    SET state = 'failed',
                        stage = 'failed',
                        error_code = %s,
                        finished_at = clock_timestamp(),
                        updated_at = clock_timestamp()
                    WHERE id = %s AND organization_id = %s AND requested_by = %s
                      AND state IN ('collecting', 'publishing')
                    RETURNING id
                    """,
                    (error_code, run_id, organization_id, actor_id),
                ).fetchone()
                if failure is None:
                    return
                record_audit(
                    conn,
                    actor_id,
                    organization_id,
                    str(run_id),
                    "collection_failed",
                    error_code=error_code,
                )

    def get_wip_check(
        self,
        organization_id: UUID,
        *,
        run_id: UUID | None = None,
        scheduled_day: date | None = None,
        page: int = 1,
        page_size: int = 50,
        include_holds: bool = False,
    ) -> dict[str, Any]:
        with self._connect() as conn, conn.cursor() as cursor:
            if run_id is not None:
                cursor.execute(
                    """
                    SELECT r.id, r.organization_id, r.trigger_type, r.scheduled_day,
                           r.from_date, r.to_date, r.responsibilities, r.state, r.stage,
                           r.progress_percent, r.current_organization,
                           r.completed_organizations, r.total_organizations,
                           r.attempts, r.error_code, r.created_at, r.started_at,
                           r.finished_at, r.updated_at, p.document
                    FROM synergia.gerp_rpa_runs r
                    JOIN synergia.iam_organizations o
                        ON o.id = r.organization_id AND o.is_active
                    LEFT JOIN synergia.gerp_rpa_publications p
                        ON p.organization_id = r.organization_id
                       AND p.fingerprint = r.fingerprint
                    WHERE r.organization_id = %s AND r.id = %s
                    """,
                    (organization_id, run_id),
                )
            else:
                cursor.execute(
                    """
                    SELECT r.id, r.organization_id, r.trigger_type, r.scheduled_day,
                           r.from_date, r.to_date, r.responsibilities, r.state, r.stage,
                           r.progress_percent, r.current_organization,
                           r.completed_organizations, r.total_organizations,
                           r.attempts, r.error_code, r.created_at, r.started_at,
                           r.finished_at, r.updated_at, p.document
                    FROM synergia.gerp_rpa_runs r
                    JOIN synergia.iam_organizations o
                        ON o.id = r.organization_id AND o.is_active
                    LEFT JOIN synergia.gerp_rpa_publications p
                        ON p.organization_id = r.organization_id
                       AND p.fingerprint = r.fingerprint
                    WHERE r.organization_id = %s
                      AND (%s::date IS NULL OR r.scheduled_day = %s)
                    ORDER BY r.created_at DESC
                    LIMIT 1
                    """,
                    (organization_id, scheduled_day, scheduled_day),
                )
            row = cursor.fetchone()
        if row is None:
            raise ApiError(
                404, "gerp_collection_not_found", "Coleta GERP não encontrada"
            )
        document = row.pop("document")
        if document is not None and include_holds:
            start = (page - 1) * page_size
            document = dict(document)
            document["holds"] = document["holds"][start : start + page_size]
        else:
            document = None
        return row | {"result": document, "page": page, "page_size": page_size}
