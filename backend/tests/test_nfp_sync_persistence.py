# SQL fixture statements retain alignment.
# ruff: noqa: E501
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from tests.test_nfp_persistence import handler, run

pytest_plugins = ("tests.test_nfp_persistence",)
pytestmark = [pytest.mark.integration, pytest.mark.security]
NOW = datetime(2026, 6, 15, 12, tzinfo=UTC)


@pytest.fixture
def sync(nfp_dataset):
    from app.nfp_sync import SyncRepository

    repo, actor, org, _, root = nfp_dataset
    with repo.connect() as c:
        for permission in ("nfp.manage", "import.create", "import.read"):
            c.execute(
                """INSERT INTO synergia.user_permission_assignments
                (user_id,permission_id,organization_id) SELECT %s,id,%s
                FROM synergia.permissions WHERE normalized_key=%s""",
                (actor.user_id, org, permission),
            )
    actor = replace(
        actor, permissions={**actor.permissions, "nfp.manage": frozenset({org})}
    )
    return SyncRepository(repo.database_url), actor, org, root, nfp_dataset


def test_full_month_publishes_all_days_and_next_run_refreshes_without_stacking(sync):
    configure(sync)
    for _ in range(32):
        sync[0].tick(NOW)
        run(sync[4], handler)
    sync[0].tick(NOW)
    status = sync[0].status(sync[1], sync[2], NOW)
    assert status["covered_days"] == status["fresh_days"] == 32
    assert status["coverage"] == "complete"
    assert status["current_run"]["state"] == "completed"
    sync[0].tick(NOW)
    with sync[0].connect() as c:
        assert (
            c.execute("SELECT count(*) AS n FROM synergia.nfp_collections").fetchone()[
                "n"
            ]
            == 32
        )
    sync[0].tick(NOW + timedelta(days=1))
    sync[0].tick(NOW + timedelta(days=1))
    with sync[0].connect() as c:
        assert (
            c.execute("SELECT count(*) AS n FROM synergia.nfp_collections").fetchone()[
                "n"
            ]
            == 33
        )
    status = sync[0].status(sync[1], sync[2], NOW + timedelta(days=1))
    assert str(status["from_date"]) == "2026-05-16"
    assert str(status["to_date"]) == "2026-06-16"
    assert status["covered_days"] == 31
    assert status["coverage"] == "partial"


def test_immediate_request_joins_active_run_without_scheduling_a_duplicate(sync):
    configure(sync)
    sync[0].tick(NOW)
    original_next = sync[0].status(sync[1], sync[2], NOW)["next_run_at"]
    sync[0].request_now(sync[1], sync[2], NOW + timedelta(minutes=1))
    assert sync[0].status(sync[1], sync[2], NOW)["next_run_at"] == original_next
    with sync[0].connect() as c:
        assert (
            c.execute("SELECT count(*) AS n FROM synergia.nfp_sync_runs").fetchone()[
                "n"
            ]
            == 1
        )


def test_exhausted_day_does_not_receive_a_fourth_automatic_round(sync):
    configure(sync)
    sync[0].tick(NOW)
    with sync[0].connect() as c:
        item = c.execute("SELECT id FROM synergia.nfp_collections").fetchone()
        c.execute(
            "UPDATE synergia.nfp_collections SET state='incomplete',sync_round=3,retry_at=%s WHERE id=%s",
            (NOW, item["id"]),
        )
    sync[0].tick(NOW + timedelta(hours=1))
    with sync[0].connect() as c:
        row = c.execute(
            "SELECT state,sync_round FROM synergia.nfp_collections WHERE id=%s",
            (item["id"],),
        ).fetchone()
    assert row == {"state": "incomplete", "sync_round": 3}


def test_disabling_before_worker_starts_does_not_publish_queued_day(sync):
    from app.nfp_sync import ScheduleInput

    configure(sync)
    sync[0].tick(NOW)
    sync[0].configure(sync[1], sync[2], ScheduleInput(enabled=False), NOW)
    run(sync[4], handler)
    with sync[0].connect() as c:
        assert (
            c.execute("SELECT count(*) AS n FROM synergia.executions").fetchone()["n"]
            == 0
        )


def test_failed_day_retry_is_delayed_and_resumes_same_collection(sync):
    import httpx

    configure(sync)
    sync[0].tick(NOW)

    def unavailable(request):
        return handler(request) if request.method == "GET" else httpx.Response(403)

    run(sync[4], unavailable)
    sync[0].tick(NOW)
    with sync[0].connect() as c:
        first = c.execute(
            "SELECT * FROM synergia.nfp_collections WHERE from_date='2026-06-15'"
        ).fetchone()
    assert first["state"] == "incomplete"
    assert first["sync_round"] == 1
    assert first["retry_at"] == NOW + timedelta(minutes=15)
    run(sync[4], handler)  # one other day can progress during the backoff
    sync[0].tick(NOW + timedelta(minutes=16))
    with sync[0].connect() as c:
        resumed = c.execute(
            "SELECT * FROM synergia.nfp_collections WHERE id=%s", (first["id"],)
        ).fetchone()
    assert resumed["state"] == "queued"
    assert resumed["sync_round"] == 2
    run(sync[4], handler)
    with sync[0].connect() as c:
        assert (
            c.execute(
                "SELECT state FROM synergia.nfp_collections WHERE id=%s", (first["id"],)
            ).fetchone()["state"]
            == "completed"
        )


def configure(ds):
    from app.nfp_sync import ScheduleInput

    repo, actor, org, _, _ = ds
    return repo.configure(
        actor,
        org,
        ScheduleInput(enabled=True, daily_time="02:00", timezone="America/Manaus"),
        NOW,
    )


def test_configuration_audit_records_safe_settings_and_actor(sync):
    configure(sync)
    with sync[0].connect() as c:
        event = c.execute(
            "SELECT payload,actor_user_id,entity_type FROM synergia.identity_access_events WHERE event_key='nfp.schedule_configured'"
        ).fetchone()
    assert event["actor_user_id"] == sync[1].user_id
    assert event["entity_type"] == "nfp_sync_settings"
    assert event["payload"]["enabled"] is True
    assert event["payload"]["timezone"] == "America/Manaus"
    assert "token" not in event["payload"]


def test_scheduler_restart_and_concurrent_ticks_reserve_only_one_day(sync):
    configure(sync)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: sync[0].tick(NOW), range(2)))
    with sync[0].connect() as c:
        rows = c.execute(
            "SELECT from_date,to_date,sync_run_id FROM synergia.nfp_collections"
        ).fetchall()
    assert len(rows) == 1
    assert str(rows[0]["from_date"]) == "2026-06-15"
    assert rows[0]["to_date"] == rows[0]["from_date"]
    sync[0].tick(NOW)
    with sync[0].connect() as c:
        assert (
            c.execute("SELECT count(*) AS n FROM synergia.nfp_collections").fetchone()[
                "n"
            ]
            == 1
        )


def test_completed_day_advances_but_coverage_remains_partial(sync):
    configure(sync)
    sync[0].tick(NOW)
    run(sync[4], handler)
    sync[0].tick(NOW + timedelta(minutes=1))
    status = sync[0].status(sync[1], sync[2], NOW)
    assert status["covered_days"] == 1
    assert status["expected_days"] == 32
    assert status["coverage"] == "partial"
    assert status["current_run"]["completed_days"] == 1
    with sync[0].connect() as c:
        assert (
            c.execute("SELECT count(*) AS n FROM synergia.nfp_collections").fetchone()[
                "n"
            ]
            == 2
        )


def test_logout_does_not_cancel_explicit_schedule_but_revoked_permission_blocks_it(
    sync,
):
    configure(sync)
    with sync[0].connect() as c:
        c.execute(
            "UPDATE synergia.identity_sessions SET status='revoked',revoked_at=now(),revocation_reason='synthetic logout' WHERE id=%s",
            (sync[1].session_id,),
        )
    sync[0].tick(NOW)
    run(sync[4], handler)
    with sync[0].connect() as c:
        c.execute(
            "UPDATE synergia.user_permission_assignments SET revoked_at=now() WHERE user_id=%s",
            (sync[1].user_id,),
        )
    sync[0].tick(NOW + timedelta(minutes=1))
    status = sync[0].status(sync[1], sync[2], NOW)
    assert status["error_code"] == "nfp_delegation_revoked"
    with sync[0].connect() as c:
        assert (
            c.execute("SELECT count(*) AS n FROM synergia.nfp_collections").fetchone()[
                "n"
            ]
            == 1
        )


def test_disable_stops_future_days_and_preserves_history(sync):
    from app.nfp_sync import ScheduleInput

    configure(sync)
    sync[0].tick(NOW)
    sync[0].configure(
        sync[1],
        sync[2],
        ScheduleInput(enabled=False, timezone="America/Manaus", daily_time="02:00"),
        NOW,
    )
    sync[0].tick(NOW + timedelta(days=1))
    assert sync[0].status(sync[1], sync[2], NOW)["enabled"] is False
    with sync[0].connect() as c:
        assert (
            c.execute("SELECT count(*) AS n FROM synergia.nfp_collections").fetchone()[
                "n"
            ]
            == 1
        )


def test_pending_run_rolls_over_to_new_daily_cycle_without_concurrent_runs(sync):
    configure(sync)
    # Day 1 (2026-06-15): starts run and completes only 1 of 32 days.
    sync[0].tick(NOW)
    run(sync[4], handler)
    # Next daily cycle (2026-06-16 after 02:00 America/Manaus -> 06:00 UTC).
    next_cycle = datetime(2026, 6, 16, 6, 5, tzinfo=UTC)
    sync[0].tick(next_cycle)

    with sync[0].connect() as c:
        runs = c.execute(
            "SELECT to_date,state,finished_at FROM synergia.nfp_sync_runs ORDER BY created_at"
        ).fetchall()
        collections = c.execute(
            "SELECT from_date,state,sync_run_id FROM synergia.nfp_collections ORDER BY created_at"
        ).fetchall()

    assert len(runs) == 2
    assert str(runs[0]["to_date"]) == "2026-06-15"
    assert runs[0]["state"] == "partial"
    assert runs[0]["finished_at"] is not None
    assert str(runs[1]["to_date"]) == "2026-06-16"
    assert runs[1]["state"] == "running"
    assert runs[1]["finished_at"] is None
    assert len(collections) == 2
    assert str(collections[0]["from_date"]) == "2026-06-15"
    assert str(collections[1]["from_date"]) == "2026-06-16"
    assert collections[1]["state"] == "queued"
