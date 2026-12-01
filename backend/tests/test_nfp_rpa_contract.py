"""Unit tests for N-FP RPA fallback consolidator and backend contract nfp-rpa@1.0.0."""

from __future__ import annotations

import importlib.util
from datetime import date
from pathlib import Path

import pytest
from openpyxl import Workbook

from app.nfp_contract import NfpError
from app.nfp_rpa_contract import (
    RPA_ADAPTER,
    adapt_rpa_batch,
    resolve_mmdd_dates,
    rpa_pipeline_input,
)

ROOT = Path(__file__).resolve().parents[2]
CONSOLIDATE_PATH = ROOT / "integrations" / "nfp-rpa" / "src" / "consolidate.py"


def _load_consolidate():
    spec = importlib.util.spec_from_file_location(
        "nfp_rpa_consolidate", CONSOLIDATE_PATH
    )
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def _write_xlsx(path: Path, headers: list[str], rows: list[list[object]]) -> Path:
    wb = Workbook()
    sheet = wb.active
    sheet.title = "Production_Plan_R+F"
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    wb.save(path)
    return path


def test_resolve_mmdd_dates_handles_year_boundary_and_leap_day() -> None:
    resolved = resolve_mmdd_dates(
        ["12/30", "12/31", "01/01", "01/02"], date(2026, 12, 31)
    )
    assert resolved == {
        "12/30": date(2026, 12, 30),
        "12/31": date(2026, 12, 31),
        "01/01": date(2027, 1, 1),
        "01/02": date(2027, 1, 2),
    }

    leap = resolve_mmdd_dates(["02/28", "02/29", "03/01"], date(2028, 2, 29))
    assert leap["02/29"] == date(2028, 2, 29)


def test_consolidate_and_adapt_rpa_batch_preserves_provenance_and_warnings(
    tmp_path: Path,
) -> None:
    mod = _load_consolidate()
    f1 = _write_xlsx(
        tmp_path / "Production_Plan_NW1.xlsx",
        ["Plant", "Target ID", "Line", "11/30", "12/01", "Mix Rate"],
        [
            ["NW1", "000101", "L1", 10, 0, 85],
            ["NW1", "000202", "L2", 5, None, 90],
            [
                " ",
                None,
                None,
                '=SUMIFS(D:D,B:B,"",null:null,"<> ")',
                '=SUMIFS(E:E,B:B,"",null:null,"<> ")',
                None,
            ],
        ],
    )
    f2 = _write_xlsx(
        tmp_path / "Production_Plan_NW4.xlsx",
        ["Plant", "Target ID", "11/30", "12/01"],
        [
            ["NW1", "000101", 10, 0],
        ],
    )
    batch = mod.consolidate([f1, f2])
    assert batch["schema_version"] == RPA_ADAPTER
    assert batch["validation"]["status"] == "review_required"
    warning_codes = {w["code"] for w in batch["validation"]["warnings"]}
    assert warning_codes == {
        "requested_plant_absent",
        "subtotal_formula_null_reference",
    }
    assert batch["record_count"] == 2

    reconciled = adapt_rpa_batch(batch, date(2026, 11, 30))
    assert reconciled["requested_plants"] == ["NW1", "NW4"]
    assert len(reconciled["accepted"]) == 3
    assert reconciled["rejected"] == []
    # 000101 on 11/30 and 12/01 repeated across NW1 & NW4
    assert reconciled["duplicates"] == 2
    zero_bucket = next(
        b for b in reconciled["accepted"] if b["values"]["bucket_date"] == "2026-12-01"
    )
    assert zero_bucket["values"]["nfp_daily_quantity"] == "0"
    assert {o["organization"] for o in zero_bucket["origins"]} == {"NW1", "NW4"}

    pipe = rpa_pipeline_input(reconciled, source_file_id=7)
    assert pipe["source"] == "N-FP"
    assert pipe["file_name"] == "nfp-rpa.json"
    assert len(pipe["tables"][0][2]) == 3


def test_consolidate_rejects_conflicting_quantities(tmp_path: Path) -> None:
    mod = _load_consolidate()
    f1 = _write_xlsx(
        tmp_path / "Production_Plan_NW1.xlsx",
        ["Plant", "Target ID", "11/30"],
        [["NW1", "000101", 10]],
    )
    f2 = _write_xlsx(
        tmp_path / "Production_Plan_NW2.xlsx",
        ["Plant", "Target ID", "11/30"],
        [["NW1", "000101", 12]],
    )
    with pytest.raises(ValueError, match="Quantidades conflitantes"):
        mod.consolidate([f1, f2])


def test_adapt_rpa_batch_rejects_invalid_contract_and_negative_quantity() -> None:
    valid_source = {
        "id": 1,
        "file": "Production_Plan_NW1.xlsx",
        "sha256": "a" * 64,
        "requested_plant": "NW1",
    }
    with pytest.raises(NfpError) as exc:
        adapt_rpa_batch(
            {
                "schema_version": "nfp-rpa@9.9.9",
                "report": "Production Plan [R+F]",
                "day_format": "MM/DD",
                "date_columns": ["11/30"],
                "sources": [valid_source],
                "records": [],
            },
            date(2026, 11, 30),
        )
    assert exc.value.code == "nfp_contract_version"

    with pytest.raises(NfpError) as exc2:
        adapt_rpa_batch(
            {
                "schema_version": RPA_ADAPTER,
                "report": "Production Plan [R+F]",
                "day_format": "MM/DD",
                "date_columns": ["11/30"],
                "sources": [valid_source],
                "records": [
                    {
                        "source_id": 1,
                        "source_row": 2,
                        "plant": "NW1",
                        "target_id": "000101",
                        "quantities_by_day": {"11/30": -5},
                    }
                ],
            },
            date(2026, 11, 30),
        )
    assert exc2.value.code == "nfp_invalid_quantity"


def test_decimal_quantity_preserves_precision_above_28_digits() -> None:
    valid_source = {
        "id": 1,
        "file": "Production_Plan_NW1.xlsx",
        "sha256": "a" * 64,
        "requested_plant": "NW1",
    }
    # 37 significant digits (25 integer + 12 fractional): exact fit for numeric(37,12),
    # well above Python's default 28-digit Decimal context precision.
    exact_37 = "1234567890123456789012345.123456789012"
    reconciled = adapt_rpa_batch(
        {
            "schema_version": RPA_ADAPTER,
            "report": "Production Plan [R+F]",
            "day_format": "MM/DD",
            "date_columns": ["11/30"],
            "sources": [valid_source],
            "records": [
                {
                    "source_id": 1,
                    "source_row": 2,
                    "plant": "NW1",
                    "target_id": "000101",
                    "quantities_by_day": {"11/30": exact_37},
                }
            ],
        },
        date(2026, 11, 30),
    )
    assert reconciled["accepted"][0]["values"]["nfp_daily_quantity"] == exact_37

    # Trailing zeros beyond scale 12 on otherwise valid values normalize cleanly.
    reconciled_tz = adapt_rpa_batch(
        {
            "schema_version": RPA_ADAPTER,
            "report": "Production Plan [R+F]",
            "day_format": "MM/DD",
            "date_columns": ["11/30"],
            "sources": [valid_source],
            "records": [
                {
                    "source_id": 1,
                    "source_row": 2,
                    "plant": "NW1",
                    "target_id": "000102",
                    "quantities_by_day": {"11/30": "0.00000000000100000"},
                },
                {
                    "source_id": 1,
                    "source_row": 3,
                    "plant": "NW1",
                    "target_id": "000103",
                    "quantities_by_day": {"11/30": "1000.00000000000000000"},
                },
            ],
        },
        date(2026, 11, 30),
    )
    by_target = {
        item["values"]["nfp_target_id"]: item["values"]["nfp_daily_quantity"]
        for item in reconciled_tz["accepted"]
    }
    assert by_target == {"000102": "0.000000000001", "000103": "1000"}

    # Reject > 25 integer digits, > 12 fractional digits, or extreme exponents
    # BEFORE any string expansion.
    for invalid in (
        "10000000000000000000000000",  # 26 integer digits
        "1.0000000000001",  # 13 fractional digits
        "1e100000000",  # extreme positive exponent
        "1e-100000000",  # extreme negative exponent
        "NaN",
        "Infinity",
        True,
    ):
        with pytest.raises(NfpError) as exc:
            adapt_rpa_batch(
                {
                    "schema_version": RPA_ADAPTER,
                    "report": "Production Plan [R+F]",
                    "day_format": "MM/DD",
                    "date_columns": ["11/30"],
                    "sources": [valid_source],
                    "records": [
                        {
                            "source_id": 1,
                            "source_row": 2,
                            "plant": "NW1",
                            "target_id": "000101",
                            "quantities_by_day": {"11/30": invalid},
                        }
                    ],
                },
                date(2026, 11, 30),
            )
        assert exc.value.code == "nfp_invalid_quantity"


def test_fallback_error_classification_and_worker_config_independence() -> None:
    from app.nfp_rpa_fallback import NfpRpaFallbackConfig, is_fallback_eligible
    from app.nfp_worker import resolve_worker_configs

    cfg = NfpRpaFallbackConfig(
        enabled=True, after_attempts=3, command=("node", "export.cjs")
    )
    for code in (
        "nfp_network",
        "nfp_timeout",
        "nfp_upstream",
        "nfp_rate_limited",
        "nfp_retry_after_exceeded",
        "nfp_attempts_exhausted",
        "nfp_credentials",
        "nfp_disabled",
    ):
        assert is_fallback_eligible(code, 3, cfg) is True
        assert is_fallback_eligible(code, 2, cfg) is False

    # Contract/deterministic errors must never trigger RPA fallback.
    for code in (
        "nfp_response_contract",
        "nfp_discovery_contract",
        "nfp_filter_mismatch",
        "nfp_json",
        "nfp_forbidden",
        "nfp_delegation_revoked",
        "nfp_collection_limit",
    ):
        assert is_fallback_eligible(code, 5, cfg) is False

    # nfp_units_incomplete requires failed unit causes and rejects contract errors.
    assert is_fallback_eligible("nfp_units_incomplete", 3, cfg) is False
    assert (
        is_fallback_eligible(
            "nfp_units_incomplete",
            3,
            cfg,
            unit_error_codes=("nfp_timeout", "nfp_upstream"),
        )
        is True
    )
    assert (
        is_fallback_eligible(
            "nfp_units_incomplete",
            3,
            cfg,
            unit_error_codes=("nfp_timeout", "nfp_response_contract"),
        )
        is False
    )

    # Worker config starts in RPA-only mode even when API is disabled or invalid.
    api_cfg, rpa_cfg = resolve_worker_configs(
        {
            "NFP_ENABLED": "false",
            "NFP_RPA_FALLBACK_ENABLED": "true",
            "NFP_RPA_COMMAND": "node export.cjs --all",
        }
    )
    assert api_cfg.enabled is False
    assert rpa_cfg.enabled is True

    api_cfg2, rpa_cfg2 = resolve_worker_configs(
        {
            "NFP_ENABLED": "true",
            "NFP_BASE_URL": "not-a-valid-url",
            "NFP_RPA_FALLBACK_ENABLED": "true",
            "NFP_RPA_COMMAND": "node export.cjs --all",
        }
    )
    assert api_cfg2.enabled is False
    assert rpa_cfg2.enabled is True


def test_adapt_rpa_batch_rejects_unhashable_dates_and_missing_version() -> None:
    valid_source = {
        "id": 1,
        "file": "Production_Plan_NW1.xlsx",
        "sha256": "a" * 64,
        "requested_plant": "NW1",
    }
    for bad_cols in ([[]], [{}], [123]):
        with pytest.raises(NfpError) as exc:
            adapt_rpa_batch(
                {
                    "schema_version": RPA_ADAPTER,
                    "report": "Production Plan [R+F]",
                    "day_format": "MM/DD",
                    "date_columns": bad_cols,
                    "sources": [valid_source],
                    "records": [],
                },
                date(2026, 11, 30),
            )
        assert exc.value.code == "nfp_invalid_date"

    for bad_version in (None, ""):
        payload = {
            "report": "Production Plan [R+F]",
            "day_format": "MM/DD",
            "date_columns": ["11/30"],
            "sources": [valid_source],
            "records": [],
        }
        if bad_version is not None:
            payload["schema_version"] = bad_version
        with pytest.raises(NfpError) as exc2:
            adapt_rpa_batch(payload, date(2026, 11, 30))
        assert exc2.value.code == "nfp_contract_version"


def test_run_rpa_command_terminates_process_group_on_timeout(tmp_path: Path) -> None:
    import os
    import sys
    import time

    from app.nfp_rpa_fallback import NfpRpaFallbackConfig, run_rpa_command

    pid_file = tmp_path / "child.pid"
    script = (
        "import pathlib, subprocess, sys, time; "
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
        f"pathlib.Path({str(pid_file)!r}).write_text(str(p.pid)); "
        "time.sleep(60)"
    )
    cfg = NfpRpaFallbackConfig(
        enabled=True,
        after_attempts=3,
        command=(sys.executable, "-c", script),
        timeout_seconds=1,
    )
    with pytest.raises(NfpError) as exc:
        run_rpa_command(cfg)
    assert exc.value.code == "nfp_rpa_timeout"

    if pid_file.is_file():
        child_pid = int(pid_file.read_text().strip())

        def _is_alive(pid: int) -> bool:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return False
            status_path = Path(f"/proc/{pid}/status")
            if status_path.is_file():
                for line in status_path.read_text(encoding="utf-8").splitlines():
                    if line.startswith("State:") and "Z" in line:
                        return False
            return True

        for _ in range(20):
            if not _is_alive(child_pid):
                break
            time.sleep(0.05)
        assert not _is_alive(child_pid)
