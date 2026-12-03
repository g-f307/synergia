"""Durable UTC scheduler for periodic report email routines."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import psycopg
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row

from app.errors import ApiError
from app.report_email_contracts import (
    ReportEmailRoutine,
    compute_next_routine_run_at,
    report_window,
)
from app.report_email_pipeline import delegated_actor
from app.report_email_repository import _authorize, _event

SCHEDULER_LOCK = (254, 1)
MAX_MISSED_SLOTS_RECORDED = 366


def _overdue_slots(
    definition: ReportEmailRoutine, first_due: datetime, reference: datetime
) -> list[datetime]:
    slots = [first_due.astimezone(UTC)]
    cursor = slots[0]
    while len(slots) < MAX_MISSED_SLOTS_RECORDED:
        nxt = compute_next_routine_run_at(definition, cursor)
        if nxt is None or nxt > reference:
            break
        slots.append(nxt)
        cursor = nxt
    return slots


class ReportEmailScheduler:
    """Enqueues due scheduled report routines without duplicating occurrences."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    def enqueue_due_routines(
        self,
        *,
        now: datetime | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Invalid scheduler batch size")
        reference = (now or datetime.now(UTC)).astimezone(UTC)
        results: list[dict[str, Any]] = []
        with psycopg.connect(self.database_url, row_factory=dict_row) as connection:
            if not connection.execute(
                "SELECT pg_try_advisory_xact_lock(%s, %s) AS acquired",
                SCHEDULER_LOCK,
            ).fetchone()["acquired"]:
                return []
            # Exclude routines blocked by active or uncertain occurrences so they
            # never starve healthy routines in the same batch.
            due_rows = connection.execute(
                """
                SELECT r.id, r.organization_id, r.current_revision, r.next_run_at,
                       v.configured_by, v.definition
                FROM synergia.report_email_routines r
                JOIN synergia.report_email_revisions v
                  ON v.routine_id = r.id AND v.revision = r.current_revision
                WHERE r.next_run_at IS NOT NULL
                  AND r.next_run_at <= %s
                  AND NOT EXISTS (
                      SELECT 1 FROM synergia.report_email_occurrences o
                      WHERE o.routine_id = r.id
                        AND o.state IN (
                            'queued', 'generating', 'ready',
                            'enqueued', 'sending', 'uncertain'
                        )
                  )
                ORDER BY r.next_run_at, r.id
                LIMIT %s
                FOR UPDATE OF r SKIP LOCKED
                """,
                (reference, limit),
            ).fetchall()
            for row in due_rows:
                results.append(self._process_due_row(connection, row, reference))
        return results

    def _process_due_row(
        self,
        connection: psycopg.Connection,
        row: dict[str, Any],
        reference: datetime,
    ) -> dict[str, Any]:
        routine_id = row["id"]
        org_id = row["organization_id"]
        revision = row["current_revision"]
        first_due: datetime = row["next_run_at"].astimezone(UTC)
        definition = ReportEmailRoutine.model_validate(row["definition"])
        if not definition.enabled:
            connection.execute(
                "UPDATE synergia.report_email_routines "
                "SET next_run_at = NULL, updated_at = now() WHERE id = %s",
                (routine_id,),
            )
            return {"routine_id": routine_id, "outcome": "paused"}

        overdue = _overdue_slots(definition, first_due, reference)
        missed_slots = overdue[:-1]
        target_slot = overdue[-1]
        next_run = compute_next_routine_run_at(definition, max(reference, target_slot))
        delegator = delegated_actor(connection, row["configured_by"], uuid4())

        # Record any earlier skipped slots caused by downtime before reserving latest.
        skipped_count = 0
        for missed in missed_slots:
            m_start, m_end = report_window(
                missed, definition.lookback_days, definition.timezone
            )
            with connection.transaction():
                skipped = connection.execute(
                    """
                    INSERT INTO synergia.report_email_occurrences (
                        id, routine_id, organization_id, revision, requested_by,
                        request_id, trigger_type, scheduled_at, period_start,
                        period_end, state, failure_code
                    )
                    VALUES (
                        %s, %s, %s, %s, %s, %s, 'scheduled', %s, %s, %s,
                        'skipped', 'missed_due_to_downtime'
                    )
                    ON CONFLICT DO NOTHING
                    RETURNING id
                    """,
                    (
                        uuid4(),
                        routine_id,
                        org_id,
                        revision,
                        delegator.user_id,
                        uuid4(),
                        missed,
                        m_start,
                        m_end,
                    ),
                ).fetchone()
                if skipped is not None:
                    skipped_count += 1
                    _event(
                        connection,
                        delegator,
                        routine_id,
                        org_id,
                        revision,
                        "skipped",
                        occurrence_id=skipped["id"],
                        details={"reason": "missed_due_to_downtime"},
                    )

        try:
            _authorize(connection, delegator, org_id, definition)
        except ApiError as exc:
            start, end = report_window(
                target_slot, definition.lookback_days, definition.timezone
            )
            with connection.transaction():
                inserted = connection.execute(
                    """
                    INSERT INTO synergia.report_email_occurrences (
                        id, routine_id, organization_id, revision, requested_by,
                        request_id, trigger_type, scheduled_at, period_start,
                        period_end, state, failure_code
                    )
                    VALUES (
                        %s, %s, %s, %s, %s, %s, 'scheduled', %s, %s, %s, 'blocked', %s
                    )
                    ON CONFLICT DO NOTHING
                    RETURNING id
                    """,
                    (
                        uuid4(),
                        routine_id,
                        org_id,
                        revision,
                        delegator.user_id,
                        uuid4(),
                        target_slot,
                        start,
                        end,
                        exc.code,
                    ),
                ).fetchone()
                if inserted is not None:
                    _event(
                        connection,
                        delegator,
                        routine_id,
                        org_id,
                        revision,
                        "blocked",
                        occurrence_id=inserted["id"],
                    )
                connection.execute(
                    "UPDATE synergia.report_email_routines "
                    "SET next_run_at = %s, updated_at = now() WHERE id = %s",
                    (next_run, routine_id),
                )
            return {
                "routine_id": routine_id,
                "outcome": "blocked_authorization",
                "failure_code": exc.code,
                "skipped_overdue": skipped_count,
            }

        start, end = report_window(
            target_slot, definition.lookback_days, definition.timezone
        )
        try:
            with connection.transaction():
                inserted = connection.execute(
                    """
                    INSERT INTO synergia.report_email_occurrences (
                        id, routine_id, organization_id, revision, requested_by,
                        request_id, trigger_type, scheduled_at, period_start,
                        period_end
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, 'scheduled', %s, %s, %s)
                    ON CONFLICT DO NOTHING
                    RETURNING id
                    """,
                    (
                        uuid4(),
                        routine_id,
                        org_id,
                        revision,
                        delegator.user_id,
                        uuid4(),
                        target_slot,
                        start,
                        end,
                    ),
                ).fetchone()
                if inserted is not None:
                    _event(
                        connection,
                        delegator,
                        routine_id,
                        org_id,
                        revision,
                        "occurrence_reserved",
                        occurrence_id=inserted["id"],
                    )
                connection.execute(
                    "UPDATE synergia.report_email_routines "
                    "SET next_run_at = %s, updated_at = now() WHERE id = %s",
                    (next_run, routine_id),
                )
        except UniqueViolation:
            return {"routine_id": routine_id, "outcome": "skipped_active"}
        return {
            "routine_id": routine_id,
            "outcome": "reserved" if inserted is not None else "already_reserved",
            "occurrence_id": inserted["id"] if inserted is not None else None,
            "scheduled_at": target_slot,
            "skipped_overdue": skipped_count,
            "next_run_at": next_run,
        }
