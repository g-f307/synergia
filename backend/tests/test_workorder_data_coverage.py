"""Unit tests for workorder data_coverage derivation (#197)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from app.consolidation import (
    QUANTITY_FIELDS,
    SOURCE_ORDER,
    derive_workorder_data_coverage,
)
from app.queries import (
    ConsolidatedResultResponse,
    WorkorderDataCoverageResponse,
    WorkorderResponse,
)


def _wo(**quantities) -> dict:
    base = {field: 10 for field in QUANTITY_FIELDS}
    base.update(quantities)
    return base


def _prov(*sources: str) -> list[dict]:
    return [{"source": source, "field_name": "workorder_number"} for source in sources]


def test_complete_coverage_requires_all_canonical_sources_and_non_null_quantities():
    coverage = derive_workorder_data_coverage(_wo(), _prov(*SOURCE_ORDER))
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
    coverage = derive_workorder_data_coverage(wo, _prov(*SOURCE_ORDER))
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
    coverage = derive_workorder_data_coverage(wo, _prov("N-FP", "OWM"))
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
    coverage = derive_workorder_data_coverage(wo, _prov(*SOURCE_ORDER))
    assert coverage == {
        "status": "partial",
        "missing_sources": [],
        "quantity_fields_missing": ["retained_quantity"],
    }


def test_all_quantities_present_with_missing_source_reports_partial():
    coverage = derive_workorder_data_coverage(_wo(), _prov("N-FP", "GMES/OQC", "OWM"))
    assert coverage == {
        "status": "partial",
        "missing_sources": ["TMS"],
        "quantity_fields_missing": [],
    }


def test_legacy_without_provenance_is_never_promoted_to_complete():
    coverage = derive_workorder_data_coverage(_wo(), [])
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
    coverage = derive_workorder_data_coverage(wo, [])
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
    coverage = derive_workorder_data_coverage(_wo(), _prov("LEGACY_CUSTOM"))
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
