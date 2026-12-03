"""Unit tests for GMES/OQC hybrid integration (RPA primary + GMES API complementary)."""

from __future__ import annotations

import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from app.gmes_client import GmesApiClient, GmesApiConfig
from app.gmes_contract import (
    GMES_RPA_SCHEMA_VERSION,
    GmesError,
    calendar_month_window,
    digest,
    filter_raw_production_status_rows,
    parse_non_negative_decimal,
    partition_date_range,
    validate_rpa_manifest,
)
from app.gmes_reconciliation import reconcile_gmes_channels
from app.gmes_rpa_runner import GmesRpaConfig, run_gmes_rpa
from app.main import create_app


def test_calendar_month_window_and_partitions() -> None:
    assert calendar_month_window(date(2026, 3, 31)) == (
        date(2026, 2, 28),
        date(2026, 3, 31),
    )
    assert calendar_month_window(date(2026, 12, 2)) == (
        date(2026, 11, 2),
        date(2026, 12, 2),
    )
    parts = partition_date_range(date(2026, 11, 2), date(2026, 11, 16), max_days=7)
    assert parts == [
        (date(2026, 11, 2), date(2026, 11, 8)),
        (date(2026, 11, 9), date(2026, 11, 15)),
        (date(2026, 11, 16), date(2026, 11, 16)),
    ]


def test_parse_non_negative_decimal_rejects_invalid_and_extreme_exponents() -> None:
    assert parse_non_negative_decimal("245.5") == Decimal("245.5")
    assert parse_non_negative_decimal(None) is None
    with pytest.raises(GmesError):
        parse_non_negative_decimal(-1)
    with pytest.raises(GmesError):
        parse_non_negative_decimal(True)
    with pytest.raises(GmesError):
        parse_non_negative_decimal("1e99999")


def test_validate_rpa_manifest_requires_schema_version_and_valid_fields() -> None:
    valid = {
        "schema_version": GMES_RPA_SCHEMA_VERSION,
        "status": "ok",
        "collected_at": "2026-12-02T20:00:00+00:00",
        "organization": "ALL",
        "period_from": "2026-11-02",
        "period_to": "2026-12-02",
        "searched_rows": 22,
        "xlsx_filename": "total-decision.xlsx",
        "xlsx_sha256": "a" * 64,
        "discovered_organizations": ["NW1", "NWH"],
        "source_org_ids": ["220922"],
    }
    parsed = validate_rpa_manifest(valid)
    assert parsed["schema_version"] == GMES_RPA_SCHEMA_VERSION
    assert parsed["searched_rows"] == 22

    missing_version = {k: v for k, v in valid.items() if k != "schema_version"}
    with pytest.raises(GmesError) as exc:
        validate_rpa_manifest(missing_version)
    assert exc.value.code == "gmes_response_contract"


def test_filter_raw_production_status_rows_excludes_totals() -> None:
    rows = [
        {"FLAG": "1-TOTAL", "WORK_ORDER_NAME": "TOTAL"},
        {"FLAG": "2-SUBTOTAL", "WORK_ORDER_NAME": "SUB"},
        {"FLAG": "3-RAW", "WORK_ORDER_NAME": "WO-001"},
    ]
    filtered = filter_raw_production_status_rows(rows)
    assert [r["WORK_ORDER_NAME"] for r in filtered] == ["WO-001"]


def test_reconcile_detects_test_invisible_and_api_ok_masking_hold() -> None:
    rpa_lots = [
        {
            "ORG_CODE": "NW1",
            "WO_NAME": "WO-HOLD",
            "TOTAL_DECISION_RESULT": None,
            "HOLD_QTY": "471",
        },
        {
            "ORG_CODE": "NW1",
            "WO_NAME": "WO-TEST",
            "TOTAL_DECISION_RESULT": "TEST",
            "HOLD_QTY": "0",
        },
        {
            "ORG_CODE": "NWH",
            "WO_NAME": "WO-OK",
            "TOTAL_DECISION_RESULT": "OK",
            "HOLD_QTY": "0",
        },
    ]
    api_ps = [
        {
            "ORGANIZATION_CODE": "NW1",
            "WORK_ORDER_NAME": "WO-HOLD",
            "OQC_RSLT": "OK",
            "FINISH_QTY": 499,
        },
        {
            "ORGANIZATION_CODE": "NW1",
            "WORK_ORDER_NAME": "WO-TEST",
            "OQC_RSLT": None,
            "FINISH_QTY": 20,
        },
        {
            "ORGANIZATION_CODE": "NWH",
            "WORK_ORDER_NAME": "WO-OK",
            "OQC_RSLT": "OK",
            "FINISH_QTY": 500,
        },
        {
            "ORGANIZATION_CODE": "NW1",
            "WORK_ORDER_NAME": "WO-NO-LOT",
            "OQC_RSLT": None,
            "FINISH_QTY": 120,
        },
    ]
    api_pw = [
        {
            "ORGANIZATION_CODE": "NW1",
            "WORK_ORDER_NAME": "WO-HOLD",
            "PRODUCTION_PLAN_QTY": 500,
            "OQC_OK_QTY": 28,
            "OQC_HOLD_QTY": 0,
        },
        {
            "ORGANIZATION_CODE": "NW1",
            "WORK_ORDER_NAME": "WO-TEST",
            "PRODUCTION_PLAN_QTY": 20,
            "OQC_OK_QTY": 0,
            "OQC_HOLD_QTY": 0,
        },
        {
            "ORGANIZATION_CODE": "NWH",
            "WORK_ORDER_NAME": "WO-OK",
            "PRODUCTION_PLAN_QTY": 500,
            "OQC_OK_QTY": 500,
            "OQC_HOLD_QTY": 0,
        },
    ]

    result = reconcile_gmes_channels(
        rpa_lots=rpa_lots,
        api_prod_status_rows=api_ps,
        api_pom_wo_rows=api_pw,
        rpa_available=True,
        api_available=True,
    )
    by_wo = {f.workorder_number: f for f in result.facts}
    assert by_wo["WO-HOLD"].reconciliation_status == "oqc_rslt_masked_conflict"
    assert by_wo["WO-TEST"].reconciliation_status == "matched_rpa"
    assert by_wo["WO-OK"].reconciliation_status == "matched_rpa"
    assert by_wo["WO-NO-LOT"].reconciliation_status == "api_only_no_oqc_lot"
    assert result.summary["conflicts"]["oqc_rslt_masked_by_api"] == 1
    assert result.summary["conflicts"]["test_lots_null_in_api"] == 1
    assert result.summary["api_coverage"]["matched_with_rpa"] == 3
    assert result.summary["api_coverage"]["api_only_without_oqc_lot"] == 1


def test_gmes_api_client_security_and_error_handling() -> None:
    with pytest.raises(GmesError) as exc:
        GmesApiConfig.from_environment(
            {
                "GMES_API_ENABLED": "true",
                "GMES_API_BASE_URL": "http://internal.example.invalid:8001",
                "GMES_API_TOKEN": "tok-1",
            }
        )
    assert exc.value.code == "gmes_configuration"

    cfg = GmesApiConfig.from_environment(
        {
            "GMES_API_ENABLED": "true",
            "GMES_API_BASE_URL": "http://internal.example.invalid:8001",
            "GMES_API_HTTP_APPROVED_ORIGIN": "http://internal.example.invalid:8001",
            "GMES_API_TOKEN": "tok-1",
            "GMES_API_ATTEMPTS": "1",
        }
    )

    def handler_401(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": "unauthorized"})

    client_401 = GmesApiClient(
        cfg, transport=httpx.MockTransport(handler_401), sleep_fn=lambda _: None
    )
    with pytest.raises(GmesError) as exc_401:
        client_401.discover_organizations()
    assert exc_401.value.code == "gmes_credentials"

    def handler_ok(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/gmes/org-combo":
            return httpx.Response(
                200, json={"data": [{"CBO_CODE": "220922", "CBO_NAME": "[NW1] AZ_LTV"}]}
            )
        return httpx.Response(200, json={"data": []})

    client_ok = GmesApiClient(
        cfg, transport=httpx.MockTransport(handler_ok), sleep_fn=lambda _: None
    )
    orgs = client_ok.discover_organizations()
    assert orgs == [{"organization_id": "220922", "organization_name": "[NW1] AZ_LTV"}]


def test_gmes_rpa_runner_fail_closed_and_success(tmp_path: Path) -> None:
    with pytest.raises(GmesError) as exc:
        run_gmes_rpa(
            GmesRpaConfig(enabled=False),
            from_date=date(2026, 12, 1),
            to_date=date(2026, 12, 2),
        )
    assert exc.value.code == "gmes_rpa_disabled"

    fake_script = tmp_path / "fake_rpa.py"
    fake_script.write_text(
        """
import hashlib, json, os
from pathlib import Path
out = Path(os.environ["GMES_RPA_OUTPUT_DIR"])
xlsx = out / "total-decision.xlsx"
xlsx.write_bytes(b"fake-xlsx-bytes")
manifest = {
    "schema_version": "gmes-rpa@1.0.0",
    "status": "ok",
    "collected_at": "2026-12-02T20:00:00+00:00",
    "organization": "ALL",
    "period_from": os.environ["GMES_RPA_PERIOD_FROM"],
    "period_to": os.environ["GMES_RPA_PERIOD_TO"],
    "searched_rows": 1,
    "xlsx_filename": "total-decision.xlsx",
    "xlsx_sha256": hashlib.sha256(b"fake-xlsx-bytes").hexdigest(),
    "discovered_organizations": ["NW1"],
}
Path(os.environ["GMES_RPA_MANIFEST_JSON"]).write_text(json.dumps(manifest),
encoding="utf-8")
""",
        encoding="utf-8",
    )
    cfg = GmesRpaConfig(
        enabled=True, command=(sys.executable, str(fake_script)), timeout_seconds=30
    )
    outcome = run_gmes_rpa(cfg, from_date=date(2026, 12, 1), to_date=date(2026, 12, 2))
    assert not outcome.awaiting_authentication
    assert outcome.xlsx_bytes == b"fake-xlsx-bytes"
    assert outcome.manifest["xlsx_sha256"] == digest(b"fake-xlsx-bytes")


def test_openapi_exposes_gmes_oqc_routes() -> None:
    with patch.dict("os.environ", {"SYNERGIA_ENV": "development"}):
        app = create_app()
    paths = app.openapi()["paths"]
    for expected in (
        "/integrations/gmes-oqc/configuration",
        "/integrations/gmes-oqc/source-organizations",
        "/integrations/gmes-oqc/synchronizations/organizations",
        "/integrations/gmes-oqc/synchronizations/{organization_id}",
        "/integrations/gmes-oqc/synchronizations/{organization_id}/run",
        "/integrations/gmes-oqc/rpa/trigger",
        "/integrations/gmes-oqc/collections",
        "/integrations/gmes-oqc/collections/{collection_id}",
        "/integrations/gmes-oqc/collections/{collection_id}/production-facts",
        "/integrations/gmes-oqc/collections/{collection_id}/resume",
        "/integrations/gmes-oqc/collections/{collection_id}/replay",
    ):
        assert expected in paths


def test_worker_aligns_complementary_api_window_to_rpa_period() -> None:
    from app.gmes_worker import _resolve_api_window

    api_from, api_to = _resolve_api_window(
        date(2026, 11, 2),
        date(2026, 12, 2),
        {
            "period_from": "2026-12-02",
            "period_to": "2026-12-02",
            "earliest_prod_date": "2026-12-01",
        },
    )
    assert api_from == date(2026, 12, 1)
    assert api_to == date(2026, 12, 2)


def test_reconcile_isolates_homonymous_workorders_across_organizations() -> None:
    rpa_lots = [
        {"ORG_CODE": "ORG-A", "WO_NAME": "WO-SHARED", "TOTAL_DECISION_RESULT": "OK"},
    ]
    api_ps = [
        {
            "ORGANIZATION_CODE": "ORG-B",
            "WORK_ORDER_NAME": "WO-SHARED",
            "FINISH_QTY": 10,
        },
        {"WORK_ORDER_NAME": "WO-NO-ORG", "FINISH_QTY": 5},
        {"WORK_ORDER_NAME": "WO-NO-ORG", "FINISH_QTY": 7},
    ]
    result = reconcile_gmes_channels(
        rpa_lots=rpa_lots,
        api_prod_status_rows=api_ps,
        api_pom_wo_rows=[],
        rpa_available=True,
        api_available=True,
    )
    assert result.summary["api_coverage"]["matched_with_rpa"] == 0
    assert result.summary["oqc_coverage"]["rpa_only_workorders"] == 1
    assert result.summary["conflicts"]["missing_org_api_rows"] == 2
    assert len(result.facts) == 3


def test_canonical_facts_digest_detects_quantity_change_and_ignores_order() -> None:
    from app.gmes_repository import _canonical_fact_payload

    r1 = reconcile_gmes_channels(
        rpa_lots=[],
        api_prod_status_rows=[
            {"ORGANIZATION_CODE": "NW1", "WORK_ORDER_NAME": "WO-1", "FINISH_QTY": 1},
            {"ORGANIZATION_CODE": "NW1", "WORK_ORDER_NAME": "WO-2", "FINISH_QTY": 2},
        ],
        api_pom_wo_rows=[],
        rpa_available=True,
        api_available=True,
    )
    r2_reordered = reconcile_gmes_channels(
        rpa_lots=[],
        api_prod_status_rows=[
            {"ORGANIZATION_CODE": "NW1", "WORK_ORDER_NAME": "WO-2", "FINISH_QTY": 2},
            {"ORGANIZATION_CODE": "NW1", "WORK_ORDER_NAME": "WO-1", "FINISH_QTY": 1},
        ],
        api_pom_wo_rows=[],
        rpa_available=True,
        api_available=True,
    )
    r3_changed = reconcile_gmes_channels(
        rpa_lots=[],
        api_prod_status_rows=[
            {"ORGANIZATION_CODE": "NW1", "WORK_ORDER_NAME": "WO-1", "FINISH_QTY": 999},
            {"ORGANIZATION_CODE": "NW1", "WORK_ORDER_NAME": "WO-2", "FINISH_QTY": 2},
        ],
        api_pom_wo_rows=[],
        rpa_available=True,
        api_available=True,
    )

    def _d(res):
        return digest(
            sorted(
                (_canonical_fact_payload(f) for f in res.facts),
                key=lambda x: (
                    x["identity_sha256"],
                    x["external_organization"],
                    x["workorder_number"],
                ),
            )
        )

    assert _d(r1) == _d(r2_reordered)
    assert _d(r1) != _d(r3_changed)


def test_deploy_flow_required_app_services_includes_enabled_gmes_worker() -> None:
    import sys
    from pathlib import Path

    scripts_dir = str(Path(__file__).resolve().parents[2] / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from deploy_flow import ApplyWorkflow

    wf = ApplyWorkflow.__new__(ApplyWorkflow)
    wf.config = {
        "services": {
            "backend": {},
            "web": {},
            "gmes-worker": {"environment": {"GMES_RPA_ENABLED": "true"}},
            "gerp-worker": {"environment": {"GERP_RPA_ENABLED": "false"}},
        }
    }
    assert wf.required_app_services() == ("backend", "web", "gmes-worker")

    wf.config["services"]["gerp-worker"]["environment"]["GERP_RPA_ENABLED"] = "true"
    assert wf.required_app_services() == (
        "backend",
        "web",
        "gerp-worker",
        "gmes-worker",
    )

    wf.config["services"]["gmes-worker"]["environment"]["GMES_RPA_ENABLED"] = "false"
    assert wf.required_app_services() == ("backend", "web", "gerp-worker")


def test_probe_gmes_api_functional_fail_fast_and_empty_catalog() -> None:
    from app.gmes_worker import _probe_gmes_api_functional

    seen_cfgs: list[GmesApiConfig] = []

    class _OkClient:
        def __init__(self, cfg: GmesApiConfig) -> None:
            seen_cfgs.append(cfg)

        def discover_organizations(self) -> list[dict[str, str]]:
            return [{"organization_id": "220922", "organization_name": "NW1"}]

    class _EmptyClient:
        def __init__(self, _cfg: GmesApiConfig) -> None:
            pass

        def discover_organizations(self) -> list[dict[str, str]]:
            return []

    class _TimeoutClient:
        def __init__(self, _cfg: GmesApiConfig) -> None:
            pass

        def discover_organizations(self) -> list[dict[str, str]]:
            raise GmesError("gmes_timeout")

    cfg = GmesApiConfig(
        enabled=True,
        base_url="https://gmes.example.invalid",
        token="tok",
        read_timeout=60,
        attempts=3,
    )
    ok, orgs, err, _ms = _probe_gmes_api_functional(
        cfg, _OkClient, probe_timeout_seconds=7
    )
    assert ok is True
    assert err is None
    assert len(orgs) == 1
    assert seen_cfgs[0].attempts == 1
    assert seen_cfgs[0].read_timeout == 7

    ok2, orgs2, err2, _ms2 = _probe_gmes_api_functional(cfg, _EmptyClient)
    assert ok2 is False
    assert orgs2 == []
    assert err2 == "gmes_catalog_empty"

    ok3, orgs3, err3, _ms3 = _probe_gmes_api_functional(cfg, _TimeoutClient)
    assert ok3 is False
    assert orgs3 == []
    assert err3 == "gmes_timeout"


def test_reconcile_preserves_zero_and_flags_duplicate_api_divergence() -> None:
    res = reconcile_gmes_channels(
        rpa_lots=[],
        api_prod_status_rows=[
            {"ORGANIZATION_CODE": "NW1", "WORK_ORDER_NAME": "WO-Z", "FINISH_QTY": 7},
            {"ORGANIZATION_CODE": "NW1", "WORK_ORDER_NAME": "WO-Z", "FINISH_QTY": 999},
        ],
        api_pom_wo_rows=[
            {"ORGANIZATION_CODE": "NW1", "WORK_ORDER_NAME": "WO-Z", "FINISH_QTY": 0},
        ],
        rpa_available=True,
        api_available=True,
    )
    assert len(res.facts) == 1
    assert res.facts[0].finish_qty == Decimal("0")
    assert res.facts[0].source_values["duplicate_api_conflict"] is True
    assert res.summary["conflicts"]["duplicate_api_wo_conflicts"] == 1


def test_gmes_client_streaming_max_bytes_and_http_date_retry_after() -> None:
    from datetime import UTC, datetime, timedelta
    from email.utils import format_datetime

    future_http_date = format_datetime(
        datetime.now(UTC) + timedelta(seconds=12), usegmt=True
    )
    parsed = GmesApiClient._parse_retry_after(future_http_date)
    assert 8.0 <= parsed <= 15.0

    def _huge_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            content=b'{"data": [' + (b'{"CBO_CODE":"1"},' * 500) + b"{}]}",
        )

    cfg = GmesApiConfig(
        enabled=True,
        base_url="https://gmes.example.invalid",
        token="tok",
        max_bytes=512,
        attempts=1,
    )
    client = GmesApiClient(cfg, transport=httpx.MockTransport(_huge_handler))
    with pytest.raises(GmesError) as exc:
        client.discover_organizations()
    assert exc.value.code == "gmes_response_too_large"


def test_minimize_api_rows_strips_restricted_fields() -> None:
    from app.gmes_worker import _ALLOWED_PS_KEYS, _minimize_api_rows

    minimized = _minimize_api_rows(
        [
            {
                "ORGANIZATION_CODE": "NW1",
                "WORK_ORDER_NAME": "WO-1",
                "FINISH_QTY": 10,
                "OPERATOR_EMAIL": "secret@example.invalid",
                "INTERNAL_CPF": "00000000000",
            }
        ],
        _ALLOWED_PS_KEYS,
    )
    assert minimized == [
        {"ORGANIZATION_CODE": "NW1", "WORK_ORDER_NAME": "WO-1", "FINISH_QTY": 10}
    ]


def test_fetch_org_complementary_api_raises_timeout_when_deadline_expired() -> None:
    import time

    from app.gmes_worker import _fetch_org_complementary_api

    cfg = GmesApiConfig(
        enabled=True, base_url="https://gmes.example.invalid", token="tok"
    )
    with pytest.raises(GmesError) as exc:
        _fetch_org_complementary_api(
            oid="220922",
            api_config=cfg,
            api_client_factory=lambda _c: None,
            api_from=date(2026, 4, 1),
            api_to=date(2026, 4, 2),
            source_line_ids=set(),
            deadline=time.perf_counter() - 1.0,
        )
    assert exc.value.code == "gmes_timeout"


def test_round5_manifest_xlsx_rows_client_deadline_heartbeat_and_dst_utc() -> None:
    import time
    from datetime import UTC, datetime
    from uuid import uuid4

    from app.gmes_contract import validate_rpa_manifest
    from app.gmes_repository import _compute_next_run
    from app.gmes_worker import _fetch_org_complementary_api, _LeaseHeartbeat

    # 1. validate_rpa_manifest preserves xlsx_data_rows
    valid = validate_rpa_manifest(
        {
            "schema_version": "gmes-rpa@1.0.0",
            "status": "ok",
            "collected_at": "2026-12-03T12:00:00+00:00",
            "organization": "ALL",
            "period_from": "2026-12-01",
            "period_to": "2026-12-03",
            "searched_rows": 10,
            "xlsx_data_rows": 11,
            "xlsx_filename": "total-decision.xlsx",
            "xlsx_sha256": "a" * 64,
            "discovered_organizations": ["NW1"],
        }
    )
    assert valid["xlsx_data_rows"] == 11

    # 2. GmesApiClient enforces deadline before issuing HTTP calls
    calls = {"n": 0}

    def _never_called(_req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, json={"data": []})

    cfg = GmesApiConfig(
        enabled=True, base_url="https://gmes.example.invalid", token="tok"
    )
    expired_client = GmesApiClient(
        cfg,
        transport=httpx.MockTransport(_never_called),
        deadline=time.perf_counter() - 1.0,
    )
    with pytest.raises(GmesError) as exc_dl:
        expired_client.discover_organizations()
    assert exc_dl.value.code == "gmes_timeout"
    assert calls["n"] == 0

    # 3. _fetch_org_complementary_api tracks skipped non-FA groups
    class _MixedGroupClient:
        def __init__(self, _cfg, **_kw) -> None:
            pass

        def discover_schedule_groups(self, _oid: str):
            return [
                {"schedule_group_id": "1", "facility_code": "AZ_FA"},
                {"schedule_group_id": "2", "facility_code": "AZ_SMT"},
            ]

        def discover_wip_lines(self, _gid: str):
            return [{"wip_line_id": "L1", "wip_line_name": "L1"}]

        def fetch_production_status(self, **_kw):
            return []

        def fetch_pom_workorder_results(self, **_kw):
            return []

    _ps, _pw, skipped = _fetch_org_complementary_api(
        oid="999888",
        api_config=cfg,
        api_client_factory=_MixedGroupClient,
        api_from=date(2026, 5, 1),
        api_to=date(2026, 5, 1),
        source_line_ids=set(),
        deadline=time.perf_counter() + 10.0,
    )
    assert skipped == 1

    # 4. _LeaseHeartbeat signals loss when renew_lease returns False
    class _FakeRepo:
        def renew_lease(self, _cid, *, worker_id: str) -> bool:
            return False

    with _LeaseHeartbeat(_FakeRepo(), uuid4(), "w-1", interval_seconds=0.01) as hb:
        hb.lost.wait(timeout=1.0)
        assert hb.lost.is_set()

    # 5. _compute_next_run compares in UTC across DST fall-back repeated hour
    # 2026-11-01 01:15 EST (UTC-5, second occurrence) == 06:15 UTC;
    # daily_time 01:30 EDT (first occurrence) is 05:30 UTC (already in the past!).
    second_0115_ny_utc = datetime(2026, 11, 1, 6, 15, tzinfo=UTC)
    nxt = _compute_next_run("America/New_York", "01:30", second_0115_ny_utc)
    assert nxt > second_0115_ny_utc


def test_round6_xlsx_consistency_429_deadline_streaming_and_as_completed_timeout() -> (
    None
):
    import time

    from scripts.generate_total_decision_fixture import build_workbook

    from app.gmes_worker import (
        _get_org_topology,
        _parse_total_decision_xlsx_lots,
        _sync_rpa_lots_with_published_xlsx,
    )

    # 1. Item #2: XLSX capture consistency detects added/missing lots & decision change
    xlsx_bytes = build_workbook(rows=3)
    records = _parse_total_decision_xlsx_lots(xlsx_bytes)
    first = records[0]
    second = records[1]
    search_rows = [
        {
            "ORG_CODE": "NW1",
            "WO_NAME": first["workorder_number"],
            "OQC_LOT_ID": first["oqc_lot_id"],
            "TOTAL_DECISION_RESULT": "HOLD"
            if str(first.get("total_decision_result") or "").upper() != "HOLD"
            else "NG",
        },
        {
            "ORG_CODE": "NW1",
            "WO_NAME": second["workorder_number"],
            "OQC_LOT_ID": second["oqc_lot_id"],
            "TOTAL_DECISION_RESULT": second.get("total_decision_result"),
        },
    ]
    effective, consistency = _sync_rpa_lots_with_published_xlsx(
        xlsx_bytes, search_rows, ["NW1"]
    )
    assert consistency["verified"] is True
    assert consistency["decision_changes"] == 1
    assert consistency["added_in_xlsx"] == 1
    assert consistency["added_incorporated"] == 1
    assert len(effective) == 3
    assert effective[0]["TOTAL_DECISION_RESULT"] == first.get("total_decision_result")

    # 2. Item #3a: HTTP 429 with Retry-After > remaining deadline raises gmes_timeout
    slept: list[float] = []

    def _429_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "30"})

    cfg = GmesApiConfig(
        enabled=True, base_url="https://gmes.example.invalid", token="tok", attempts=2
    )
    c429 = GmesApiClient(
        cfg,
        transport=httpx.MockTransport(_429_handler),
        sleep_fn=slept.append,
        deadline=time.perf_counter() + 1.0,
    )
    with pytest.raises(GmesError) as exc429:
        c429.discover_organizations()
    assert exc429.value.code == "gmes_timeout"
    assert slept == []

    # 3. Item #3b: Streaming chunks past aggregate deadline raise gmes_timeout
    class _SlowStream(httpx.SyncByteStream):
        def __iter__(self):
            yield b'{"data": ['
            time.sleep(0.15)
            yield b"]}"

    def _slow_stream_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"content-type": "application/json"}, stream=_SlowStream()
        )

    c_stream = GmesApiClient(
        cfg,
        transport=httpx.MockTransport(_slow_stream_handler),
        deadline=time.perf_counter() + 0.05,
    )
    with pytest.raises(GmesError) as exc_st:
        c_stream.discover_organizations()
    assert exc_st.value.code == "gmes_timeout"

    # 4. Item #3c: _get_org_topology aborts promptly on as_completed timeout
    class _HangingGroupClient:
        def __init__(self, _cfg, **_kw) -> None:
            pass

        def discover_schedule_groups(self, _oid: str):
            return [
                {"schedule_group_id": "G1", "facility_code": "AZ_FA"},
                {"schedule_group_id": "G2", "facility_code": "AZ_FA"},
            ]

        def discover_wip_lines(self, _gid: str):
            time.sleep(5.0)
            return []

    t0 = time.perf_counter()
    with pytest.raises(GmesError) as exc_top:
        _get_org_topology(
            oid="777111",
            api_config=cfg,
            api_client_factory=_HangingGroupClient,
            deadline=t0 + 0.15,
        )
    assert exc_top.value.code == "gmes_timeout"
    assert (time.perf_counter() - t0) < 1.5


def test_sync_rpa_lots_updates_hold_qty_zero_increase_and_none_without_false_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import gmes_worker

    fake_xlsx_records = [
        # Case 1: HOLD/120 in search -> OK/0 in published XLSX (must NOT conflict!)
        {
            "workorder_number": "WO-RELEASED",
            "oqc_lot_id": "LOT-1",
            "total_decision_result": "OK",
            "hold_qty": 0,
        },
        # Case 2: OK/0 in search -> OK/15 in XLSX (hold increased -> conflict!)
        {
            "workorder_number": "WO-HELD",
            "oqc_lot_id": "LOT-2",
            "total_decision_result": "OK",
            "hold_qty": 15,
        },
        # Case 3: HOLD/50 in search -> OK/None in published XLSX (None preserved!)
        {
            "workorder_number": "WO-NULL-HOLD",
            "oqc_lot_id": "LOT-3",
            "total_decision_result": "OK",
            "hold_qty": None,
        },
    ]
    monkeypatch.setattr(
        gmes_worker, "_parse_total_decision_xlsx_lots", lambda _b: fake_xlsx_records
    )

    search_rows = [
        {
            "ORG_CODE": "NW1",
            "WO_NAME": "WO-RELEASED",
            "OQC_LOT_ID": "LOT-1",
            "TOTAL_DECISION_RESULT": "HOLD",
            "HOLD_QTY": 120,
            "hold_qty": 120,
        },
        {
            "ORG_CODE": "NW1",
            "WO_NAME": "WO-HELD",
            "OQC_LOT_ID": "LOT-2",
            "TOTAL_DECISION_RESULT": "OK",
            "HOLD_QTY": 0,
        },
        {
            "ORG_CODE": "NW1",
            "WO_NAME": "WO-NULL-HOLD",
            "OQC_LOT_ID": "LOT-3",
            "TOTAL_DECISION_RESULT": "HOLD",
            "HOLD_QTY": 50,
            "hold_qty": 50,
        },
    ]
    effective, consistency = gmes_worker._sync_rpa_lots_with_published_xlsx(
        b"synthetic", search_rows, ["NW1"]
    )
    assert consistency["decision_changes"] == 2
    assert consistency["hold_qty_changes"] == 3
    assert effective[0]["HOLD_QTY"] == 0
    assert effective[0]["hold_qty"] == 0
    assert effective[1]["HOLD_QTY"] == 15
    assert effective[1]["hold_qty"] == 15
    assert effective[2]["HOLD_QTY"] is None
    assert effective[2]["hold_qty"] is None

    rec = reconcile_gmes_channels(
        rpa_lots=effective,
        api_prod_status_rows=[
            {
                "ORGANIZATION_CODE": "NW1",
                "WORK_ORDER_NAME": "WO-RELEASED",
                "OQC_RSLT": "OK",
            },
            {
                "ORGANIZATION_CODE": "NW1",
                "WORK_ORDER_NAME": "WO-HELD",
                "OQC_RSLT": "OK",
            },
            {
                "ORGANIZATION_CODE": "NW1",
                "WORK_ORDER_NAME": "WO-NULL-HOLD",
                "OQC_RSLT": "OK",
            },
        ],
        api_pom_wo_rows=[],
        rpa_available=True,
        api_available=True,
    )
    by_wo = {f.workorder_number: f.reconciliation_status for f in rec.facts}
    assert by_wo["WO-RELEASED"] == "matched_rpa"
    assert by_wo["WO-HELD"] == "oqc_rslt_masked_conflict"
    assert by_wo["WO-NULL-HOLD"] == "matched_rpa"
    assert rec.summary["conflicts"]["oqc_rslt_masked_by_api"] == 1
