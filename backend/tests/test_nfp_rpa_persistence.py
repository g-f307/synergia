"""PostgreSQL 16 integration tests for N-FP RPA fallback ingestion."""

from __future__ import annotations

from datetime import date
from uuid import uuid4

import psycopg
import pytest

from app.nfp_contract import NfpError
from app.nfp_rpa_contract import RPA_ADAPTER
from app.nfp_rpa_repository import NfpRpaRepository
from tests.test_nfp_persistence import nfp_dataset  # noqa: F401

pytest_plugins = ("tests.test_workorder_snapshots_persistence",)
pytestmark = pytest.mark.integration


def _rpa_batch(qty: int = 7) -> dict:
    return {
        "schema_version": RPA_ADAPTER,
        "report": "Production Plan [R+F]",
        "day_format": "MM/DD",
        "date_columns": ["11/30", "12/01"],
        "validation": {"status": "structural_checks_passed", "warnings": []},
        "sources": [
            {
                "id": 1,
                "file": "Production_Plan_NW1.xlsx",
                "sha256": "c" * 64,
                "requested_plant": "NW1",
            },
            {
                "id": 2,
                "file": "Production_Plan_NW4.xlsx",
                "sha256": "d" * 64,
                "requested_plant": "NW4",
            },
        ],
        "record_count": 2,
        "records": [
            {
                "source_id": 1,
                "source_row": 2,
                "plant": "NW1",
                "target_id": "000101",
                "quantities_by_day": {"11/30": qty, "12/01": 0},
                "additional_sources": [{"source_id": 2, "source_row": 3}],
            },
            {
                "source_id": 2,
                "source_row": 2,
                "plant": "NW4",
                "target_id": "000202",
                "quantities_by_day": {"11/30": 3},
            },
        ],
    }


def test_rpa_ingest_publishes_buckets_enforces_idempotency_and_iam(
    nfp_dataset,  # noqa: F811
) -> None:
    nfp_repo, actor, org_a, org_b, storage = nfp_dataset
    rpa_repo = NfpRpaRepository(nfp_repo.database_url)
    key1 = uuid4()

    first = rpa_repo.ingest(
        actor=actor,
        organization_id=org_a,
        idempotency_key=key1,
        reference_date=date(2026, 11, 30),
        batch=_rpa_batch(7),
        storage_root=storage,
    )
    assert first["state"] == "completed"
    assert first["reused_execution"] is False
    assert first["accepted"] == 3
    assert first["duplicates"] == 2
    assert first["execution_id"] is not None

    # Same idempotency key + same batch returns existing collection without duplicating.
    repeated = rpa_repo.ingest(
        actor=actor,
        organization_id=org_a,
        idempotency_key=key1,
        reference_date=date(2026, 11, 30),
        batch=_rpa_batch(7),
        storage_root=storage,
    )
    assert repeated["collection_id"] == first["collection_id"]
    assert repeated["execution_id"] == first["execution_id"]
    assert repeated["reused_execution"] is True

    # Same idempotency key + different batch raises conflict.
    with pytest.raises(NfpError) as conflict:
        rpa_repo.ingest(
            actor=actor,
            organization_id=org_a,
            idempotency_key=key1,
            reference_date=date(2026, 11, 30),
            batch=_rpa_batch(9),
            storage_root=storage,
        )
    assert conflict.value.code == "nfp_idempotency_conflict"

    # New idempotency key with identical content reuses execution via nfp_publications.
    reused = rpa_repo.ingest(
        actor=actor,
        organization_id=org_a,
        idempotency_key=uuid4(),
        reference_date=date(2026, 11, 30),
        batch=_rpa_batch(7),
        storage_root=storage,
    )
    assert reused["collection_id"] != first["collection_id"]
    assert reused["execution_id"] == first["execution_id"]
    assert reused["reused_execution"] is True

    # Unauthorized organization is rejected without creating records.
    with pytest.raises(NfpError) as denied:
        rpa_repo.ingest(
            actor=actor,
            organization_id=org_b,
            idempotency_key=uuid4(),
            reference_date=date(2026, 11, 30),
            batch=_rpa_batch(7),
            storage_root=storage,
        )
    assert denied.value.code == "nfp_access_denied"

    with psycopg.connect(nfp_repo.database_url, row_factory=psycopg.rows.dict_row) as c:
        buckets = c.execute(
            "SELECT plant, target_id, day, quantity, origins "
            "FROM synergia.nfp_plan_buckets ORDER BY day, plant, target_id"
        ).fetchall()
        assert len(buckets) == 3
        assert buckets[0]["origins"][0]["version"] == RPA_ADAPTER
        assert format(buckets[2]["quantity"], "f") == "0.000000000000"
        audit_events = c.execute(
            "SELECT event_key, payload FROM synergia.identity_access_events "
            "WHERE event_key='nfp.rpa_ingested'"
        ).fetchall()
        assert len(audit_events) == 2
        assert audit_events[0]["payload"]["transport"] == "rpa"
        assert "000101" not in str(audit_events)


def _grant_gestor_role(database_url: str, user_id, org_id) -> None:
    with psycopg.connect(database_url) as c:
        role_id = c.execute(
            "SELECT id FROM synergia.roles WHERE normalized_key = 'gestor'"
        ).fetchone()[0]
        c.execute(
            """INSERT INTO synergia.user_role_assignments
            (user_id, role_id, organization_id)
            VALUES (%s, %s, %s)""",
            (user_id, role_id, org_id),
        )


def test_manual_trigger_and_automatic_fallback_after_api_attempts(
    nfp_dataset,  # noqa: F811
) -> None:
    from app.nfp_rpa_fallback import maybe_run_automatic_fallback

    nfp_repo, actor, org_a, _, storage = nfp_dataset
    _grant_gestor_role(nfp_repo.database_url, actor.user_id, org_a)
    rpa_repo = NfpRpaRepository(nfp_repo.database_url)

    # 1. Manual trigger enqueues durable RPA collection and completes it.
    queued = rpa_repo.enqueue_manual(
        actor=actor,
        organization_id=org_a,
        idempotency_key=uuid4(),
        reference_date=date(2026, 11, 30),
    )
    assert queued["state"] == "queued"
    with psycopg.connect(
        nfp_repo.database_url, row_factory=psycopg.rows.dict_row
    ) as c:
        row = c.execute(
            "SELECT * FROM synergia.nfp_collections WHERE id=%s",
            (queued["collection_id"],),
        ).fetchone()
    exec_id = rpa_repo.complete_queued(
        collection=row, batch=_rpa_batch(7), storage_root=storage
    )
    assert exec_id

    # 2. Automatic fallback triggers only after API reaches attempt threshold.
    api_collection = nfp_repo.create(
        actor=actor,
        organization_id=org_a,
        from_date=date(2026, 11, 30),
        to_date=date(2026, 11, 30),
        idempotency_key=uuid4(),
    )
    env = {
        "NFP_RPA_FALLBACK_ENABLED": "true",
        "NFP_RPA_FALLBACK_AFTER_ATTEMPTS": "3",
        "NFP_RPA_COMMAND": "node integrations/nfp-rpa/src/export.cjs --all",
    }
    # Below threshold (0 attempts): must not trigger.
    assert (
        maybe_run_automatic_fallback(
            nfp_repo,
            api_collection,
            "nfp_network",
            storage,
            env=env,
            runner=lambda cfg: _rpa_batch(11),
        )
        is None
    )
    # Reach 3 API attempts: triggers automatic RPA fallback.
    with psycopg.connect(nfp_repo.database_url) as c:
        c.execute(
            "UPDATE synergia.nfp_collections SET discovery_attempts=3 WHERE id=%s",
            (api_collection["id"],),
        )
    auto = maybe_run_automatic_fallback(
        nfp_repo,
        api_collection,
        "nfp_network",
        storage,
        env=env,
        runner=lambda cfg: _rpa_batch(11),
    )
    assert auto is not None
    assert auto["state"] == "completed"
    assert auto["accepted"] == 3


def test_rpa_replay_rejected_and_high_precision_quantity_persisted(
    nfp_dataset,  # noqa: F811
) -> None:
    nfp_repo, actor, org_a, _, storage = nfp_dataset
    rpa_repo = NfpRpaRepository(nfp_repo.database_url)
    exact_37 = "1234567890123456789012345.123456789012"
    batch = _rpa_batch(7)
    batch["records"][0]["quantities_by_day"]["11/30"] = exact_37

    res = rpa_repo.ingest(
        actor=actor,
        organization_id=org_a,
        idempotency_key=uuid4(),
        reference_date=date(2026, 11, 30),
        batch=batch,
        storage_root=storage,
    )
    with psycopg.connect(nfp_repo.database_url, row_factory=psycopg.rows.dict_row) as c:
        row = c.execute(
            "SELECT quantity FROM synergia.nfp_plan_buckets "
            "WHERE collection_id=%s AND target_id='000101' AND day='2026-11-30'",
            (res["collection_id"],),
        ).fetchone()
    assert format(row["quantity"], "f") == exact_37

    with pytest.raises(NfpError) as exc:
        nfp_repo.replay(res["collection_id"], actor, uuid4())
    assert exc.value.code == "nfp_replay_not_supported"


def test_rpa_worker_runs_with_api_disabled_and_enforces_live_delegation(
    nfp_dataset,  # noqa: F811
) -> None:
    import asyncio
    from datetime import UTC, datetime

    from app.nfp_client import NfpConfig
    from app.nfp_rpa_fallback import NfpRpaFallbackConfig, maybe_run_automatic_fallback
    from app.nfp_sync import ScheduleInput, SyncRepository
    from app.nfp_worker import run_once

    nfp_repo, actor, org_a, _, storage = nfp_dataset
    _grant_gestor_role(nfp_repo.database_url, actor.user_id, org_a)
    from app.authorization import ActorContext

    manager_actor = ActorContext(
        actor.user_id,
        actor.session_id,
        actor.token_id,
        {
            **actor.permissions,
            "nfp.manage": frozenset({org_a}),
        },
        actor.correlation_id,
    )
    rpa_repo = NfpRpaRepository(nfp_repo.database_url)
    rpa_cfg = NfpRpaFallbackConfig(
        enabled=True, after_attempts=3, command=("node", "export.cjs")
    )

    # 1. Manual RPA job completes even when NFP API is disabled.
    queued = rpa_repo.enqueue_manual(
        actor=actor,
        organization_id=org_a,
        idempotency_key=uuid4(),
        reference_date=date(2026, 11, 30),
    )
    done_id = asyncio.run(
        run_once(
            nfp_repo,
            NfpConfig(enabled=False),
            storage,
            rpa_config=rpa_cfg,
            rpa_runner=lambda cfg: _rpa_batch(15),
        )
    )
    assert done_id == queued["collection_id"]
    with psycopg.connect(nfp_repo.database_url, row_factory=psycopg.rows.dict_row) as c:
        row = c.execute(
            "SELECT state, execution_id FROM synergia.nfp_collections WHERE id=%s",
            (queued["collection_id"],),
        ).fetchone()
    assert row["state"] == "completed"
    assert row["execution_id"] is not None

    # 2a. Active scheduler collection succeeds via automatic RPA fallback without
    # colliding with unique index nfp_sync_day(sync_run_id, from_date).
    sync_repo = SyncRepository(nfp_repo.database_url)
    now = datetime.now(UTC)
    sync_repo.configure(
        manager_actor,
        org_a,
        ScheduleInput(enabled=True, timezone="America/Manaus", daily_time="02:00"),
        now,
    )
    sync_repo.tick(now)
    with psycopg.connect(nfp_repo.database_url, row_factory=psycopg.rows.dict_row) as c:
        sync_col = c.execute(
            "SELECT * FROM synergia.nfp_collections WHERE sync_run_id IS NOT NULL "
            "ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        c.execute(
            "UPDATE synergia.nfp_collections SET discovery_attempts=3 WHERE id=%s",
            (sync_col["id"],),
        )

    active_sync_result = maybe_run_automatic_fallback(
        nfp_repo,
        sync_col,
        "nfp_timeout",
        storage,
        config=rpa_cfg,
        runner=lambda _cfg: _rpa_batch(19),
    )
    assert active_sync_result is not None
    assert active_sync_result["state"] == "completed"
    assert active_sync_result["collection_id"] != sync_col["id"]
    with psycopg.connect(nfp_repo.database_url, row_factory=psycopg.rows.dict_row) as c:
        orig_preserved = c.execute(
            "SELECT id, sync_run_id FROM synergia.nfp_collections WHERE id=%s",
            (sync_col["id"],),
        ).fetchone()
        fallback_row = c.execute(
            "SELECT id, sync_run_id, state FROM synergia.nfp_collections WHERE id=%s",
            (active_sync_result["collection_id"],),
        ).fetchone()
    assert orig_preserved["sync_run_id"] == sync_col["sync_run_id"]
    assert fallback_row["sync_run_id"] is None
    assert fallback_row["state"] == "completed"

    # 2b. Pausing sync while RPA executor is running blocks publication.
    def _pause_mid_flight(_cfg):
        sync_repo.configure(
            manager_actor,
            org_a,
            ScheduleInput(enabled=False, timezone="America/Manaus", daily_time="02:00"),
            datetime.now(UTC),
        )
        return _rpa_batch(21)

    paused_result = maybe_run_automatic_fallback(
        nfp_repo,
        sync_col,
        "nfp_timeout",
        storage,
        config=rpa_cfg,
        runner=_pause_mid_flight,
    )
    assert paused_result is None

    # 3. Deterministic contract failure in unit does NOT trigger RPA fallback.
    api_col = nfp_repo.create(
        actor=actor,
        organization_id=org_a,
        from_date=date(2026, 11, 30),
        to_date=date(2026, 11, 30),
        idempotency_key=uuid4(),
    )
    nfp_repo.discover(api_col, ["NW1"], "a" * 64)
    with psycopg.connect(nfp_repo.database_url) as c:
        c.execute(
            "UPDATE synergia.nfp_collection_units SET state='failed', attempts=3, "
            "error_code='nfp_response_contract' WHERE collection_id=%s",
            (api_col["id"],),
        )
    assert (
        maybe_run_automatic_fallback(
            nfp_repo,
            api_col,
            "nfp_units_incomplete",
            storage,
            config=rpa_cfg,
            runner=lambda cfg: _rpa_batch(22),
        )
        is None
    )

    # 4. Revoking user role before manual RPA execution marks it incomplete.
    queued2 = rpa_repo.enqueue_manual(
        actor=actor,
        organization_id=org_a,
        idempotency_key=uuid4(),
        reference_date=date(2026, 11, 30),
    )
    with psycopg.connect(nfp_repo.database_url) as c:
        c.execute(
            "UPDATE synergia.user_role_assignments SET revoked_at=clock_timestamp() "
            "WHERE user_id=%s",
            (actor.user_id,),
        )
    asyncio.run(
        run_once(
            nfp_repo,
            NfpConfig(enabled=False),
            storage,
            rpa_config=rpa_cfg,
            rpa_runner=lambda cfg: _rpa_batch(25),
        )
    )
    with psycopg.connect(nfp_repo.database_url, row_factory=psycopg.rows.dict_row) as c:
        row2 = c.execute(
            "SELECT state, error_code, execution_id "
            "FROM synergia.nfp_collections WHERE id=%s",
            (queued2["collection_id"],),
        ).fetchone()
    assert row2["state"] == "incomplete"
    assert row2["error_code"] == "nfp_delegation_revoked"
    assert row2["execution_id"] is None


def test_rpa_idempotency_and_publication_are_atomic_under_concurrency(
    nfp_dataset,  # noqa: F811
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    nfp_repo, actor, org_a, _, storage = nfp_dataset
    rpa_repo = NfpRpaRepository(nfp_repo.database_url)

    # 1. Concurrent ingest with SAME idempotency key & SAME payload.
    shared_key = uuid4()

    def _call_same():
        return rpa_repo.ingest(
            actor=actor,
            organization_id=org_a,
            idempotency_key=shared_key,
            reference_date=date(2026, 11, 30),
            batch=_rpa_batch(31),
            storage_root=storage,
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: _call_same(), range(4)))
    assert len({r["collection_id"] for r in results}) == 1
    assert len({r["execution_id"] for r in results}) == 1

    # 2. Concurrent ingest with DIFFERENT keys & IDENTICAL fingerprint (same batch).
    def _call_diff_key():
        return rpa_repo.ingest(
            actor=actor,
            organization_id=org_a,
            idempotency_key=uuid4(),
            reference_date=date(2026, 11, 30),
            batch=_rpa_batch(37),
            storage_root=storage,
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        pub_results = list(pool.map(lambda _: _call_diff_key(), range(4)))
    assert len({r["collection_id"] for r in pub_results}) == 4
    assert len({r["execution_id"] for r in pub_results}) == 1

    # 3. Concurrent enqueue_manual with SAME idempotency key.
    manual_key = uuid4()

    def _call_manual():
        return rpa_repo.enqueue_manual(
            actor=actor,
            organization_id=org_a,
            idempotency_key=manual_key,
            reference_date=date(2026, 11, 30),
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        manual_results = list(pool.map(lambda _: _call_manual(), range(4)))
    assert len({r["collection_id"] for r in manual_results}) == 1
