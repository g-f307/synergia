"""N-FP RPA fallback adapter 1.0.0. Daily buckets are not production indicators."""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from app.nfp_contract import (
    CODE,
    FIELDS,
    SCHEMA,
    NfpError,
    canonical,
)
from app.spreadsheet_reader import SourceColumn
from app.wo_status import AdapterRow

RPA_VERSION = "1.0.0"
RPA_ADAPTER = f"nfp-rpa@{RPA_VERSION}"
SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")
MMDD_PATTERN = re.compile(r"^(0[1-9]|1[0-2])/(0[1-9]|[12][0-9]|3[01])$")
MAX_SOURCES = 200
MAX_RECORDS = 100_000
MAX_BUCKETS = 500_000


def _resolve_single_mmdd(label: str, reference_date: date) -> date:
    if not isinstance(label, str) or not MMDD_PATTERN.fullmatch(label):
        raise NfpError("nfp_invalid_date")
    month, day = int(label[:2]), int(label[3:])
    candidates: list[date] = []
    for year in (reference_date.year - 1, reference_date.year, reference_date.year + 1):
        try:
            candidates.append(date(year, month, day))
        except ValueError:
            continue
    if not candidates:
        raise NfpError("nfp_invalid_date")
    return min(candidates, key=lambda d: (abs((d - reference_date).days), d))


def resolve_mmdd_dates(
    date_columns: list[str], reference_date: date
) -> dict[str, date]:
    if not isinstance(date_columns, list) or not date_columns:
        raise NfpError("nfp_response_contract")
    resolved: dict[str, date] = {}
    for label in date_columns:
        if not isinstance(label, str):
            raise NfpError("nfp_invalid_date")
        if label in resolved:
            raise NfpError("nfp_response_contract")
        resolved[label] = _resolve_single_mmdd(label, reference_date)
    return resolved


def _clean_text(value: Any, *, max_len: int = 128) -> str:
    if not isinstance(value, str):
        raise NfpError("nfp_invalid_value")
    cleaned = value.strip()
    if not cleaned or len(cleaned) > max_len:
        raise NfpError("nfp_invalid_value")
    return cleaned


MAX_QUANTITY_INT_DIGITS = 25
MAX_QUANTITY_FRAC_DIGITS = 12


def _decimal_quantity(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, int | float | str | Decimal):
        raise NfpError("nfp_invalid_quantity")
    raw = str(value).strip()
    if not raw or len(raw) > 64:
        raise NfpError("nfp_invalid_quantity")
    try:
        dec = Decimal(raw)
    except InvalidOperation:
        raise NfpError("nfp_invalid_quantity") from None
    if not dec.is_finite() or dec < 0:
        raise NfpError("nfp_invalid_quantity")
    if dec == 0:
        return "0"
    # Validate effective magnitude and scale from the Decimal digit tuple BEFORE
    # calling format(dec, "f"), preventing huge allocations on inputs like 1e100000000
    # while never rounding values above Python's 28-digit default Decimal precision.
    tup = dec.as_tuple()
    if not isinstance(tup.exponent, int):
        raise NfpError("nfp_invalid_quantity")
    digits = list(tup.digits)
    exp = tup.exponent
    while len(digits) > 1 and digits[-1] == 0:
        digits.pop()
        exp += 1
    int_digits = len(digits) + exp if (len(digits) + exp) > 0 else 1
    frac_digits = -exp if exp < 0 else 0
    if (
        int_digits > MAX_QUANTITY_INT_DIGITS
        or frac_digits > MAX_QUANTITY_FRAC_DIGITS
    ):
        raise NfpError("nfp_invalid_quantity")
    text = format(dec, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
        int_part, _, frac_part = text.partition(".")
    else:
        int_part, frac_part = text, ""
    int_part = int_part.lstrip("0") or "0"
    if int_part == "0" and not frac_part:
        return "0"
    return f"{int_part}.{frac_part}" if frac_part else int_part


def adapt_rpa_batch(document: Any, reference_date: date) -> dict[str, Any]:
    if not isinstance(document, dict):
        raise NfpError("nfp_response_contract")
    if document.get("report") != "Production Plan [R+F]":
        raise NfpError("nfp_response_contract")
    if document.get("day_format") != "MM/DD":
        raise NfpError("nfp_response_contract")
    schema_version = document.get("schema_version")
    if schema_version != RPA_ADAPTER:
        raise NfpError("nfp_contract_version")

    raw_sources = document.get("sources")
    raw_records = document.get("records")
    raw_columns = document.get("date_columns")
    if (
        not isinstance(raw_sources, list)
        or not raw_sources
        or len(raw_sources) > MAX_SOURCES
        or not isinstance(raw_records, list)
        or len(raw_records) > MAX_RECORDS
    ):
        raise NfpError("nfp_response_contract")

    date_map = resolve_mmdd_dates(raw_columns, reference_date)

    sources_by_id: dict[int, dict[str, Any]] = {}
    requested_plants: list[str] = []
    for source in raw_sources:
        if not isinstance(source, dict):
            raise NfpError("nfp_response_contract")
        sid = source.get("id")
        requested = source.get("requested_plant")
        sha = source.get("sha256")
        file_name = source.get("file")
        if (
            type(sid) is not int
            or sid < 1
            or sid in sources_by_id
            or not isinstance(requested, str)
            or not CODE.fullmatch(requested.strip().upper())
            or not isinstance(sha, str)
            or not SHA256_HEX.fullmatch(sha)
            or not isinstance(file_name, str)
            or not file_name.strip()
        ):
            raise NfpError("nfp_response_contract")
        norm_plant = requested.strip().upper()
        sources_by_id[sid] = {
            "id": sid,
            "requested_plant": norm_plant,
            "sha256": sha,
            "file": file_name.strip(),
        }
        if norm_plant not in requested_plants:
            requested_plants.append(norm_plant)

    validation = document.get("validation")
    warnings: list[dict[str, Any]] = []
    if isinstance(validation, dict) and isinstance(validation.get("warnings"), list):
        for item in validation["warnings"]:
            if isinstance(item, dict) and isinstance(item.get("code"), str):
                warnings.append(dict(item))

    grouped: dict[tuple[Any, ...], list[tuple[dict[str, Any], dict[str, Any]]]] = (
        defaultdict(list)
    )
    rejected: list[dict[str, Any]] = []
    total_buckets = 0

    for rec in raw_records:
        if not isinstance(rec, dict):
            raise NfpError("nfp_response_contract")
        sid = rec.get("source_id")
        srow = rec.get("source_row")
        if (
            type(sid) is not int
            or sid not in sources_by_id
            or type(srow) is not int
            or srow < 2
        ):
            raise NfpError("nfp_response_contract")
        plant = _clean_text(rec.get("plant"))
        target_id = _clean_text(rec.get("target_id"))
        quantities = rec.get("quantities_by_day")
        if not isinstance(quantities, dict):
            raise NfpError("nfp_response_contract")

        raw_origins: list[tuple[int, int]] = [(sid, srow)]
        additional = rec.get("additional_sources") or []
        if not isinstance(additional, list):
            raise NfpError("nfp_response_contract")
        for extra in additional:
            if (
                not isinstance(extra, dict)
                or type(extra.get("source_id")) is not int
                or extra["source_id"] not in sources_by_id
                or type(extra.get("source_row")) is not int
                or extra["source_row"] < 2
            ):
                raise NfpError("nfp_response_contract")
            raw_origins.append((extra["source_id"], extra["source_row"]))

        for mmdd, raw_qty in quantities.items():
            if mmdd not in date_map:
                raise NfpError("nfp_invalid_date")
            total_buckets += 1
            if total_buckets > MAX_BUCKETS:
                raise NfpError("nfp_collection_limit")
            bucket_date = date_map[mmdd].isoformat()
            qty_str = _decimal_quantity(raw_qty)
            values: dict[str, Any] = {
                "plant": plant,
                "nfp_target_id": target_id,
                "demand_id": None,
                "workorder_number": None,
                "production_line": None,
                "bucket_date": bucket_date,
                "nfp_daily_quantity": qty_str,
            }
            identity = (plant, target_id, None, None, bucket_date)
            for orig_sid, orig_row in raw_origins:
                src = sources_by_id[orig_sid]
                origin = {
                    "organization": src["requested_plant"],
                    "artifact": src["sha256"],
                    "position": orig_row,
                    "version": RPA_ADAPTER,
                }
                grouped[identity].append((values, origin))

    accepted: list[dict[str, Any]] = []
    duplicates = 0
    for identity in sorted(grouped, key=canonical):
        candidates = grouped[identity]
        origins = sorted((item[1] for item in candidates), key=canonical)
        variants = {canonical(values) for values, _ in candidates}
        if len(variants) != 1:
            rejected.append({"code": "nfp_overlap_conflict", "origins": origins})
            continue
        accepted.append(
            {
                "identity": list(identity),
                "values": candidates[0][0],
                "origins": origins,
            }
        )
        duplicates += len(candidates) - 1

    return {
        "accepted": accepted,
        "rejected": sorted(rejected, key=canonical),
        "duplicates": duplicates,
        "versions": {plant: RPA_ADAPTER for plant in sorted(requested_plants)},
        "requested_plants": sorted(requested_plants),
        "warnings": warnings,
        "source_digests": [sources_by_id[k]["sha256"] for k in sorted(sources_by_id)],
    }


def rpa_pipeline_input(result: dict[str, Any], source_file_id: int) -> dict[str, Any]:
    headers = [
        SourceColumn(key, canonical=field, letter=key, adapter=RPA_ADAPTER)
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
                "reason": "Registro N-FP RPA rejeitado pelo contrato",
            }
        )
        rows.append(row)
    return {
        "file_name": "nfp-rpa.json",
        "source": "N-FP",
        "source_file_id": source_file_id,
        "schema": SCHEMA,
        "tables": [("N-FP RPA", headers, rows)],
        "read_issues": [],
    }
