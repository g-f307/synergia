"""PostgreSQL persistence and synthetic com_holds E2E tests for GERP RPA."""

from __future__ import annotations

import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest

from app import gerp_worker
from app.authorization import ActorContext
from app.errors import ApiError
from app.gerp_rpa_contract import ProgressUpdate, validate
from app.gerp_rpa_repository import GerpRpaRepository

ROOT = Path(__file__).resolve().parents[2]
DB_URL = os.getenv("TEST_DATABASE_URL") or os.getenv("GERP_RPA_TEST_DATABASE_URL")


def _seed_org_and_manager(db_url: str):
    org_id, other_org_id, user_id = uuid4(), uuid4(), uuid4()
    with psycopg.connect(db_url) as conn:
        for organization in (org_id, other_org_id):
            conn.execute(
                """
                INSERT INTO synergia.iam_organizations
                    (id, organization_code, display_name)
                VALUES (%s, %s, 'Synthetic GERP Org')
                """,
                (organization, organization.hex[:12]),
            )
        conn.execute(
            """
            INSERT INTO synergia.identity_users (id, status, display_name)
            VALUES (%s, 'active', 'Synthetic GERP Manager')
            """,
            (user_id,),
        )
        conn.execute(
            """
            INSERT INTO synergia.user_role_assignments
                (user_id, role_id, organization_id)
            SELECT %s, id, %s FROM synergia.roles WHERE normalized_key = 'gestor'
            """,
            (user_id, org_id),
        )
    return org_id, other_org_id, user_id


@pytest.mark.integration
@pytest.mark.skipif(not DB_URL, reason="requires PostgreSQL test database")
def test_synthetic_com_holds_end_to_end_consolidation_progress_and_publication(
    tmp_path,
):
    """Validates synthetic TSVs -> consolidate -> progress -> DB -> paginated query."""
    sys.path.insert(0, str(ROOT / "integrations/gerp-rpa/src"))
    from wip_tsv import consolidate  # noqa: PLC0415

    org_id, _other_org, user_id = _seed_org_and_manager(DB_URL)
    actor = ActorContext(
        user_id,
        uuid4(),
        uuid4(),
        {
            "import.read": frozenset({org_id}),
            "import.create": frozenset({org_id}),
            "business.read": frozenset({org_id}),
        },
        uuid4(),
    )
    repo = GerpRpaRepository(DB_URL)
    day = date(2026, 12, 1)
    orgs = ["NW1", "NW4"]

    # 1. Build synthetic TSV files (NW1 empty, NW4 with 2 real-shaped Hold rows).
    header = "Hold Group Code\tStatus\tModel\tSerial Number\tReceipt Date\n"
    nw1_tsv = tmp_path / "nw1.tsv"
    nw1_tsv.write_text(header, encoding="utf-8")
    nw4_tsv = tmp_path / "nw4.tsv"
    nw4_tsv.write_text(
        header
        + "NW4H20261201\tHold\tOLED55C4\tSN0001\t01-DEC-2026\n"
        + "NW4H20261202\tHold\tOLED65C4\tSN0002\t01-DEC-2026\n",
        encoding="utf-8",
    )
    consolidated = consolidate(
        orgs,
        {"NW1": (nw1_tsv, None), "NW4": (nw4_tsv, "NW4H20261201")},
        day,
        day,
    )

    # 2. Configure schedule and trigger manual run.
    repo.upsert_schedule(
        org_id,
        actor,
        enabled=True,
        timezone="America/Manaus",
        daily_time="08:00",
        lookback_days=1,
        responsibilities=orgs,
    )
    status = repo.enqueue_manual_run(org_id, actor, from_date=day, to_date=day)
    assert status["active_run"]["state"] == "queued"

    # Concurrent manual run must be rejected with 409.
    with pytest.raises(ApiError) as exc_info:
        repo.enqueue_manual_run(org_id, actor, from_date=day, to_date=day)
    assert exc_info.value.status_code == 409

    # 3. Worker processes the queued run emitting real progress events.
    observed_percents = []

    def synthetic_collector(start, end, expected, _timeout, on_progress=None):
        for step in (
            ProgressUpdate("sso", 10),
            ProgressUpdate("collecting_org", 40, "NW1", 0, 2),
            ProgressUpdate("org_exported", 65, "NW1", 1, 2),
            ProgressUpdate("collecting_org", 65, "NW4", 1, 2),
            ProgressUpdate("org_exported", 90, "NW4", 2, 2),
            ProgressUpdate("validating", 92, None, 2, 2),
        ):
            if on_progress:
                on_progress(step)
            observed_percents.append(step.percent)
        return validate(consolidated, start, end, expected)

    assert (
        gerp_worker.process_one(repo, DB_URL, collector=synthetic_collector)
        == "completed"
    )
    assert observed_percents == [10, 40, 65, 65, 90, 92]

    # 4. Verify published status and paginated holds.
    after = repo.get_sync_status(org_id, actor)
    assert after["active_run"] is None
    assert after["latest_run"]["state"] == "completed"
    assert after["latest_run"]["progress_percent"] == 100
    assert after["latest_run"]["result_status"] == "com_holds"
    assert after["latest_run"]["total_records"] == 2

    page_1 = repo.get_wip_check(org_id, page=1, page_size=1, include_holds=True)
    assert page_1["result"]["total_registros"] == 2
    assert len(page_1["result"]["holds"]) == 1
    assert page_1["result"]["holds"][0]["organizacao"] == "NW4"

    page_2 = repo.get_wip_check(org_id, page=2, page_size=1, include_holds=True)
    assert len(page_2["result"]["holds"]) == 1

    # 5. Scheduled enqueue respects due timestamp.
    with psycopg.connect(DB_URL) as conn:
        conn.execute(
            """
            UPDATE synergia.gerp_rpa_schedules
            SET next_run_at = %s
            WHERE organization_id = %s
            """,
            (datetime.now(UTC) - timedelta(minutes=1), org_id),
        )
    assert repo.enqueue_due_scheduled_runs() == 1
    scheduled = repo.claim_next_queued_run()
    assert scheduled and scheduled["trigger_type"] == "scheduled"
    repo.update_progress(scheduled["id"], ProgressUpdate("publishing", 96))
    paused = repo.upsert_schedule(
        org_id, actor, enabled=False, timezone="America/Manaus", daily_time="08:00",
        lookback_days=1, responsibilities=orgs,
    )
    assert paused["latest_run"]["state"] == "cancelled"
    assert not repo.complete_run(
        scheduled["id"], org_id, user_id, consolidated, "0" * 64
    )
    repo.fail_run(scheduled["id"], org_id, user_id, "gerp_runtime_failed")
    assert repo.get_sync_status(org_id, actor)["latest_run"]["state"] == "cancelled"

    repo.enqueue_manual_run(org_id, actor, from_date=day, to_date=day)
    assert repo.claim_next_queued_run() is not None
    assert (
        gerp_worker.process_one(repo, DB_URL, collector=synthetic_collector) == "idle"
    )
    interrupted = repo.get_sync_status(org_id, actor)["latest_run"]
    assert interrupted["state"] == "failed"
    assert interrupted["error_code"] == "gerp_worker_interrupted"

    def trigger():
        try:
            repo.enqueue_manual_run(org_id, actor, from_date=day, to_date=day)
        except ApiError as exc:
            return exc.status_code
        return 202

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sorted(executor.map(lambda _: trigger(), range(2))) == [202, 409]

    def revoke_while_collecting(start, end, expected, timeout, on_progress=None):
        with psycopg.connect(DB_URL) as conn:
            conn.execute(
                "DELETE FROM synergia.user_role_assignments WHERE user_id = %s",
                (user_id,),
            )
        return synthetic_collector(start, end, expected, timeout, on_progress)

    with pytest.raises(gerp_worker.CollectionError, match="gerp_delegation_revoked"):
        gerp_worker.process_one(repo, DB_URL, collector=revoke_while_collecting)
    assert repo.get_sync_status(org_id, actor)["latest_run"]["state"] == "failed"
