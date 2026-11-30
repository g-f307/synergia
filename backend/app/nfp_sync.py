"""Calendar-month synchronization using the existing durable per-day collector.

One outstanding day per destination bounds pressure on the corporate API. The
manager grants a durable, revocable delegation, not a permanent login session.
"""

# SQL statements retain alignment for review.
# ruff: noqa: E501
from __future__ import annotations

import calendar
from contextlib import contextmanager
from datetime import UTC, date, datetime, time, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo, available_timezones

from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, field_validator

from app.authorization import ActorContext, AuthorizationRepository
from app.nfp_contract import NfpError
from app.nfp_repository import NfpRepository


class ScheduleInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool
    timezone: str = "America/Manaus"
    daily_time: str = "02:00"

    @field_validator("timezone")
    @classmethod
    def valid_zone(cls, value):
        if value not in available_timezones():
            raise ValueError("Use um fuso IANA válido")
        return value

    @field_validator("daily_time")
    @classmethod
    def valid_hour(cls, value):
        try:
            parsed = time.fromisoformat(value)
        except ValueError:
            raise ValueError("Use HH:MM") from None
        if parsed.strftime("%H:%M") != value:
            raise ValueError("Use HH:MM")
        return value


def window_days(today: date) -> list[date]:
    year, month = (
        (today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)
    )
    first = date(year, month, min(today.day, calendar.monthrange(year, month)[1]))
    return [today - timedelta(days=i) for i in range((today - first).days + 1)]


def next_daily(now: datetime, zone: str, hour: str) -> datetime:
    local = now.astimezone(ZoneInfo(zone))
    candidate = datetime.combine(local.date(), time.fromisoformat(hour), local.tzinfo)
    # Compare instants, not wall times: fold=0 selects the first repeated hour;
    # a skipped local hour normalizes forward through the UTC conversion.
    if candidate.astimezone(UTC) <= now:
        candidate += timedelta(days=1)
    return candidate.astimezone(UTC)


class QueueInTransaction(NfpRepository):
    def __init__(self, url, connection):
        super().__init__(url)
        self.connection = connection

    @contextmanager
    def connect(self, **_):
        with self.connection.transaction():
            yield self.connection


class SyncRepository(NfpRepository):
    def audit_settings(self, c, actor, org, action, payload):
        c.execute(
            """INSERT INTO synergia.identity_access_events
            (event_key,actor_user_id,session_id,organization_id,entity_type,entity_id,correlation_id,payload)
            VALUES (%s,%s,%s,%s,'nfp_sync_settings',%s,%s,%s)""",
            (
                "nfp." + action,
                actor.user_id,
                actor.session_id,
                org,
                str(org),
                actor.correlation_id,
                Jsonb(payload),
            ),
        )

    def delegation(self, settings, now):
        grants = AuthorizationRepository(self.database_url).delegated_permissions(
            settings["configured_by"], now
        )
        actor = ActorContext(
            settings["configured_by"],
            settings["session_id"],
            uuid4(),
            grants or {},
            uuid4(),
        )
        return (
            actor
            if all(
                actor.allows(p, settings["organization_id"])
                for p in ("nfp.manage", "import.create", "import.read")
            )
            else None
        )

    def configure(self, actor, organization_id, payload: ScheduleInput, now):
        if not all(
            actor.allows(p, organization_id)
            for p in ("nfp.manage", "import.create", "import.read")
        ):
            raise NfpError("nfp_access_denied")
        with self.connect() as c:
            if not c.execute(
                "SELECT 1 FROM synergia.iam_organizations WHERE id=%s AND is_active",
                (organization_id,),
            ).fetchone():
                raise NfpError("nfp_access_denied")
            # Serialize first insert and updates as well as scheduler ticks.
            c.execute("SELECT pg_advisory_xact_lock(234,2)")
            setting = c.execute(
                """INSERT INTO synergia.nfp_sync_settings
                (organization_id,enabled,timezone,daily_time,configured_by,session_id,next_run_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(organization_id) DO UPDATE SET enabled=EXCLUDED.enabled,
                timezone=EXCLUDED.timezone,daily_time=EXCLUDED.daily_time,
                configured_by=EXCLUDED.configured_by,session_id=EXCLUDED.session_id,
                revision=nfp_sync_settings.revision+1,next_run_at=EXCLUDED.next_run_at,
                error_code=NULL,updated_at=clock_timestamp() RETURNING *""",
                (
                    organization_id,
                    payload.enabled,
                    payload.timezone,
                    payload.daily_time,
                    actor.user_id,
                    actor.session_id,
                    now if payload.enabled else None,
                ),
            ).fetchone()
            c.execute(
                "UPDATE synergia.nfp_sync_runs SET state='abandoned',finished_at=%s WHERE organization_id=%s AND state='running'",
                (now, organization_id),
            )
            self.audit_settings(
                c,
                actor,
                organization_id,
                "schedule_configured",
                {**payload.model_dump(), "revision": setting["revision"]},
            )
        return self.status(actor, organization_id, now)

    def request_now(self, actor, organization_id, now):
        if not all(
            actor.allows(p, organization_id)
            for p in ("nfp.manage", "import.create", "import.read")
        ):
            raise NfpError("nfp_access_denied")
        with self.connect() as c:
            c.execute("SELECT pg_advisory_xact_lock(234,2)")
            setting = c.execute(
                "SELECT * FROM synergia.nfp_sync_settings WHERE organization_id=%s AND enabled FOR UPDATE",
                (organization_id,),
            ).fetchone()
            if not setting:
                raise NfpError("nfp_schedule_disabled")
            # An immediate request joins existing work instead of opening a second run.
            c.execute(
                """UPDATE synergia.nfp_sync_settings SET next_run_at=%s
                WHERE organization_id=%s AND NOT EXISTS(
                    SELECT 1 FROM synergia.nfp_sync_runs WHERE organization_id=%s AND state='running')""",
                (now, organization_id, organization_id),
            )
            self.audit_settings(
                c,
                actor,
                organization_id,
                "schedule_requested",
                {"revision": setting["revision"]},
            )
        return self.status(actor, organization_id, now)

    def allowed(self, collection, now):
        if not collection.get("sync_run_id"):
            return True
        with self.connect() as c:
            settings = c.execute(
                """SELECT s.* FROM synergia.nfp_sync_settings s
                JOIN synergia.nfp_sync_runs r ON r.organization_id=s.organization_id AND r.revision=s.revision
                JOIN synergia.iam_organizations o ON o.id=s.organization_id AND o.is_active
                WHERE r.id=%s AND r.state='running' AND s.enabled""",
                (collection["sync_run_id"],),
            ).fetchone()
        return bool(settings and self.delegation(settings, now))

    def tick(self, now=None):
        now = now or datetime.now(UTC)
        with self.connect() as c:
            if not c.execute(
                "SELECT pg_try_advisory_xact_lock(234,2) AS acquired"
            ).fetchone()["acquired"]:
                return
            settings = c.execute("""SELECT s.* FROM synergia.nfp_sync_settings s
                JOIN synergia.iam_organizations o ON o.id=s.organization_id AND o.is_active
                WHERE s.enabled ORDER BY s.next_run_at,s.organization_id FOR UPDATE OF s SKIP LOCKED""").fetchall()
            for setting in settings:
                self._advance(c, setting, now)

    def _advance(self, c, setting, now):
        org = setting["organization_id"]
        actor = self.delegation(setting, now)
        if actor is None:
            c.execute(
                "UPDATE synergia.nfp_sync_settings SET error_code='nfp_delegation_revoked' WHERE organization_id=%s",
                (org,),
            )
            return
        c.execute(
            "UPDATE synergia.nfp_sync_settings SET error_code=NULL WHERE organization_id=%s",
            (org,),
        )
        run = c.execute(
            "SELECT * FROM synergia.nfp_sync_runs WHERE organization_id=%s AND state='running'",
            (org,),
        ).fetchone()
        today = now.astimezone(ZoneInfo(setting["timezone"])).date()
        due = setting["next_run_at"] is not None and setting["next_run_at"] <= now
        if run is not None:
            collections = c.execute(
                "SELECT * FROM synergia.nfp_collections WHERE sync_run_id=%s ORDER BY from_date DESC",
                (run["id"],),
            ).fetchall()
            if any(
                x["state"] in ("queued", "collecting", "processing")
                for x in collections
            ):
                return
            if due and today > run["to_date"]:
                # Cycle rolled over to a new day: close the previous run preserving
                # history and immediately open the new rolling window with no overlap.
                previous_days = set(window_days(run["to_date"]))
                completed_days = {
                    x["from_date"] for x in collections if x["state"] == "completed"
                }
                final_state = (
                    "completed" if previous_days <= completed_days else "partial"
                )
                c.execute(
                    "UPDATE synergia.nfp_sync_runs SET state=%s,finished_at=%s WHERE id=%s",
                    (final_state, now, run["id"]),
                )
                run = None
        if run is None:
            if not due:
                return
            days = window_days(today)
            run = c.execute(
                """INSERT INTO synergia.nfp_sync_runs(id,organization_id,revision,from_date,to_date,created_at)
                VALUES (%s,%s,%s,%s,%s,%s) RETURNING *""",
                (uuid4(), org, setting["revision"], days[-1], days[0], now),
            ).fetchone()
            c.execute(
                "UPDATE synergia.nfp_sync_settings SET next_run_at=%s WHERE organization_id=%s",
                (next_daily(now, setting["timezone"], setting["daily_time"]), org),
            )
            collections = []
        queue = QueueInTransaction(self.database_url, c)
        waiting = False
        for item in collections:
            if item["state"] != "incomplete" or item["sync_round"] >= 3:
                continue
            if item["retry_at"] is None:
                c.execute(
                    "UPDATE synergia.nfp_collections SET retry_at=%s WHERE id=%s",
                    (now + timedelta(minutes=15), item["id"]),
                )
                waiting = True
            elif item["retry_at"] <= now:
                # Preserve finished units and total attempts; only grant a bounded new round.
                c.execute(
                    "UPDATE synergia.nfp_collection_units SET state='pending',budget_used=0,error_code=NULL WHERE collection_id=%s AND state<>'done'",
                    (item["id"],),
                )
                c.execute(
                    "UPDATE synergia.nfp_collections SET state='queued',sync_round=sync_round+1,retry_at=NULL,discovery_budget_used=0,error_code=NULL WHERE id=%s",
                    (item["id"],),
                )
                queue.event(c, item, "schedule_retry")
                return
            else:
                waiting = True
        seen = {x["from_date"] for x in collections}
        days = window_days(run["to_date"])
        missing = [day for day in days if day not in seen]
        if missing:
            # Days without published coverage first; refresh the rest afterwards.
            covered = {
                x["from_date"]
                for x in c.execute(
                    "SELECT DISTINCT from_date FROM synergia.nfp_collections WHERE organization_id=%s AND state='completed' AND sync_run_id IS NOT NULL AND from_date BETWEEN %s AND %s",
                    (org, run["from_date"], run["to_date"]),
                ).fetchall()
            }
            day = next((d for d in missing if d not in covered), missing[0])
            item = queue.create(
                actor=actor,
                organization_id=org,
                from_date=day,
                to_date=day,
                idempotency_key=uuid4(),
            )
            c.execute(
                "UPDATE synergia.nfp_collections SET sync_run_id=%s,sync_round=1 WHERE id=%s",
                (run["id"], item["id"]),
            )
            return
        if waiting:
            return
        complete = all(x["state"] == "completed" for x in collections)
        c.execute(
            "UPDATE synergia.nfp_sync_runs SET state=%s,finished_at=%s WHERE id=%s",
            ("completed" if complete else "partial", now, run["id"]),
        )

    def status(self, actor, organization_id, now=None):
        if not actor.allows("import.read", organization_id):
            raise NfpError("nfp_access_denied")
        now = now or datetime.now(UTC)
        with self.connect() as c:
            setting = c.execute(
                "SELECT * FROM synergia.nfp_sync_settings WHERE organization_id=%s",
                (organization_id,),
            ).fetchone()
            zone = setting["timezone"] if setting else "America/Manaus"
            days = window_days(now.astimezone(ZoneInfo(zone)).date())
            local = now.astimezone(ZoneInfo(zone))
            previous_due = datetime.combine(
                local.date(),
                time.fromisoformat(setting["daily_time"] if setting else "02:00"),
                local.tzinfo,
            )
            if previous_due.astimezone(UTC) > now:
                previous_due -= timedelta(days=1)
            fresh_after = previous_due.astimezone(UTC)
            # A valid empty response is coverage too. Old source organization sets
            # cannot hide a newly discovered organization absent from older days.
            latest = c.execute(
                "SELECT organizations FROM synergia.nfp_collections WHERE organization_id=%s AND sync_run_id IS NOT NULL AND organizations IS NOT NULL ORDER BY created_at DESC,id DESC LIMIT 1",
                (organization_id,),
            ).fetchone()
            coverage = c.execute(
                """SELECT from_date,max(finished_at) AS finished_at FROM synergia.nfp_collections
                WHERE organization_id=%s AND sync_run_id IS NOT NULL AND state='completed'
                AND from_date=to_date AND from_date BETWEEN %s AND %s AND organizations=%s
                GROUP BY from_date""",
                (
                    organization_id,
                    days[-1],
                    days[0],
                    Jsonb(latest["organizations"] if latest else []),
                ),
            ).fetchall()
            covered_by_day = {x["from_date"]: x["finished_at"] for x in coverage}
            details = c.execute(
                """SELECT DISTINCT ON (from_date) id,from_date,state
                FROM synergia.nfp_collections WHERE organization_id=%s AND sync_run_id IS NOT NULL
                AND from_date BETWEEN %s AND %s ORDER BY from_date,created_at DESC,id DESC""",
                (organization_id, days[-1], days[0]),
            ).fetchall()
            latest_by_day = {x["from_date"]: x for x in details}
            day_status = [
                dict(
                    day=day,
                    refreshed_at=covered_by_day.get(day),
                    state="complete"
                    if day in covered_by_day
                    and covered_by_day[day] >= fresh_after
                    and latest_by_day.get(day, {}).get("state") == "completed"
                    else "stale"
                    if day in covered_by_day
                    else "missing",
                    collection_id=latest_by_day.get(day, {}).get("id"),
                )
                for day in days
            ]
            fresh = sum(day["state"] == "complete" for day in day_status)
            run = c.execute(
                "SELECT * FROM synergia.nfp_sync_runs WHERE organization_id=%s ORDER BY created_at DESC LIMIT 1",
                (organization_id,),
            ).fetchone()
            if run:
                progress = c.execute(
                    """SELECT count(*) FILTER(WHERE state='completed') AS completed_days,
                    count(*) FILTER(WHERE state IN ('incomplete','validation_failed','completed_with_errors')) AS failed_days,
                    count(*) FILTER(WHERE state IN ('queued','collecting','processing')) AS pending_days
                    FROM synergia.nfp_collections WHERE sync_run_id=%s""",
                    (run["id"],),
                ).fetchone()
                run.update(progress)
            return dict(
                organization_id=organization_id,
                enabled=bool(setting and setting["enabled"]),
                timezone=zone,
                daily_time=setting["daily_time"] if setting else "02:00",
                next_run_at=setting["next_run_at"] if setting else None,
                error_code=setting["error_code"] if setting else None,
                can_manage=all(
                    actor.allows(p, organization_id)
                    for p in ("nfp.manage", "import.create", "import.read")
                ),
                from_date=days[-1],
                to_date=days[0],
                expected_days=len(days),
                covered_days=len(coverage),
                fresh_days=fresh,
                coverage="complete"
                if fresh == len(days)
                else "stale"
                if len(coverage) == len(days)
                else "partial",
                last_success_at=max((x["finished_at"] for x in coverage), default=None),
                current_run=run,
                days=day_status,
            )
