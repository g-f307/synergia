"""Unit tests for workorder data_coverage derivation (#197)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.consolidation import (
    QUANTITY_FIELDS,
    SOURCE_ORDER,
    derive_workorder_data_coverage,
    resolve_expected_sources,
)
from app.execution import PIPELINE_VERSION
from app.queries import (
    ConsolidatedResultResponse,
    WorkorderDataCoverageResponse,
    WorkorderResponse,
)


def _wo(**quantities) -> dict:
    base = {field: 10 for field in QUANTITY_FIELDS}
    base.update(quantities)
    return base


def _full_prov(workorder: dict, *sources: str) -> list[dict]:
    rows = [{"source": source, "field_name": "workorder_number"} for source in sources]
    if sources:
        primary = sources[0]
        for field in QUANTITY_FIELDS:
            if workorder.get(field) is not None:
                rows.append({"source": primary, "field_name": field})
    return rows


def test_resolve_expected_sources_handles_known_and_unknown_contracts():
    assert resolve_expected_sources(PIPELINE_VERSION) == SOURCE_ORDER
    assert resolve_expected_sources(" 1.0.0 ") == SOURCE_ORDER
    assert resolve_expected_sources("0.9.0") is None
    assert resolve_expected_sources("2.0.0") is None
    assert resolve_expected_sources("") is None
    assert resolve_expected_sources(None) is None


def test_complete_coverage_requires_all_canonical_sources_and_non_null_quantities():
    wo = _wo()
    coverage = derive_workorder_data_coverage(
        wo, _full_prov(wo, *SOURCE_ORDER), pipeline_version=PIPELINE_VERSION
    )
    assert coverage == {
        "status": "complete",
        "missing_sources": [],
        "quantity_fields_missing": [],
    }


def test_zero_quantities_are_informed_values_not_missing():
    wo = _wo(
        planned_quantity=10,
        produced_quantity=0,
        received_quantity=0,
        released_quantity=0,
        pending_quantity=0,
        retained_quantity=0,
    )
    coverage = derive_workorder_data_coverage(
        wo, _full_prov(wo, *SOURCE_ORDER), pipeline_version=PIPELINE_VERSION
    )
    assert coverage == {
        "status": "complete",
        "missing_sources": [],
        "quantity_fields_missing": [],
    }


def test_derived_pending_and_retained_quantities_accept_input_provenance():
    wo = _wo(pending_quantity=2, retained_quantity=1)
    provenance = [
        *[
            {"source": source, "field_name": "workorder_number"}
            for source in SOURCE_ORDER
        ],
        {"source": "N-FP", "field_name": "planned_quantity"},
        {"source": "GMES/OQC", "field_name": "produced_quantity"},
        {"source": "OWM", "field_name": "received_quantity"},
        {"source": "OWM", "field_name": "released_quantity"},
        {"source": "TMS", "field_name": "serial_number"},
    ]
    coverage = derive_workorder_data_coverage(
        wo, provenance, pipeline_version=PIPELINE_VERSION
    )
    assert coverage == {
        "status": "complete",
        "missing_sources": [],
        "quantity_fields_missing": [],
    }


@pytest.mark.parametrize("link_field", ["serial_number", "lot_number", "demand_id"])
def test_source_linked_by_serial_lot_or_demand_is_recognized_as_complete(link_field):
    wo = _wo()
    provenance = [
        {"source": "N-FP", "field_name": "workorder_number"},
        {"source": "GMES/OQC", "field_name": "workorder_number"},
        {"source": "OWM", "field_name": "workorder_number"},
        {"source": "TMS", "field_name": link_field},
        {"source": "N-FP", "field_name": "planned_quantity"},
        {"source": "GMES/OQC", "field_name": "produced_quantity"},
        {"source": "OWM", "field_name": "received_quantity"},
        {"source": "OWM", "field_name": "released_quantity"},
        {"source": "OWM", "field_name": "pending_quantity"},
        {"source": "TMS", "field_name": "retained_quantity"},
    ]
    coverage = derive_workorder_data_coverage(
        wo, provenance, pipeline_version=PIPELINE_VERSION
    )
    assert coverage == {
        "status": "complete",
        "missing_sources": [],
        "quantity_fields_missing": [],
    }


def test_two_of_six_quantities_and_missing_sources_report_partial_coverage():
    wo = _wo(
        planned_quantity=10,
        produced_quantity=None,
        received_quantity=8,
        released_quantity=None,
        pending_quantity=None,
        retained_quantity=None,
    )
    coverage = derive_workorder_data_coverage(
        wo, _full_prov(wo, "N-FP", "OWM"), pipeline_version=PIPELINE_VERSION
    )
    assert coverage == {
        "status": "partial",
        "missing_sources": ["GMES/OQC", "TMS"],
        "quantity_fields_missing": [
            "produced_quantity",
            "released_quantity",
            "pending_quantity",
            "retained_quantity",
        ],
    }


def test_all_sources_with_null_quantity_reports_partial_no_missing_sources():
    wo = _wo(retained_quantity=None)
    coverage = derive_workorder_data_coverage(
        wo, _full_prov(wo, *SOURCE_ORDER), pipeline_version=PIPELINE_VERSION
    )
    assert coverage == {
        "status": "partial",
        "missing_sources": [],
        "quantity_fields_missing": ["retained_quantity"],
    }


def test_all_quantities_present_with_missing_source_reports_partial():
    wo = _wo()
    coverage = derive_workorder_data_coverage(
        wo, _full_prov(wo, "N-FP", "GMES/OQC", "OWM"), pipeline_version=PIPELINE_VERSION
    )
    assert coverage == {
        "status": "partial",
        "missing_sources": ["TMS"],
        "quantity_fields_missing": [],
    }


@pytest.mark.parametrize("version", [None, "", "0.9.0", "2.0.0", "legacy"])
def test_unknown_pipeline_version_returns_unknown_even_with_full_provenance(version):
    wo = _wo()
    coverage = derive_workorder_data_coverage(
        wo, _full_prov(wo, *SOURCE_ORDER), pipeline_version=version
    )
    assert coverage == {
        "status": "unknown",
        "missing_sources": [],
        "quantity_fields_missing": [],
    }


def test_single_workorder_number_provenance_with_quantities_returns_unknown():
    wo = _wo(
        planned_quantity=10,
        produced_quantity=None,
        received_quantity=8,
        released_quantity=None,
        pending_quantity=None,
        retained_quantity=None,
    )
    coverage = derive_workorder_data_coverage(
        wo,
        [{"source": "N-FP", "field_name": "workorder_number"}],
        pipeline_version=PIPELINE_VERSION,
    )
    assert coverage == {
        "status": "unknown",
        "missing_sources": [],
        "quantity_fields_missing": [
            "produced_quantity",
            "released_quantity",
            "pending_quantity",
            "retained_quantity",
        ],
    }


def test_single_quantity_provenance_without_workorder_number_returns_unknown():
    wo = _wo(
        planned_quantity=10,
        produced_quantity=None,
        received_quantity=None,
        released_quantity=None,
        pending_quantity=None,
        retained_quantity=None,
    )
    coverage = derive_workorder_data_coverage(
        wo,
        [{"source": "N-FP", "field_name": "planned_quantity"}],
        pipeline_version=PIPELINE_VERSION,
    )
    assert coverage == {
        "status": "unknown",
        "missing_sources": [],
        "quantity_fields_missing": [
            "produced_quantity",
            "received_quantity",
            "released_quantity",
            "pending_quantity",
            "retained_quantity",
        ],
    }


def test_source_without_workorder_number_provenance_returns_unknown():
    wo = _wo(
        planned_quantity=10,
        produced_quantity=None,
        received_quantity=8,
        released_quantity=None,
        pending_quantity=None,
        retained_quantity=None,
    )
    coverage = derive_workorder_data_coverage(
        wo,
        [
            {"source": "N-FP", "field_name": "workorder_number"},
            {"source": "N-FP", "field_name": "planned_quantity"},
            {"source": "OWM", "field_name": "received_quantity"},
        ],
        pipeline_version=PIPELINE_VERSION,
    )
    assert coverage == {
        "status": "unknown",
        "missing_sources": [],
        "quantity_fields_missing": [
            "produced_quantity",
            "released_quantity",
            "pending_quantity",
            "retained_quantity",
        ],
    }


def test_legacy_without_provenance_is_never_promoted_to_complete():
    coverage = derive_workorder_data_coverage(
        _wo(), [], pipeline_version=PIPELINE_VERSION
    )
    assert coverage == {
        "status": "unknown",
        "missing_sources": [],
        "quantity_fields_missing": [],
    }


def test_legacy_without_provenance_and_null_quantities_does_not_infer_missing_sources():
    wo = _wo(
        planned_quantity=12,
        produced_quantity=None,
        received_quantity=10,
        released_quantity=None,
        pending_quantity=None,
        retained_quantity=None,
    )
    coverage = derive_workorder_data_coverage(
        wo, [], pipeline_version=PIPELINE_VERSION
    )
    assert coverage == {
        "status": "unknown",
        "missing_sources": [],
        "quantity_fields_missing": [
            "produced_quantity",
            "released_quantity",
            "pending_quantity",
            "retained_quantity",
        ],
    }


def test_unknown_provenance_source_names_do_not_trigger_false_complete_or_missing():
    wo = _wo()
    coverage = derive_workorder_data_coverage(
        wo, _full_prov(wo, "LEGACY_CUSTOM"), pipeline_version=PIPELINE_VERSION
    )
    assert coverage == {
        "status": "unknown",
        "missing_sources": [],
        "quantity_fields_missing": [],
    }


def test_response_models_accept_additive_data_coverage():
    cov = WorkorderDataCoverageResponse(
        status="partial",
        missing_sources=["TMS"],
        quantity_fields_missing=["retained_quantity"],
    )
    wo = WorkorderResponse(
        execution_id="exec-197",
        organization_id=uuid4(),
        snapshot_id=1,
        workorder_number="WO-197",
        processing_status="consolidated",
        data_coverage=cov,
        planned_quantity=10,
        produced_quantity=10,
        received_quantity=10,
        released_quantity=10,
        pending_quantity=0,
        retained_quantity=None,
        partially_released=False,
        lots=[],
        serials=[],
        updated_at=datetime.now(UTC),
    )
    consolidated = ConsolidatedResultResponse(
        workorder=wo,
        data_coverage=cov,
        holds=[],
        oqc_decisions=[],
        pending_items=[],
    )
    assert consolidated.workorder.processing_status == "consolidated"
    assert consolidated.data_coverage.status == "partial"
    assert consolidated.workorder.data_coverage == consolidated.data_coverage
