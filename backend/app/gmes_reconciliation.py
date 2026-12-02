"""Field-level reconciliation between RPA Total Decision (primary) and GMES API
(complementary)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.gmes_contract import (
    GMES_RECONCILED_SCHEMA_VERSION,
    digest,
    parse_non_negative_decimal,
)


@dataclass(frozen=True)
class ReconciledProductionFact:
    identity_sha256: str
    external_organization: str
    schedule_group_name: str | None
    wip_line_code: str | None
    workorder_id: str | None
    workorder_number: str
    model_name: str | None
    suffix_name: str | None
    wo_qty: Decimal | None
    plan_qty: Decimal | None
    finish_qty: Decimal | None
    complete_qty: Decimal | None
    wo_result_qty: Decimal | None
    oqc_rslt_raw: str | None
    oqc_ok_qty: Decimal | None
    oqc_hold_qty: Decimal | None
    oqc_ng_qty: Decimal | None
    oqc_rework_qty: Decimal | None
    wms_transfer_qty: Decimal | None
    erp_transfer_qty: Decimal | None
    reconciliation_status: str
    source_values: dict[str, Any]
    origins: list[dict[str, Any]]


@dataclass(frozen=True)
class ReconciliationResult:
    facts: list[ReconciledProductionFact]
    summary: dict[str, Any]


def _text(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s if s else None


def _qty(row: dict[str, Any], *keys: str) -> Decimal | None:
    for key in keys:
        if key in row and row[key] is not None and str(row[key]).strip() != "":
            return parse_non_negative_decimal(row[key], field_name=key)
    return None


def reconcile_gmes_channels(
    *,
    rpa_lots: list[dict[str, Any]],
    api_prod_status_rows: list[dict[str, Any]],
    api_pom_wo_rows: list[dict[str, Any]],
    rpa_available: bool,
    api_available: bool,
) -> ReconciliationResult:
    """Reconcile RPA Total Decision (primary) with GMES API production facts.

    Authority rules (Issue #249):
    - RPA Total Decision is authoritative for OQC lot identity (OQC_LOT_ID), final
    decision
      (OK/NG/HOLD/TEST/null), Hold/Upload/Rework/Remain lot quantities, and ERP Upload.
    - GMES API is authoritative for Workorder-level production facts (FINISH_QTY,
    COMPLETE_QTY,
      WO_RESULT_QTY, PRODUCTION_PLAN_QTY, WMS/ERP transfer quantities) and Workorders
      without
      an OQC lot yet.
    - API OQC_RSLT never overrides RPA lot decision when RPA is pending/TEST/HOLD
      lot and API reports OQC_RSLT='OK', an explicit `oqc_rslt_masked_conflict` is
      recorded.
    """
    rpa_by_wo: dict[str, list[dict[str, Any]]] = {}
    for lot in rpa_lots:
        wo = _text(lot.get("workorder_number") or lot.get("WO_NAME"))
        if wo:
            rpa_by_wo.setdefault(wo, []).append(lot)

    ps_by_key: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for idx, row in enumerate(api_prod_status_rows):
        wo = _text(row.get("WORK_ORDER_NAME") or row.get("WO_NAME"))
        org = (
            _text(
                row.get("ORGANIZATION_CODE")
                or row.get("ORGANIZATION_ID")
                or row.get("_org_id")
            )
            or "UNKNOWN"
        )
        if not wo:
            continue
        ps_by_key.setdefault((org, wo), []).append({**row, "_position": idx})

    pw_by_key: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for idx, row in enumerate(api_pom_wo_rows):
        wo = _text(row.get("WORK_ORDER_NAME") or row.get("WO_NAME"))
        org = (
            _text(
                row.get("ORGANIZATION_CODE")
                or row.get("ORGANIZATION_ID")
                or row.get("_org_id")
            )
            or "UNKNOWN"
        )
        if not wo:
            continue
        pw_by_key.setdefault((org, wo), []).append({**row, "_position": idx})

    all_api_keys = sorted(set(ps_by_key.keys()) | set(pw_by_key.keys()))
    facts: list[ReconciledProductionFact] = []
    matched_wos: set[str] = set()
    api_only_wos: set[str] = set()
    masked_conflicts = 0
    test_lots_invisible_in_api = 0

    for org, wo in all_api_keys:
        ps_list = ps_by_key.get((org, wo), [])
        pw_list = pw_by_key.get((org, wo), [])
        ps0 = ps_list[0] if ps_list else {}
        pw0 = pw_list[0] if pw_list else {}
        rpa_wo_lots = rpa_by_wo.get(wo, [])

        oqc_rslt_raw = _text(ps0.get("OQC_RSLT"))
        status = "api_only_no_oqc_lot"
        if rpa_wo_lots:
            matched_wos.add(wo)
            status = "matched_rpa"
            has_unapproved_or_hold = any(
                (
                    _text(
                        lot.get("total_decision_result")
                        or lot.get("TOTAL_DECISION_RESULT")
                    )
                    or ""
                ).upper()
                not in {"OK", "APPROVED"}
                or (_qty(lot, "hold_qty", "HOLD_QTY") or Decimal(0)) > 0
                for lot in rpa_wo_lots
            )
            has_test = any(
                (
                    _text(
                        lot.get("total_decision_result")
                        or lot.get("TOTAL_DECISION_RESULT")
                    )
                    or ""
                ).upper()
                == "TEST"
                for lot in rpa_wo_lots
            )
            if has_test and oqc_rslt_raw is None:
                test_lots_invisible_in_api += 1
            if has_unapproved_or_hold and (oqc_rslt_raw or "").upper() == "OK":
                status = "oqc_rslt_masked_conflict"
                masked_conflicts += 1
        else:
            api_only_wos.add(wo)

        origins: list[dict[str, Any]] = []
        if ps0:
            origins.append(
                {
                    "channel": "api",
                    "route": "production-status-by-line-select",
                    "organization": org,
                    "position": ps0.get("_position", 0),
                }
            )
        if pw0:
            origins.append(
                {
                    "channel": "api",
                    "route": "pom-workorder-result-view",
                    "organization": org,
                    "position": pw0.get("_position", 0),
                }
            )

        source_values = {
            "external_organization": org,
            "workorder_number": wo,
            "workorder_id": _text(ps0.get("WORK_ORDER_ID")),
            "oqc_rslt_raw": oqc_rslt_raw,
            "rpa_lot_count": len(rpa_wo_lots),
            "reconciliation_status": status,
        }
        identity = digest({"org": org, "workorder_number": wo})

        facts.append(
            ReconciledProductionFact(
                identity_sha256=identity,
                external_organization=org,
                schedule_group_name=_text(
                    ps0.get("SCHEDULE_GROUP_NAME")
                    or pw0.get("SCHEDULE_GROUP_ABBR_NAME")
                ),
                wip_line_code=_text(
                    ps0.get("WIP_LINE_CODE") or pw0.get("WIP_LINE_CODE")
                ),
                workorder_id=_text(ps0.get("WORK_ORDER_ID")),
                workorder_number=wo,
                model_name=_text(
                    ps0.get("MODEL_NAME") or pw0.get("PRODUCT_SPECIFICATION_ID")
                ),
                suffix_name=_text(ps0.get("SUFFIX_NAME")),
                wo_qty=_qty(ps0, "WO_QTY"),
                plan_qty=_qty(pw0, "PRODUCTION_PLAN_QTY", "PLAN_QTY"),
                finish_qty=_qty(pw0, "FINISH_QTY") or _qty(ps0, "FINISH_QTY"),
                complete_qty=_qty(ps0, "COMPLETE_QTY"),
                wo_result_qty=_qty(ps0, "WO_RESULT_QTY"),
                oqc_rslt_raw=oqc_rslt_raw,
                oqc_ok_qty=_qty(pw0, "OQC_OK_QTY"),
                oqc_hold_qty=_qty(pw0, "OQC_HOLD_QTY"),
                oqc_ng_qty=_qty(pw0, "OQC_NG_QTY"),
                oqc_rework_qty=_qty(pw0, "OQC_REWORK_QTY"),
                wms_transfer_qty=_qty(pw0, "WMS_TRANSFER_QTY"),
                erp_transfer_qty=_qty(pw0, "ERP_TRANSFER_QTY"),
                reconciliation_status=status,
                source_values=source_values,
                origins=origins,
            )
        )

    rpa_only_wos = sorted(set(rpa_by_wo.keys()) - matched_wos)
    decision_counts: dict[str, int] = {}
    for lot in rpa_lots:
        raw_res = (
            _text(lot.get("total_decision_result") or lot.get("TOTAL_DECISION_RESULT"))
            or "UNDECIDED"
        )
        decision_counts[raw_res] = decision_counts.get(raw_res, 0) + 1

    summary = {
        "schema_version": GMES_RECONCILED_SCHEMA_VERSION,
        "primary_channel": "rpa",
        "complementary_channel": "api",
        "technical_coverage": {
            "rpa_available": rpa_available,
            "api_available": api_available,
            "hybrid_complete": bool(rpa_available and api_available),
        },
        "oqc_coverage": {
            "total_rpa_lots": len(rpa_lots),
            "distinct_rpa_workorders": len(rpa_by_wo),
            "decision_breakdown": decision_counts,
            "rpa_only_workorders": len(rpa_only_wos),
        },
        "api_coverage": {
            "total_api_workorders": len(facts),
            "matched_with_rpa": len(matched_wos),
            "api_only_without_oqc_lot": len(api_only_wos),
        },
        "conflicts": {
            "oqc_rslt_masked_by_api": masked_conflicts,
            "test_lots_null_in_api": test_lots_invisible_in_api,
        },
    }
    return ReconciliationResult(facts=facts, summary=summary)
