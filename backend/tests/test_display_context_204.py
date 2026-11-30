"""Unit tests for Issue #204 display context and safe report download filenames."""
# ruff: noqa: E501

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID

from app.display_context import (
    build_duplicate_origin_context,
    build_execution_display_context,
    content_disposition_attachment,
    safe_report_download_filename,
    sanitize_display_filename,
)


def test_sanitize_display_filename_strips_paths_controls_and_rejects_raw_hashes() -> (
    None
):
    assert sanitize_display_filename("n-fp_lote_01.csv") == "n-fp_lote_01.csv"
    assert (
        sanitize_display_filename("relatório_produção_2026.xlsx")
        == "relatório_produção_2026.xlsx"
    )
    assert sanitize_display_filename("../../secret/dir/planilha.csv") == "planilha.csv"
    assert sanitize_display_filename(r"C:\private\uploads\dados.xlsx") == "dados.xlsx"
    assert sanitize_display_filename("bad\r\nheader\x00.csv") == "badheader.csv"
    # Raw 48/64-char hex internal storage names must never be exposed as display names
    assert sanitize_display_filename("a" * 48 + ".csv") is None
    assert sanitize_display_filename("0" * 64) is None
    assert sanitize_display_filename("") is None
    assert sanitize_display_filename("   ") is None
    assert sanitize_display_filename(None) is None
    long_name = "relatorio_" + "x" * 240 + ".csv"
    sanitized = sanitize_display_filename(long_name)
    assert sanitized is not None and len(sanitized) == 180


def test_build_execution_display_context_single_multiple_zero_and_unauthorized() -> (
    None
):
    ts = datetime(2026, 11, 29, 15, 0, 0, tzinfo=UTC)

    single = build_execution_display_context(
        source="N-FP",
        single_file_name="n-fp_2026.csv",
        file_count=1,
        started_at=ts,
    )
    assert single.source_code == "N-FP"
    assert single.source_name == "N-FP"
    assert single.file_name == "n-fp_2026.csv"
    assert single.file_count == 1
    assert single.started_at == ts

    multiple = build_execution_display_context(
        source="OWM",
        single_file_name="first.csv",
        file_count=3,
        started_at=ts,
    )
    assert multiple.file_count == 3
    assert multiple.file_name is None

    empty = build_execution_display_context(
        source=None,
        single_file_name=None,
        file_count=0,
        started_at=ts,
    )
    assert empty.source_code is None
    assert empty.file_name is None
    assert empty.file_count == 0

    restricted = build_execution_display_context(
        source="N-FP",
        single_file_name="secret.csv",
        file_count=1,
        started_at=ts,
        include_file_name=False,
    )
    assert restricted.file_name is None


def test_build_duplicate_origin_context_preserves_active_actor_or_none() -> None:
    ts = datetime(2026, 11, 29, 12, 30, 0, tzinfo=UTC)
    ctx = build_duplicate_origin_context(
        execution_id="exec-1",
        started_at=ts,
        submitted_by_display_name="Ana Operadora",
        status="completed_with_errors",
    )
    assert ctx.submitted_by_display_name == "Ana Operadora"
    assert ctx.outcome == "partial"

    missing = build_duplicate_origin_context(
        execution_id="exec-2",
        started_at=ts,
        submitted_by_display_name="   ",
        status="completed",
    )
    assert missing.submitted_by_display_name is None
    assert missing.outcome == "completed"


def test_safe_report_download_filename_and_crlf_protection() -> None:
    manaus = timezone(timedelta(hours=-4))
    ref = datetime(2026, 11, 29, 10, 15, 30, tzinfo=manaus)  # 14:15:30 UTC
    report_a = UUID("12345678-abcd-4000-8000-000000000001")
    report_b = UUID("99999999-abcd-4000-8000-000000000002")

    name_wo = safe_report_download_filename(
        "workorder_consolidated", ref, 2, report_a, "csv"
    )
    name_oqc = safe_report_download_filename("oqc_summary", ref, 1, report_b, "json")

    assert name_wo == "consolidado-workorders-20261129-141530-v2-12345678.csv"
    assert name_oqc == "sumario-oqc-20261129-141530-v1-99999999.json"
    assert re.fullmatch(r"[a-zA-Z0-9._-]+", name_wo)
    assert re.fullmatch(r"[a-zA-Z0-9._-]+", name_oqc)
    assert name_wo != name_oqc

    # CRLF and quote injection attempts are neutralized
    header = content_disposition_attachment('bad"\r\nX-Injected: yes; evil.csv')
    assert "\r" not in header
    assert "\n" not in header
    assert header.startswith('attachment; filename="')
    assert header.endswith('"')
    inner = header.removeprefix('attachment; filename="').removesuffix('"')
    assert re.fullmatch(r"[a-zA-Z0-9._-]+", inner)
