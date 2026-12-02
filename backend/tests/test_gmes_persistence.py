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

    # Grant gestor role (includes gmes.manage from migration 0046) on org_a.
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

    # 1. Configure sync and verify due scheduler enqueues a collection
    repo.upsert_sync_settings(
        actor=actor,
        organization_id=org_a,
        enabled=True,
        timezone_name="America/Manaus",
        daily_time="06:00",
    )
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
