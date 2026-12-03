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
            due_rows = connection.execute(
                """
                SELECT r.id, r.organization_id, r.current_revision, r.next_run_at,
                       v.configured_by, v.definition
                FROM synergia.report_email_routines r
                JOIN synergia.report_email_revisions v
                  ON v.routine_id = r.id AND v.revision = r.current_revision
                WHERE r.next_run_at IS NOT NULL AND r.next_run_at <= %s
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
        scheduled_at: datetime = row["next_run_at"]
        definition = ReportEmailRoutine.model_validate(row["definition"])
        if not definition.enabled:
            connection.execute(
                "UPDATE synergia.report_email_routines "
                "SET next_run_at = NULL, updated_at = now() WHERE id = %s",
                (routine_id,),
            )
            return {"routine_id": routine_id, "outcome": "paused"}

        active = connection.execute(
            """
            SELECT id, state FROM synergia.report_email_occurrences
            WHERE routine_id = %s
              AND state IN (
                'queued', 'generating', 'ready', 'enqueued', 'sending', 'uncertain'
              )
            LIMIT 1
            """,
            (routine_id,),
        ).fetchone()
        if active is not None:
            if active["state"] == "uncertain":
                return {
                    "routine_id": routine_id,
                    "outcome": "blocked_uncertain",
                    "occurrence_id": active["id"],
                }
            return {
                "routine_id": routine_id,
                "outcome": "skipped_active",
                "occurrence_id": active["id"],
            }

        delegator = delegated_actor(connection, row["configured_by"], uuid4())
        next_run = compute_next_routine_run_at(definition, max(reference, scheduled_at))
        try:
            _authorize(connection, delegator, org_id, definition)
        except ApiError as exc:
            start, end = report_window(
                scheduled_at, definition.lookback_days, definition.timezone
            )
            occurrence_id = uuid4()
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
                        occurrence_id,
                        routine_id,
                        org_id,
                        revision,
                        delegator.user_id,
                        uuid4(),
                        scheduled_at,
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
            }

        start, end = report_window(
            scheduled_at, definition.lookback_days, definition.timezone
        )
        occurrence_id = uuid4()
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
                        occurrence_id,
                        routine_id,
                        org_id,
                        revision,
                        delegator.user_id,
                        uuid4(),
                        scheduled_at,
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
            "next_run_at": next_run,
        }
