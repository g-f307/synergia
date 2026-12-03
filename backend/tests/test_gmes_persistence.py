"""PostgreSQL 16 integration tests for GMES/OQC (isolation, hybrid, resume, replay)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from scripts.generate_total_decision_fixture import build_workbook

from app.gmes_client import GmesApiConfig
from app.gmes_contract import GMES_RPA_SCHEMA_VERSION, GmesError, digest
from app.gmes_repository import GmesRepository
from app.gmes_rpa_runner import GmesRpaConfig, GmesRpaOutcome
from app.gmes_worker import process_gmes_collection
from tests.test_nfp_persistence import nfp_dataset  # noqa: F401

pytest_plugins = ("tests.test_workorder_snapshots_persistence",)
pytestmark = pytest.mark.integration


class _FakeGmesApiClient:
    def __init__(self, _cfg: GmesApiConfig) -> None:
        pass

    def discover_organizations(self) -> list[dict[str, str]]:
        return [{"organization_id": "220922", "organization_name": "[NW1] AZ_LTV"}]

    def discover_schedule_groups(self, org_id: str) -> list[dict[str, str]]:
        return [
            {
                "schedule_group_id": "176106",
                "schedule_group_name": "FA",
                "facility_code": "AZ_GLZGMZ_FA",
            }
        ]

    def discover_wip_lines(self, _gid: str) -> list[dict[str, str]]:
        return [{"wip_line_id": "1780055", "wip_line_name": "A01"}]

    def fetch_production_status(self, **_kwargs) -> list[dict]:
        return [
            {
                "FLAG": "3-RAW",
                "ORGANIZATION_CODE": "NW1",
                "WORK_ORDER_ID": "9001",
                "WORK_ORDER_NAME": "WO-SYN-0001",
                "OQC_RSLT": "OK",
                "FINISH_QTY": 499,
                "COMPLETE_QTY": 499,
                "WO_QTY": 500,
            }
        ]

    def fetch_pom_workorder_results(self, **_kwargs) -> list[dict]:
        return [
            {
                "ORGANIZATION_CODE": "NW1",
                "WORK_ORDER_NAME": "WO-SYN-0001",
                "PRODUCTION_PLAN_QTY": 500,
                "FINISH_QTY": 499,
                "OQC_OK_QTY": 28,
                "OQC_HOLD_QTY": 0,
                "OQC_NG_QTY": 0,
            }
        ]


def test_gmes_hybrid_publish_isolation_resume_and_offline_replay(
    nfp_dataset,  # noqa: F811
) -> None:
    nfp_repo, actor, org_a, org_b, storage = nfp_dataset
    repo = GmesRepository(nfp_repo.database_url)

    # Grant gestor role (includes gmes.manage from migration 0047) on org_a.
    with repo.connect() as c:
        c.execute(
            """INSERT INTO synergia.user_role_assignments (
                user_id, role_id, organization_id
            )
            SELECT %s, r.id, %s FROM synergia.roles r
            WHERE r.normalized_key = 'gestor'
            ON CONFLICT DO NOTHING""",
            (actor.user_id, org_a),
        )
        c.commit()

    # 1. Configure sync: activation immediately enqueues first round; after
    # cancelling it, due scheduler enqueues the next collection when due.
    repo.upsert_sync_settings(
        actor=actor,
        organization_id=org_a,
        enabled=True,
        timezone_name="America/Manaus",
        daily_time="06:00",
    )
    initial_cols = repo.list_collections(organization_ids=[org_a])
    assert len(initial_cols) == 1
    repo.cancel_collection(actor=actor, collection_id=initial_cols[0]["id"])
    past = datetime.now(UTC) - timedelta(minutes=5)
    with repo.connect() as c:
        c.execute(
            "UPDATE synergia.gmes_sync_settings SET next_run_at = %s "
            "WHERE organization_id = %s",
            (past, org_a),
        )
        c.commit()
    assert repo.enqueue_due_synchronizations() == 1
    claimed = repo.claim_next_queued()
    assert claimed is not None

    # 2. awaiting_authentication -> resume -> hybrid RPA + API publish
    def auth_challenge_runner(*_args, **_kwargs) -> GmesRpaOutcome:
        return GmesRpaOutcome(
            manifest={
                "schema_version": GMES_RPA_SCHEMA_VERSION,
                "status": "awaiting_authentication",
                "reason": "mfa_required",
            },
            xlsx_bytes=None,
            search_rows=[],
            awaiting_authentication=True,
        )

    paused = process_gmes_collection(
        repo,
        claimed,
        storage_root=storage,
        rpa_config=GmesRpaConfig(enabled=True, command=("true",)),
        api_config=GmesApiConfig(enabled=False),
        rpa_runner=auth_challenge_runner,
    )
    assert paused["state"] == "awaiting_authentication"
    assert paused["execution_id"] is None

    resumed = repo.resume_collection(actor=actor, collection_id=paused["id"])
    assert resumed["state"] == "queued"

    xlsx_bytes = build_workbook(rows=4)

    def ok_rpa_runner(
        _cfg, *, from_date: date, to_date: date, organization: str = "ALL"
    ) -> GmesRpaOutcome:
        return GmesRpaOutcome(
            manifest={
                "schema_version": GMES_RPA_SCHEMA_VERSION,
                "status": "ok",
                "collected_at": datetime.now(UTC).isoformat(),
                "organization": organization,
                "period_from": from_date.isoformat(),
                "period_to": to_date.isoformat(),
                "searched_rows": 4,
                "xlsx_filename": "total-decision.xlsx",
                "xlsx_sha256": digest(xlsx_bytes),
                "discovered_organizations": ["NW1"],
                "source_org_ids": ["220922"],
            },
            xlsx_bytes=xlsx_bytes,
            search_rows=[
                {
                    "ORG_CODE": "NW1",
                    "WO_NAME": "WO-SYN-0001",
                    "TOTAL_DECISION_RESULT": None,
                    "HOLD_QTY": "120",
                }
            ],
            awaiting_authentication=False,
        )

    claimed2 = repo.claim_next_queued()
    assert claimed2 is not None
    published = process_gmes_collection(
        repo,
        claimed2,
        storage_root=storage,
        rpa_config=GmesRpaConfig(enabled=True, command=("true",)),
        api_config=GmesApiConfig(
            enabled=True,
            base_url="https://gmes.example.invalid",
            token="synthetic-tok",
        ),
        rpa_runner=ok_rpa_runner,
        api_client_factory=_FakeGmesApiClient,
    )
    assert published["rpa_state"] == "done"
    assert published["api_state"] == "done"
    assert published["execution_id"] is not None
    assert published["accepted"] > 0
    assert (
        published["reconciliation_summary"]["technical_coverage"]["hybrid_complete"]
        is True
    )
    assert (
        published["reconciliation_summary"]["conflicts"]["oqc_rslt_masked_by_api"] == 1
    )

    # 3. Verify complementary production facts persisted & IAM isolation enforced
    facts_page = repo.list_production_facts(
        collection_id=published["id"], organization_ids=[org_a]
    )
    assert facts_page["total"] == 1
    assert facts_page["items"][0]["reconciliation_status"] == "oqc_rslt_masked_conflict"

    with pytest.raises(GmesError) as exc_iso:
        repo.get_collection(published["id"], organization_ids=[org_b])
    assert exc_iso.value.code == "gmes_not_found"

    # 4. Offline replay reuses published execution_id without network
    replayed = repo.replay_collection(
        actor=actor,
        source_collection_id=published["id"],
        idempotency_key=uuid4(),
        storage_root=storage,
    )
    assert replayed["execution_id"] == published["execution_id"]


def test_gmes_cancel_lease_recovery_schedule_edit_fingerprint_and_api_degradation(
    nfp_dataset,  # noqa: F811
) -> None:
    """Regression suite for PR #255 review items #1–#5 on real PostgreSQL 16."""
    nfp_repo, actor, org_a, _org_b, storage = nfp_dataset
    repo = GmesRepository(nfp_repo.database_url)

    with repo.connect() as c:
        c.execute(
            """INSERT INTO synergia.user_role_assignments (
                user_id, role_id, organization_id
            )
            SELECT %s, r.id, %s FROM synergia.roles r
            WHERE r.normalized_key = 'gestor'
            ON CONFLICT DO NOTHING""",
            (actor.user_id, org_a),
        )
        c.commit()

    xlsx_bytes = build_workbook(rows=3)

    # Item #3: Activation immediately enqueues first round; editing enabled
    # schedule abandons stale sync_run & cancels its queued collection.
    repo.upsert_sync_settings(
        actor=actor,
        organization_id=org_a,
        enabled=True,
        timezone_name="America/Manaus",
        daily_time="06:00",
    )
    first_cols = repo.list_collections(organization_ids=[org_a])
    assert len(first_cols) == 1
    assert first_cols[0]["state"] == "queued"

    repo.upsert_sync_settings(
        actor=actor,
        organization_id=org_a,
        enabled=True,
        timezone_name="America/Manaus",
        daily_time="07:00",
    )
    stale_col = repo.get_collection(first_cols[0]["id"], organization_ids=[org_a])
    assert stale_col["state"] == "cancelled"

    # Item #1: Cancelling during RPA is never overwritten and never publishes.
    col_cancel = repo.trigger_sync_run(
        actor=actor,
        organization_id=org_a,
        from_date=date(2026, 4, 1),
        to_date=date(2026, 4, 2),
    )
    claimed_cancel = repo.claim_next_queued(worker_id="worker-cancel-test")
    assert claimed_cancel is not None and claimed_cancel["id"] == col_cancel["id"]

    def cancel_mid_rpa(_cfg, **_kw) -> GmesRpaOutcome:
        repo.cancel_collection(actor=actor, collection_id=col_cancel["id"])
        return GmesRpaOutcome(
            manifest={
                "schema_version": GMES_RPA_SCHEMA_VERSION,
                "status": "ok",
                "runner_version": "1.0.0",
                "collected_at": "2026-04-02T12:00:00+00:00",
                "organization": "ALL",
                "period_from": "2026-04-01",
                "period_to": "2026-04-02",
                "searched_rows": 1,
                "xlsx_filename": "total-decision.xlsx",
                "xlsx_sha256": digest(xlsx_bytes),
                "discovered_organizations": ["NW1"],
                "source_org_ids": ["220922"],
            },
            xlsx_bytes=xlsx_bytes,
            search_rows=[{"ORG_CODE": "NW1", "WO_NAME": "WO-C1"}],
            awaiting_authentication=False,
        )

    res_cancel = process_gmes_collection(
        repo,
        claimed_cancel,
        storage_root=storage,
        rpa_config=GmesRpaConfig(enabled=True, command=("true",)),
        api_config=GmesApiConfig(enabled=False),
        rpa_runner=cancel_mid_rpa,
    )
    assert res_cancel["state"] == "cancelled"
    assert res_cancel["execution_id"] is None

    # Item #2: Expired lease recovers back to queued and can be claimed again.
    col_crash = repo.trigger_sync_run(
        actor=actor,
        organization_id=org_a,
        from_date=date(2026, 4, 3),
        to_date=date(2026, 4, 4),
    )
    claimed_crash = repo.claim_next_queued(worker_id="dead-worker", lease_seconds=60)
    assert claimed_crash is not None and claimed_crash["id"] == col_crash["id"]
    recovered = repo.recover_expired_leases(
        now=datetime.now(UTC) + timedelta(minutes=10)
    )
    assert recovered >= 1
    reclaimed = repo.claim_next_queued(worker_id="live-worker")
    assert reclaimed is not None and reclaimed["id"] == col_crash["id"]
    assert reclaimed["claimed_by"] == "live-worker"

    # Item #5 (user rule): Partial/full API failure marks hybrid_complete=False
    # and api_state='failed', but RPA primary collection still publishes cleanly!
    class _PartialFailApiClient(_FakeGmesApiClient):
        def discover_schedule_groups(self, org_id):
            if org_id == "999999":
                raise GmesError("gmes_upstream")
            return super().discover_schedule_groups(org_id)

    def two_org_rpa(_cfg, **_kw) -> GmesRpaOutcome:
        return GmesRpaOutcome(
            manifest={
                "schema_version": GMES_RPA_SCHEMA_VERSION,
                "status": "ok",
                "runner_version": "1.0.0",
                "collected_at": "2026-04-04T12:00:00+00:00",
                "organization": "ALL",
                "period_from": "2026-04-03",
                "period_to": "2026-04-04",
                "searched_rows": 1,
                "xlsx_filename": "total-decision.xlsx",
                "xlsx_sha256": digest(xlsx_bytes),
                "discovered_organizations": ["NW1", "NWH"],
                "source_org_ids": ["220922", "999999"],
            },
            xlsx_bytes=xlsx_bytes,
            search_rows=[
                {
                    "ORG_CODE": "NW1",
                    "WO_NAME": "WO-SYN-0001",
                    "TOTAL_DECISION_RESULT": "OK",
                }
            ],
            awaiting_authentication=False,
        )

    partial_res = process_gmes_collection(
        repo,
        reclaimed,
        storage_root=storage,
        rpa_config=GmesRpaConfig(enabled=True, command=("true",)),
        api_config=GmesApiConfig(
            enabled=True,
            base_url="https://gmes.example.invalid",
            token="synthetic-tok",
        ),
        rpa_runner=two_org_rpa,
        api_client_factory=_PartialFailApiClient,
    )
    assert partial_res["rpa_state"] == "done"
    assert partial_res["api_state"] == "failed"
    assert partial_res["execution_id"] is not None
    assert (
        partial_res["reconciliation_summary"]["technical_coverage"]["hybrid_complete"]
        is False
    )

    # Item #4: Changing an API quantity (1 -> 999) with identical XLSX &
    # identity_sha256 produces a NEW execution_id; identical reuse exposes
    # shared facts via list_production_facts(collection_id=...).
    finish_value = {"qty": 1}

    class _DynamicApiClient(_FakeGmesApiClient):
        def fetch_production_status(self, **kwargs):
            rows = super().fetch_production_status(**kwargs)
            rows[0]["FINISH_QTY"] = finish_value["qty"]
            return rows

        def fetch_pom_workorder_results(self, **kwargs):
            rows = super().fetch_pom_workorder_results(**kwargs)
            rows[0]["FINISH_QTY"] = finish_value["qty"]
            return rows

    def one_org_rpa(_cfg, **_kw) -> GmesRpaOutcome:
        return GmesRpaOutcome(
            manifest={
                "schema_version": GMES_RPA_SCHEMA_VERSION,
                "status": "ok",
                "runner_version": "1.0.0",
                "collected_at": "2026-04-05T12:00:00+00:00",
                "organization": "ALL",
                "period_from": "2026-04-05",
                "period_to": "2026-04-05",
                "searched_rows": 1,
                "xlsx_filename": "total-decision.xlsx",
                "xlsx_sha256": digest(xlsx_bytes),
                "discovered_organizations": ["NW1"],
                "source_org_ids": ["220922"],
            },
            xlsx_bytes=xlsx_bytes,
            search_rows=[
                {
                    "ORG_CODE": "NW1",
                    "WO_NAME": "WO-SYN-0001",
                    "TOTAL_DECISION_RESULT": "OK",
                }
            ],
            awaiting_authentication=False,
        )

    col_v1 = repo.trigger_sync_run(
        actor=actor,
        organization_id=org_a,
        from_date=date(2026, 4, 5),
        to_date=date(2026, 4, 5),
    )
    res_v1 = process_gmes_collection(
        repo,
        repo.claim_next_queued(worker_id="w1"),
        storage_root=storage,
        rpa_config=GmesRpaConfig(enabled=True, command=("true",)),
        api_config=GmesApiConfig(
            enabled=True, base_url="https://gmes.example.invalid", token="tok"
        ),
        rpa_runner=one_org_rpa,
        api_client_factory=_DynamicApiClient,
    )
    assert res_v1["id"] == col_v1["id"]

    # Identical second run reuses execution_id AND still lists facts!
    col_v1_dup = repo.trigger_sync_run(
        actor=actor,
        organization_id=org_a,
        from_date=date(2026, 4, 5),
        to_date=date(2026, 4, 5),
    )
    res_v1_dup = process_gmes_collection(
        repo,
        repo.claim_next_queued(worker_id="w2"),
        storage_root=storage,
        rpa_config=GmesRpaConfig(enabled=True, command=("true",)),
        api_config=GmesApiConfig(
            enabled=True, base_url="https://gmes.example.invalid", token="tok"
        ),
        rpa_runner=one_org_rpa,
        api_client_factory=_DynamicApiClient,
    )
    assert res_v1_dup["execution_id"] == res_v1["execution_id"]
    dup_facts = repo.list_production_facts(
        collection_id=col_v1_dup["id"], organization_ids=[org_a]
    )
    assert dup_facts["total"] == 1

    # Changing quantity 1 -> 999 publishes a brand new execution_id!
    finish_value["qty"] = 999
    col_v2 = repo.trigger_sync_run(
        actor=actor,
        organization_id=org_a,
        from_date=date(2026, 4, 5),
        to_date=date(2026, 4, 5),
    )
    res_v2 = process_gmes_collection(
        repo,
        repo.claim_next_queued(worker_id="w3"),
        storage_root=storage,
        rpa_config=GmesRpaConfig(enabled=True, command=("true",)),
        api_config=GmesApiConfig(
            enabled=True, base_url="https://gmes.example.invalid", token="tok"
        ),
        rpa_runner=one_org_rpa,
        api_client_factory=_DynamicApiClient,
    )
    assert res_v2["execution_id"] != res_v1["execution_id"]
    v2_facts = repo.list_production_facts(
        collection_id=col_v2["id"], organization_ids=[org_a]
    )
    assert v2_facts["total"] == 1
    assert float(v2_facts["items"][0]["finish_qty"]) == 999.0


def test_gmes_api_preflight_probe_degrades_to_rpa_only_and_recovers_to_hybrid(
    nfp_dataset,  # noqa: F811
) -> None:
    """API functional probe runs before RPA: degrades to RPA-only on failure,
    and automatically returns to hybrid RPA + API when the API recovers."""
    nfp_repo, actor, org_a, _org_b, storage = nfp_dataset
    repo = GmesRepository(nfp_repo.database_url)
    with repo.connect() as c:
        c.execute(
            """INSERT INTO synergia.user_role_assignments (
                user_id, role_id, organization_id
            )
            SELECT %s, r.id, %s FROM synergia.roles r
            WHERE r.normalized_key = 'gestor'
            ON CONFLICT DO NOTHING""",
            (actor.user_id, org_a),
        )
        c.commit()

    xlsx_bytes = build_workbook(rows=3)
    events: list[str] = []
    api_healthy = {"ok": False}

    class _FlakyApiClient(_FakeGmesApiClient):
        def discover_organizations(self) -> list[dict[str, str]]:
            events.append("api_probe")
            if not api_healthy["ok"]:
                raise GmesError("gmes_timeout")
            return super().discover_organizations()

        def fetch_production_status(self, **kwargs):
            events.append("api_data")
            return super().fetch_production_status(**kwargs)

    def _rpa(_cfg, *, from_date: date, to_date: date, organization: str = "ALL"):
        events.append("rpa")
        return GmesRpaOutcome(
            manifest={
                "schema_version": GMES_RPA_SCHEMA_VERSION,
                "status": "ok",
                "collected_at": datetime.now(UTC).isoformat(),
                "organization": organization,
                "period_from": from_date.isoformat(),
                "period_to": to_date.isoformat(),
                "searched_rows": 1,
                "xlsx_filename": "total-decision.xlsx",
                "xlsx_sha256": digest(xlsx_bytes),
                "discovered_organizations": ["NW1"],
                "source_org_ids": ["220922"],
            },
            xlsx_bytes=xlsx_bytes,
            search_rows=[
                {
                    "ORG_CODE": "NW1",
                    "WO_NAME": "WO-SYN-0001",
                    "TOTAL_DECISION_RESULT": "OK",
                }
            ],
            awaiting_authentication=False,
        )

    # 1. API unstable -> probe fails first, skips API fan-out, completes RPA-only.
    repo.trigger_sync_run(
        actor=actor,
        organization_id=org_a,
        from_date=date(2026, 4, 10),
        to_date=date(2026, 4, 10),
    )
    res_rpa_only = process_gmes_collection(
        repo,
        repo.claim_next_queued(worker_id="w-probe-1"),
        storage_root=storage,
        rpa_config=GmesRpaConfig(enabled=True, command=("true",)),
        api_config=GmesApiConfig(
            enabled=True, base_url="https://gmes.example.invalid", token="tok"
        ),
        rpa_runner=_rpa,
        api_client_factory=_FlakyApiClient,
    )
    assert events == ["api_probe", "rpa"]
    assert res_rpa_only["state"] == "completed"
    assert res_rpa_only["rpa_state"] == "done"
    assert res_rpa_only["api_state"] == "failed"
    assert res_rpa_only["execution_id"] is not None
    cov1 = res_rpa_only["reconciliation_summary"]["technical_coverage"]
    assert cov1["api_probe_ok"] is False
    assert cov1["api_probe_error"] == "gmes_timeout"
    assert cov1["hybrid_complete"] is False

    # 2. API recovers -> probe succeeds first, automatically runs hybrid RPA + API.
    events.clear()
    api_healthy["ok"] = True
    repo.trigger_sync_run(
        actor=actor,
        organization_id=org_a,
        from_date=date(2026, 4, 11),
        to_date=date(2026, 4, 11),
    )
    res_hybrid = process_gmes_collection(
        repo,
        repo.claim_next_queued(worker_id="w-probe-2"),
        storage_root=storage,
        rpa_config=GmesRpaConfig(enabled=True, command=("true",)),
        api_config=GmesApiConfig(
            enabled=True, base_url="https://gmes.example.invalid", token="tok"
        ),
        rpa_runner=_rpa,
        api_client_factory=_FlakyApiClient,
    )
    assert events[0] == "api_probe"
    assert events[1] == "rpa"
    assert "api_data" in events
    assert res_hybrid["state"] == "completed"
    assert res_hybrid["rpa_state"] == "done"
    assert res_hybrid["api_state"] == "done"
    cov2 = res_hybrid["reconciliation_summary"]["technical_coverage"]
    assert cov2["api_probe_ok"] is True
    assert cov2["hybrid_complete"] is True


def test_gmes_round2_lease_loss_resume_and_replay_fidelity(
    nfp_dataset,  # noqa: F811
) -> None:
    """PG16 regressions for Round-2 items #1 (lease loss), #3 (scheduled resume),
    #6 (budget enforcement), and #7 (RPA-only replay & replay-of-replay)."""
    nfp_repo, actor, org_a, _org_b, storage = nfp_dataset
    repo = GmesRepository(nfp_repo.database_url)
    with repo.connect() as c:
        c.execute(
            """INSERT INTO synergia.user_role_assignments (
                user_id, role_id, organization_id
            )
            SELECT %s, r.id, %s FROM synergia.roles r
            WHERE r.normalized_key = 'gestor'
            ON CONFLICT DO NOTHING""",
            (actor.user_id, org_a),
        )
        c.commit()

    xlsx_bytes = build_workbook(rows=3)

    # Item #1: After lease expires and is recovered (claimed_by -> NULL),
    # the stale worker CANNOT update progress or publish!
    col1 = repo.trigger_sync_run(
        actor=actor,
        organization_id=org_a,
        from_date=date(2026, 5, 1),
        to_date=date(2026, 5, 1),
    )
    claimed1 = repo.claim_next_queued(worker_id="stale-worker", lease_seconds=60)
    assert claimed1 is not None and claimed1["id"] == col1["id"]
    assert (
        repo.recover_expired_leases(now=datetime.now(UTC) + timedelta(minutes=10)) >= 1
    )
    assert (
        repo.update_collection_progress(
            col1["id"], state="collecting_api", expected_owner="stale-worker"
        )
        is False
    )
    from app.gmes_reconciliation import reconcile_gmes_channels

    with pytest.raises(GmesError) as exc_stale:
        repo.publish_collection(
            collection=claimed1,
            xlsx_bytes=xlsx_bytes,
            rpa_manifest={"organization": "ALL"},
            reconciliation=reconcile_gmes_channels(
                rpa_lots=[],
                api_prod_status_rows=[],
                api_pom_wo_rows=[],
                rpa_available=True,
                api_available=False,
            ),
            storage_root=storage,
            api_state="disabled",
            expected_owner="stale-worker",
        )
    assert exc_stale.value.code == "gmes_delegation_revoked"
    repo.cancel_collection(actor=actor, collection_id=col1["id"])

    # Item #3: Failed scheduled collection -> resume re-opens sync_run & succeeds!
    repo.upsert_sync_settings(
        actor=actor,
        organization_id=org_a,
        enabled=True,
        timezone_name="America/Manaus",
        daily_time="06:00",
    )
    sched_claimed = repo.claim_next_queued(worker_id="w-sched-1")
    assert sched_claimed is not None

    def _fail_rpa(_cfg, **_kw):
        raise GmesError("gmes_rpa_failed")

    failed_sched = process_gmes_collection(
        repo,
        sched_claimed,
        storage_root=storage,
        rpa_config=GmesRpaConfig(enabled=True, command=("true",)),
        api_config=GmesApiConfig(enabled=False),
        rpa_runner=_fail_rpa,
    )
    assert failed_sched["state"] == "incomplete"

    resumed_sched = repo.resume_collection(
        actor=actor, collection_id=failed_sched["id"]
    )
    assert resumed_sched["state"] == "queued"

    def _ok_rpa(_cfg, *, from_date: date, to_date: date, organization: str = "ALL"):
        return GmesRpaOutcome(
            manifest={
                "schema_version": GMES_RPA_SCHEMA_VERSION,
                "status": "ok",
                "collected_at": datetime.now(UTC).isoformat(),
                "organization": organization,
                "period_from": from_date.isoformat(),
                "period_to": to_date.isoformat(),
                "searched_rows": 1,
                "xlsx_filename": "total-decision.xlsx",
                "xlsx_sha256": digest(xlsx_bytes),
                "discovered_organizations": ["NW1"],
                "source_org_ids": ["220922"],
            },
            xlsx_bytes=xlsx_bytes,
            search_rows=[
                {
                    "ORG_CODE": "NW1",
                    "WO_NAME": "WO-SYN-0001",
                    "TOTAL_DECISION_RESULT": "OK",
                }
            ],
            awaiting_authentication=False,
        )

    ok_sched = process_gmes_collection(
        repo,
        repo.claim_next_queued(worker_id="w-sched-2"),
        storage_root=storage,
        rpa_config=GmesRpaConfig(enabled=True, command=("true",)),
        api_config=GmesApiConfig(enabled=False),
        rpa_runner=_ok_rpa,
    )
    assert ok_sched["state"] == "completed"
    assert ok_sched["reconciliation_summary"]["oqc_coverage"]["total_rpa_lots"] == 1

    # Item #7a: RPA-only replay preserves total_rpa_lots == 1!
    rpa_replay = repo.replay_collection(
        actor=actor,
        source_collection_id=ok_sched["id"],
        idempotency_key=uuid4(),
        storage_root=storage,
    )
    assert rpa_replay["reconciliation_summary"]["oqc_coverage"]["total_rpa_lots"] == 1

    # Item #7b: Hybrid replay-of-replay preserves api_state == "done"!
    col_hyb = repo.trigger_sync_run(
        actor=actor,
        organization_id=org_a,
        from_date=date(2026, 5, 2),
        to_date=date(2026, 5, 2),
    )
    res_hyb = process_gmes_collection(
        repo,
        repo.claim_next_queued(worker_id="w-hyb"),
        storage_root=storage,
        rpa_config=GmesRpaConfig(enabled=True, command=("true",)),
        api_config=GmesApiConfig(
            enabled=True, base_url="https://gmes.example.invalid", token="tok"
        ),
        rpa_runner=_ok_rpa,
        api_client_factory=_FakeGmesApiClient,
    )
    assert res_hyb["id"] == col_hyb["id"]
    rep1 = repo.replay_collection(
        actor=actor,
        source_collection_id=res_hyb["id"],
        idempotency_key=uuid4(),
        storage_root=storage,
    )
    assert rep1["api_state"] == "done"
    rep2 = repo.replay_collection(
        actor=actor,
        source_collection_id=rep1["id"],
        idempotency_key=uuid4(),
        storage_root=storage,
    )
    assert rep2["api_state"] == "done"
    assert rep2["execution_id"] == res_hyb["execution_id"]


def test_gmes_resume_reuses_rpa_unit_and_preserves_reconciliation_lots(
    nfp_dataset,  # noqa: F811
) -> None:
    """Round-6 Item #1: Resuming after RPA persisted reuses XLSX + rpa-lots.json
    without invoking the browser and preserves lots, matches, conflicts & scope."""
    nfp_repo, actor, org_a, _org_b, storage = nfp_dataset
    repo = GmesRepository(nfp_repo.database_url)
    with repo.connect() as c:
        c.execute(
            """INSERT INTO synergia.user_role_assignments (
                user_id, role_id, organization_id
            )
            SELECT %s, r.id, %s FROM synergia.roles r
            WHERE r.normalized_key = 'gestor'
            ON CONFLICT DO NOTHING""",
            (actor.user_id, org_a),
        )
        c.commit()

    xlsx_bytes = build_workbook(rows=3)
    col = repo.trigger_sync_run(
        actor=actor,
        organization_id=org_a,
        from_date=date(2026, 5, 10),
        to_date=date(2026, 5, 10),
    )
    claimed = repo.claim_next_queued(worker_id="w-rpa-reuse-1")
    assert claimed is not None and claimed["id"] == col["id"]

    # Persist completed RPA unit + minimized rpa-lots.json + manifest, then
    # simulate crash/interruption before publish (mark incomplete).
    from app.gmes_storage import write_gmes_artifact

    art_key, art_sha, art_size = write_gmes_artifact(
        storage, col["id"], "rpa", "total-decision.xlsx", xlsx_bytes
    )
    lots = [
        {
            "ORG_CODE": "NW1",
            "WO_NAME": "WO-SYN-0001",
            "TOTAL_DECISION_RESULT": None,
            "HOLD_QTY": "120",
        }
    ]
    lots_key, lots_sha, _ = write_gmes_artifact(
        storage, col["id"], "rpa", "rpa-lots.json", lots
    )
    manifest = {
        "schema_version": GMES_RPA_SCHEMA_VERSION,
        "status": "ok",
        "collected_at": datetime.now(UTC).isoformat(),
        "organization": "ALL",
        "period_from": "2026-05-10",
        "period_to": "2026-05-10",
        "searched_rows": 1,
        "xlsx_data_rows": 3,
        "xlsx_filename": "total-decision.xlsx",
        "xlsx_sha256": art_sha,
        "discovered_organizations": ["NW1"],
        "source_org_ids": ["220922"],
    }
    repo.record_unit(
        collection_id=col["id"],
        channel="rpa",
        unit_key="rpa:ALL:2026-05-10..2026-05-10",
        external_organization="ALL",
        from_date=date(2026, 5, 10),
        to_date=date(2026, 5, 10),
        state="done",
        attempts=1,
        row_count=1,
        source_sha256=art_sha,
        artifact_sha256=art_sha,
        artifact_key=art_key,
        size_bytes=art_size,
        metadata={
            "discovered_organizations": ["NW1"],
            "rpa_lots_key": lots_key,
            "rpa_lots_sha256": lots_sha,
        },
        expected_owner="w-rpa-reuse-1",
    )
    repo.update_collection_progress(
        col["id"],
        state="incomplete",
        rpa_state="done",
        api_state="failed",
        error_code="gmes_timeout",
        rpa_manifest=manifest,
        finished=True,
        expected_owner="w-rpa-reuse-1",
    )

    # Resume and process with a browser runner that MUST NOT be called!
    resumed = repo.resume_collection(actor=actor, collection_id=col["id"])
    assert resumed["state"] == "queued"

    def _forbidden_rpa(*_a, **_kw):
        raise AssertionError("RPA browser must not run when unit is done")

    published = process_gmes_collection(
        repo,
        repo.claim_next_queued(worker_id="w-rpa-reuse-2"),
        storage_root=storage,
        rpa_config=GmesRpaConfig(enabled=True, command=("true",)),
        api_config=GmesApiConfig(
            enabled=True, base_url="https://gmes.example.invalid", token="tok"
        ),
        rpa_runner=_forbidden_rpa,
        api_client_factory=_FakeGmesApiClient,
    )
    assert published["state"] == "completed"
    rec = published["reconciliation_summary"]
    assert rec["oqc_coverage"]["total_rpa_lots"] == 1
    assert rec["api_coverage"]["matched_with_rpa"] == 1
    assert rec["conflicts"]["oqc_rslt_masked_by_api"] == 1
    assert rec["technical_coverage"]["api_scope"] == "rpa_scoped"
    assert rec["technical_coverage"]["xlsx_vs_search_delta"] == 2
