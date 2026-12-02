"""Unit tests for GERP OQC WIP Check contract and real-time progress parser."""

from datetime import UTC, date, datetime

import pytest

from app.gerp_rpa_contract import (
    VERSION,
    ProgressUpdate,
    parse_progress_line,
    validate,
)
from app.gerp_rpa_repository import compute_next_run_at

DAY = date(2026, 12, 1)
SCOPE = frozenset({"NW1", "NW4"})


def _sample_batch():
    return {
        "schema_version": VERSION,
        "status": "com_holds",
        "filtros": {
            "receipt_date_inicio": DAY.isoformat(),
            "receipt_date_fim": DAY.isoformat(),
            "outgoing_status": "Hold",
        },
        "organizacoes": [
            {
                "organizacao": "NW1",
                "total_registros": 0,
                "sha256_tsv": "0" * 64,
                "hold_conferido": None,
            },
            {
                "organizacao": "NW4",
                "total_registros": 2,
                "sha256_tsv": "a" * 64,
                "hold_conferido": "NW4H1234567",
            },
        ],
        "total_registros": 2,
        "holds": [
            {
                "organizacao": "NW4",
                "dados": {
                    "Hold Group Code": "NW4H1234567",
                    "Status": "Hold",
                    "Model": "OLED55C4",
                },
            },
            {
                "organizacao": "NW4",
                "dados": {
                    "Hold Group Code": "NW4H1234568",
                    "Status": "Hold",
                    "Model": "OLED65C4",
                },
            },
        ],
    }


def test_contract_accepts_valid_com_holds_and_is_order_independent():
    doc_a = _sample_batch()
    doc_b = _sample_batch()
    doc_b["holds"] = list(reversed(doc_b["holds"]))
    doc_b["organizacoes"] = list(reversed(doc_b["organizacoes"]))

    normalized_a, fp_a = validate(doc_a, DAY, DAY, SCOPE)
    normalized_b, fp_b = validate(doc_b, DAY, DAY, SCOPE)

    assert fp_a == fp_b
    assert normalized_a["status"] == "com_holds"
    assert normalized_a["total_registros"] == 2
    assert [u["organizacao"] for u in normalized_a["organizacoes"]] == ["NW1", "NW4"]


def test_contract_rejects_missing_coverage_wrong_period_and_unconfirmed_hold():
    with pytest.raises(ValueError, match="incompleto"):
        validate(_sample_batch(), DAY, DAY, SCOPE | {"NW7"})

    with pytest.raises(ValueError, match="filtros"):
        validate(_sample_batch(), DAY.replace(day=2), DAY, SCOPE)

    broken = _sample_batch()
    broken["holds"][0]["dados"]["Hold Group Code"] = "NW4H9999999"
    with pytest.raises(ValueError, match="ausente"):
        validate(broken, DAY, DAY, SCOPE)


def test_contract_rejects_mixed_or_malformed_hold_group_codes_per_row():
    mixed = _sample_batch()
    mixed["holds"][1]["dados"]["Hold Group Code"] = "NW8H1234568"
    with pytest.raises(ValueError, match="registro GERP inválido"):
        validate(mixed, DAY, DAY, SCOPE)

    malformed = _sample_batch()
    malformed["holds"][1]["dados"]["Hold Group Code"] = "INVALID-CODE"
    with pytest.raises(ValueError, match="registro GERP inválido"):
        validate(malformed, DAY, DAY, SCOPE)

    empty_code = _sample_batch()
    empty_code["holds"][1]["dados"]["Hold Group Code"] = "   "
    with pytest.raises(ValueError, match="registro GERP inválido"):
        validate(empty_code, DAY, DAY, SCOPE)


def test_contract_accepts_sem_holds_and_multi_org_valid_holds():
    empty_doc = {
        "schema_version": VERSION,
        "status": "sem_holds",
        "filtros": {
            "receipt_date_inicio": DAY.isoformat(),
            "receipt_date_fim": DAY.isoformat(),
            "outgoing_status": "Hold",
        },
        "organizacoes": [
            {
                "organizacao": "NW1",
                "total_registros": 0,
                "sha256_tsv": "0" * 64,
                "hold_conferido": None,
            },
            {
                "organizacao": "NW4",
                "total_registros": 0,
                "sha256_tsv": "1" * 64,
                "hold_conferido": None,
            },
        ],
        "total_registros": 0,
        "holds": [],
    }
    normalized_empty, _ = validate(empty_doc, DAY, DAY, SCOPE)
    assert normalized_empty["status"] == "sem_holds"
    assert normalized_empty["total_registros"] == 0


def test_parse_progress_line_accepts_structured_events_and_ignores_noise():
    assert parse_progress_line("SSO confirmado.") is None
    assert parse_progress_line("GERP_PROGRESS not-json") is None
    assert parse_progress_line('GERP_PROGRESS {"stage":"invalid","percent":10}') is None

    parsed = parse_progress_line(
        'GERP_PROGRESS {"stage":"collecting_org","percent":52,'
        '"organization":"NW4","completed_organizations":1,"total_organizations":4}'
    )
    assert parsed == ProgressUpdate(
        stage="collecting_org",
        percent=52,
        organization="NW4",
        completed_organizations=1,
        total_organizations=4,
    )


def test_compute_next_run_at_compares_instants_in_utc_across_dst_repeated_hour():
    # 2026-11-01 01:15 fold=1 in America/New_York is 06:15 UTC.
    # 2026-11-01 01:30 fold=0 in America/New_York is 05:30 UTC (already past).
    now_utc = datetime(2026, 11, 1, 6, 15, tzinfo=UTC)
    next_run = compute_next_run_at("America/New_York", "01:30", now=now_utc)
    assert next_run > now_utc
    assert next_run == datetime(2026, 11, 2, 6, 30, tzinfo=UTC)
