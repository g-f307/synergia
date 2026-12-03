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


def _resolve_org(
    row: dict[str, Any], org_id_to_code: dict[str, str]
) -> str | None:
    """Resolve normalized external organization code from row or explicit map."""
    for field in (
        "ORGANIZATION_CODE",
        "ORG_CODE",
        "ORG_NAME",
        "external_organization",
        "_ctx_org",
    ):
        val = _text(row.get(field))
        if val:
            return org_id_to_code.get(val, val).upper()
    for field in ("ORGANIZATION_ID", "ORG_ID", "_org_id"):
        val = _text(row.get(field))
        if val:
            return org_id_to_code.get(val, val).upper()
    return None


def reconcile_gmes_channels(
    *,
    rpa_lots: list[dict[str, Any]],
    api_prod_status_rows: list[dict[str, Any]],
    api_pom_wo_rows: list[dict[str, Any]],
    rpa_available: bool,
    api_available: bool,
    org_id_to_code: dict[str, str] | None = None,
) -> ReconciliationResult:
    """Reconcile RPA Total Decision (primary) with GMES API production facts.

    Authority rules (Issue #249):
    - RPA Total Decision is authoritative for OQC lot identity (OQC_LOT_ID), final
      decision (OK/NG/HOLD/TEST/null), Hold/Upload/Rework/Remain lot quantities,
      and ERP Upload.
    - GMES API is authoritative for Workorder-level production facts (FINISH_QTY,
      COMPLETE_QTY, WO_RESULT_QTY, PRODUCTION_PLAN_QTY, WMS/ERP transfer
      quantities) and Workorders without an OQC lot yet.
    - Matching uses composite identity (external_organization, workorder_number)
      so homonymous Workorders in distinct organizations are never conflated.
    - API OQC_RSLT never overrides RPA lot decision; when RPA has a pending/TEST/
      HOLD lot and API reports OQC_RSLT='OK', an explicit
      `oqc_rslt_masked_conflict` is recorded.
    """
    org_map = {
        str(k).strip(): str(v).strip() for k, v in (org_id_to_code or {}).items()
    }
    # Build additional id->code mappings observed directly on RPA rows.
    for lot in rpa_lots:
        rid = _text(lot.get("ORG_ID") or lot.get("ORGANIZATION_ID"))
        rcode = _text(
            lot.get("ORG_CODE")
            or lot.get("ORGANIZATION_CODE")
            or lot.get("ORG_NAME")
            or lot.get("external_organization")
        )
        if rid and rcode:
            org_map.setdefault(rid, rcode)

    rpa_by_key: dict[tuple[str, str], list[dict[str, Any]]] = {}
    missing_org_rpa_lots = 0
    for idx, lot in enumerate(rpa_lots):
        wo = _text(lot.get("workorder_number") or lot.get("WO_NAME"))
        if not wo:
            continue
        org = _resolve_org(lot, org_map)
        if org is None:
            missing_org_rpa_lots += 1
            org = f"UNRESOLVED_RPA_ORG#{idx}"
        rpa_by_key.setdefault((org, wo), []).append(lot)

    ps_by_key: dict[tuple[str, str], list[dict[str, Any]]] = {}
    missing_org_api_rows = 0
    for idx, row in enumerate(api_prod_status_rows):
        wo = _text(row.get("WORK_ORDER_NAME") or row.get("WO_NAME"))
        if not wo:
            continue
        org = _resolve_org(row, org_map)
        if org is None:
            missing_org_api_rows += 1
            org = f"UNRESOLVED_API_PS_ORG#{idx}"
        ps_by_key.setdefault((org, wo), []).append({**row, "_position": idx})

    pw_by_key: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for idx, row in enumerate(api_pom_wo_rows):
        wo = _text(row.get("WORK_ORDER_NAME") or row.get("WO_NAME"))
        if not wo:
            continue
        org = _resolve_org(row, org_map)
        if org is None:
            missing_org_api_rows += 1
            org = f"UNRESOLVED_API_PW_ORG#{idx}"
        pw_by_key.setdefault((org, wo), []).append({**row, "_position": idx})

    all_api_keys = sorted(set(ps_by_key.keys()) | set(pw_by_key.keys()))
    facts: list[ReconciledProductionFact] = []
    matched_keys: set[tuple[str, str]] = set()
    api_only_keys: set[tuple[str, str]] = set()
    masked_conflicts = 0
    test_lots_invisible_in_api = 0
    duplicate_api_wo_conflicts = 0

    def _has_qty_divergence(rows: list[dict[str, Any]], keys: tuple[str, ...]) -> bool:
        if len(rows) <= 1:
            return False
        for key in keys:
            vals = {_qty(r, key) for r in rows if _qty(r, key) is not None}
            if len(vals) > 1:
                return True
        return False

    for org, wo in all_api_keys:
        ps_list = ps_by_key.get((org, wo), [])
        pw_list = pw_by_key.get((org, wo), [])
        ps0 = ps_list[0] if ps_list else {}
        pw0 = pw_list[0] if pw_list else {}
        dup_conflict = _has_qty_divergence(
            ps_list, ("WO_QTY", "FINISH_QTY", "COMPLETE_QTY", "WO_RESULT_QTY")
        ) or _has_qty_divergence(
            pw_list,
            (
                "PRODUCTION_PLAN_QTY",
                "PLAN_QTY",
                "FINISH_QTY",
                "OQC_OK_QTY",
                "OQC_HOLD_QTY",
                "OQC_NG_QTY",
            ),
        )
        if dup_conflict:
            duplicate_api_wo_conflicts += 1
        rpa_wo_lots = (
            [] if org.startswith("UNRESOLVED_") else rpa_by_key.get((org, wo), [])
        )

        oqc_rslt_raw = _text(ps0.get("OQC_RSLT"))
        status = "api_only_no_oqc_lot"
        if rpa_wo_lots:
            matched_keys.add((org, wo))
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
            api_only_keys.add((org, wo))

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
            "duplicate_api_conflict": dup_conflict,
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
                finish_qty=(
                    _qty(pw0, "FINISH_QTY")
                    if _qty(pw0, "FINISH_QTY") is not None
                    else _qty(ps0, "FINISH_QTY")
                ),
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

    rpa_only_keys = sorted(set(rpa_by_key.keys()) - matched_keys)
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
            "distinct_rpa_workorders": len(rpa_by_key),
            "decision_breakdown": decision_counts,
            "rpa_only_workorders": len(rpa_only_keys),
        },
        "api_coverage": {
            "total_api_workorders": len(facts),
            "matched_with_rpa": len(matched_keys),
            "api_only_without_oqc_lot": len(api_only_keys),
        },
        "conflicts": {
            "oqc_rslt_masked_by_api": masked_conflicts,
            "test_lots_null_in_api": test_lots_invisible_in_api,
            "missing_org_rpa_lots": missing_org_rpa_lots,
            "missing_org_api_rows": missing_org_api_rows,
            "duplicate_api_wo_conflicts": duplicate_api_wo_conflicts,
        },
    }
    return ReconciliationResult(facts=facts, summary=summary)
