"""N-FP API adapter 1.0.0. Daily buckets are not production indicators."""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.spreadsheet_reader import SourceColumn
from app.validation import SourceSchema
from app.wo_status import AdapterRow

VERSION = "1.0.0"
ADAPTER = "nfp-api@" + VERSION
CODE = re.compile(r"[A-Z0-9][A-Z0-9._-]{0,63}")
FIELDS = {
    "Plant": "plant",
    "Target ID": "nfp_target_id",
    "Demand ID": "demand_id",
    "W/O": "workorder_number",
    "Model": "model",
    "Suffix": "model_suffix",
    "Model.Suffix": "model_composite",
    "Line": "production_line",
    "Lot Qty": "lot_quantity",
    "W/O Status": "status",
    "Date": "bucket_date",
    "Qty": "nfp_daily_quantity",
    "PST": "nfp_pst",
    "PET": "nfp_pet",
    "Due Date": "nfp_due_date",
    "W/O Complete": "nfp_wo_complete",
    "Result Qty": "nfp_result_quantity",
    "Period Qty": "nfp_period_quantity",
    "OQC Pass": "nfp_oqc_pass",
}
QUANTITIES = {"Qty", "Lot Qty", "W/O Complete", "Result Qty", "Period Qty"}
REQUIRED_COLUMNS = {"Plant", "Target ID", "Demand ID", "W/O", "Line", "Date", "Qty"}
SCHEMA = SourceSchema(("nfp_target_id", "plant", "bucket_date"), {}, allow_empty=True)


class NfpError(ValueError):
    """Only stable codes, never response bodies/URLs/credentials in exceptions."""

    def __init__(self, code: str, *, retryable=False, retry_after=0):
        super().__init__(code)
        self.code, self.retryable, self.retry_after = code, retryable, retry_after


def canonical(value: Any) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def plan_filters(organization: str, day: date) -> dict:
    # Effective defaults observed in the source contract are explicit and hashed.
    return {
        "targetOrgId": organization,
        "fromDate": day.isoformat(),
        "toDate": day.isoformat(),
        "marketCodes": [],
        "lineIds": [],
        "itemTypes": ["F"],
        "itemId": "",
        "poSoTo": "",
        "customer": "",
        "productLineCode": "",
        "productTypes": ["SET"],
        "targetId": "",
        "salesModel": "",
        "dueWeek": "",
        "sort": "DEFAULT",
        "qtyCheck": "Remain",
        "planType": "PST",
        "dateCheck": "PST",
        "updateFlags": [],
        "productType": "",
        "lineSum": True,
        "itemSum": False,
        "shipToSum": False,
        "bucketType": "Daily",
        "mergedCheck": True,
        "modeling": "Current",
    }


def discover_organizations(document: Any) -> list[str]:
    if not isinstance(document, list) or not document or len(document) > 1000:
        raise NfpError("nfp_discovery_contract")
    codes = set()
    for item in document:
        code = item.get("codeValue") if isinstance(item, dict) else None
        if not isinstance(code, str) or not CODE.fullmatch(code.strip().upper()):
            raise NfpError("nfp_discovery_contract")
        codes.add(code.strip().upper())
    return sorted(codes)


def validate_response(document: Any, organization: str, day: date) -> dict:
    keys = {"loadVerInfo", "filters", "columns", "count", "rows"}
    if not isinstance(document, dict) or set(document) != keys:
        raise NfpError("nfp_response_contract")
    rows, columns, filters = (document[k] for k in ("rows", "columns", "filters"))
    version = document["loadVerInfo"]
    if (
        not isinstance(version, dict)
        or not isinstance(version.get("lastPlanVer"), str)
        or not version["lastPlanVer"].strip()
        or len(version["lastPlanVer"]) > 256
        or not isinstance(filters, dict)
        or not isinstance(columns, list)
        or not all(isinstance(x, str) for x in columns)
        or len(columns) != len(set(columns))
        or not REQUIRED_COLUMNS.issubset(columns)
        or not isinstance(rows, list)
        or len(rows) > 100_000
        or type(document["count"]) is not int
        or document["count"] != len(rows)
    ):
        raise NfpError("nfp_response_contract")
    expected = plan_filters(organization, day)
    # Unknown filter keys are contract drift, not implicit broadened scope.
    if set(filters) - set(expected) - {"planDate"}:
        raise NfpError("nfp_filter_contract")
    if any(
        type(filters.get(k)) is not type(v) or filters.get(k) != v
        for k, v in expected.items()
    ):
        raise NfpError("nfp_filter_mismatch")
    plan_date = filters.get("planDate")
    if plan_date not in (None, ""):
        try:
            if (
                not isinstance(plan_date, str)
                or date.fromisoformat(plan_date).isoformat() != plan_date
            ):
                raise ValueError
        except (ValueError, TypeError):
            raise NfpError("nfp_filter_contract") from None
    if version.get("orgId", organization) != organization:
        raise NfpError("nfp_version_scope")
    for row in rows:
        if not isinstance(row, dict) or not REQUIRED_COLUMNS.issubset(row):
            raise NfpError("nfp_response_contract")
        if row["Date"] != day.isoformat():
            raise NfpError("nfp_bucket_outside_period")
        if any(isinstance(row.get(k), dict | list) for k in FIELDS):
            raise NfpError("nfp_response_contract")
    # Capture only the fields needed to replay this adapter; no comments/users.
    metadata = {
        k: version[k]
        for k in (
            "orgId",
            "lastPlanVer",
            "lastVerStartTime",
            "lastVerEndTime",
            "timeZone",
            "oriLastVerStartTime",
            "oriLastVerEndTime",
            "timeKey",
        )
        if k in version and isinstance(version[k], str | int | float | type(None))
    }
    return {
        "contract_version": VERSION,
        "loadVerInfo": metadata,
        "filters": {**expected, "planDate": filters.get("planDate")},
        "columns": [x for x in columns if x in FIELDS],
        "count": len(rows),
        "rows": [{k: row.get(k) for k in FIELDS} for row in rows],
    }


def _quantity(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool) or len(str(value)) > 64:
        raise NfpError("nfp_invalid_quantity")
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise NfpError("nfp_invalid_quantity") from None
    if not number.is_finite() or number < 0 or number > Decimal("1e24"):
        raise NfpError("nfp_invalid_quantity")
    if number.as_tuple().exponent < -12:
        raise NfpError("nfp_invalid_quantity")
    if number == 0:
        return "0"
    text = format(number, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _text(value: Any, *, required=False) -> str | None:
    if value in (None, "") and not required:
        return None
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 256
        or any(ord(c) < 32 for c in value)
    ):
        raise NfpError("nfp_invalid_identifier")
    return value.strip()


def adapt_row(row: dict) -> tuple[tuple, dict]:
    values = {}
    for original, field in FIELDS.items():
        value = row.get(original)
        if original in QUANTITIES:
            values[field] = _quantity(value)
        elif original in {"Date", "PST", "PET", "Due Date"}:
            if value in (None, ""):
                values[field] = None
            else:
                try:
                    # Preserve naive source time; never label it UTC.
                    parsed = datetime.fromisoformat(value)
                    values[field] = (
                        parsed.date().isoformat()
                        if len(value) == 10
                        else parsed.isoformat()
                    )
                except (ValueError, TypeError):
                    raise NfpError("nfp_invalid_date") from None
        elif original == "OQC Pass":
            if not isinstance(value, str | int | float | type(None)) or isinstance(
                value, bool
            ):
                raise NfpError("nfp_invalid_value")
            values[field] = value
        else:
            values[field] = _text(value, required=original in {"Plant", "Target ID"})
    if not values["workorder_number"] and not values["demand_id"]:
        raise NfpError("nfp_missing_relationship")
    identity = tuple(
        values[k]
        for k in (
            "plant",
            "nfp_target_id",
            "demand_id",
            "production_line",
            "bucket_date",
        )
    )
    return identity, values


def reconcile(units: list[tuple[str, str, dict]]) -> dict:
    versions: dict[str, str] = {}
    grouped: dict[tuple, list] = defaultdict(list)
    rejected = []
    for organization, artifact, document in sorted(units, key=lambda u: (u[0], u[1])):
        version = document["loadVerInfo"]["lastPlanVer"]
        if organization in versions and versions[organization] != version:
            raise NfpError("nfp_version_changed")
        versions[organization] = version
        for index, row in enumerate(document["rows"], 1):
            origin = {
                "organization": organization,
                "artifact": artifact,
                "position": index,
                "version": version,
            }
            try:
                identity, values = adapt_row(row)
                grouped[identity].append((values, origin))
            except NfpError as exc:
                rejected.append({"code": exc.code, "origins": [origin]})
    accepted, duplicates = [], 0
    for identity in sorted(grouped, key=canonical):
        candidates = grouped[identity]
        origins = sorted((x[1] for x in candidates), key=canonical)
        # Canonical decimals compare semantically (4, 4.0), without float math.
        variants = {canonical(values) for values, _ in candidates}
        if len(variants) != 1:
            rejected.append({"code": "nfp_overlap_conflict", "origins": origins})
            continue
        accepted.append(
            {"identity": list(identity), "values": candidates[0][0], "origins": origins}
        )
        duplicates += len(candidates) - 1
    return {
        "accepted": accepted,
        "rejected": sorted(rejected, key=canonical),
        "duplicates": duplicates,
        "versions": versions,
    }


def pipeline_input(result: dict, source_file_id: int) -> dict:
    headers = [
        SourceColumn(key, canonical=field, letter=key, adapter=ADAPTER)
        for key, field in FIELDS.items()
    ]
    rows = [
        AdapterRow([item["values"].get(field) for field in FIELDS.values()], index)
        for index, item in enumerate(result["accepted"], 2)
    ]
    for rejected in result["rejected"]:
        row = AdapterRow([None] * len(headers), len(rows) + 2)
        row.adapter_issues.append(
            {
                "severity": "error",
                "code": rejected["code"],
                "reason": "Registro N-FP rejeitado pelo contrato",
            }
        )
        rows.append(row)
    return {
        "file_name": "nfp-api.json",
        "source": "N-FP",
        "source_file_id": source_file_id,
        "schema": SCHEMA,
        "tables": [("N-FP API", headers, rows)],
        "read_issues": [],
    }
