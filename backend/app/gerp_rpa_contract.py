"""Versioned, order-independent GERP OQC WIP Check publication contract."""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from typing import Any

VERSION = "gerp-wip-rpa@1.0.0"
DEFAULT_RESPONSIBILITIES = ("NW1", "NW4", "NW7", "NW8")
CODE = re.compile(r"NW[0-9]+")
SHA256 = re.compile(r"[0-9a-f]{64}")
MAX_BYTES = 16 * 1024 * 1024
PROGRESS_PREFIX = "GERP_PROGRESS "
VALID_STAGES = frozenset(
    {
        "queued",
        "starting",
        "sso",
        "jnlp",
        "forms_open",
        "discovering_orgs",
        "collecting_org",
        "org_exported",
        "validating",
        "publishing",
        "completed",
        "failed",
        "cancelled",
    }
)


@dataclass(frozen=True)
class ProgressUpdate:
    stage: str
    percent: int
    organization: str | None = None
    completed_organizations: int | None = None
    total_organizations: int | None = None


def normalize_header(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper())


def is_valid_hold_group_code(org: str, value: str) -> bool:
    return bool(re.fullmatch(rf"{re.escape(org)}H[0-9]{{7,12}}", value))


def canonical(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()


def parse_progress_line(line: str) -> ProgressUpdate | None:
    """Parse a structured GERP_PROGRESS line emitted by web.cjs/desktop.py."""
    text = line.strip()
    if not text.startswith(PROGRESS_PREFIX):
        return None
    try:
        payload = json.loads(text[len(PROGRESS_PREFIX) :])
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    stage = payload.get("stage")
    percent = payload.get("percent")
    if (
        not isinstance(stage, str)
        or stage not in VALID_STAGES
        or type(percent) is not int
        or not 0 <= percent <= 100
    ):
        return None
    organization = payload.get("organization")
    if organization is not None and (
        not isinstance(organization, str) or not CODE.fullmatch(organization)
    ):
        organization = None
    completed = payload.get("completed_organizations")
    if completed is not None and (type(completed) is not int or completed < 0):
        completed = None
    total = payload.get("total_organizations")
    if total is not None and (type(total) is not int or total < 0):
        total = None
    return ProgressUpdate(
        stage=stage,
        percent=percent,
        organization=organization,
        completed_organizations=completed,
        total_organizations=total,
    )


def validate(
    document: Any, start: date, end: date, expected: frozenset[str]
) -> tuple[dict[str, Any], str]:
    filters = {
        "receipt_date_inicio": start.isoformat(),
        "receipt_date_fim": end.isoformat(),
        "outgoing_status": "Hold",
    }
    if not isinstance(document, dict) or document.get("schema_version") != VERSION:
        raise ValueError("contrato GERP inválido")
    if document.get("filtros") != filters:
        raise ValueError("filtros GERP divergentes")
    summaries, holds = document.get("organizacoes"), document.get("holds")
    if not isinstance(summaries, list) or not isinstance(holds, list):
        raise ValueError("lote GERP inválido")
    by_org: dict[str, dict[str, Any]] = {}
    for unit in summaries:
        if not isinstance(unit, dict):
            raise ValueError("unidade GERP inválida")
        org = unit.get("organizacao")
        count = unit.get("total_registros")
        checksum = unit.get("sha256_tsv")
        group = unit.get("hold_conferido")
        if (
            not isinstance(org, str)
            or org not in expected
            or org in by_org
            or type(count) is not int
            or count < 0
            or not isinstance(checksum, str)
            or not SHA256.fullmatch(checksum)
            or (count == 0 and group is not None)
            or (
                count > 0
                and (
                    not isinstance(group, str)
                    or not is_valid_hold_group_code(org, group)
                )
            )
        ):
            raise ValueError("cobertura ou proveniência GERP inválida")
        by_org[org] = unit
    if set(by_org) != expected or not expected:
        raise ValueError("lote GERP incompleto")

    counts: Counter[str] = Counter()
    observed: set[str] = set()
    normalized: list[dict[str, Any]] = []
    headers: frozenset[str] | None = None
    for hold in holds:
        if not isinstance(hold, dict) or not isinstance(hold.get("organizacao"), str):
            raise ValueError("registro GERP inválido")
        org, values = hold["organizacao"], hold.get("dados")
        if org not in by_org or not isinstance(values, dict):
            raise ValueError("registro fora do escopo GERP")
        if not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in values.items()
        ):
            raise ValueError("campos GERP inválidos")
        fields = {normalize_header(key): value for key, value in values.items()}
        hold_group_code = normalize_header(fields.get("HOLDGROUPCODE", ""))
        if (
            not all(fields)
            or len(fields) != len(values)
            or normalize_header(fields.get("STATUS", "")) != "HOLD"
            or not is_valid_hold_group_code(org, hold_group_code)
        ):
            raise ValueError("registro GERP inválido")
        expected_headers = frozenset(fields)
        if headers is not None and headers != expected_headers:
            raise ValueError("cabeçalhos GERP divergentes")
        headers = expected_headers
        if hold_group_code == by_org[org]["hold_conferido"]:
            observed.add(org)
        counts[org] += 1
        normalized.append({"organizacao": org, "dados": fields})
    if any(unit["total_registros"] != counts[org] for org, unit in by_org.items()):
        raise ValueError("contagens GERP divergentes")
    if set(counts) != observed:
        raise ValueError("código de hold observado na tela ausente no TSV")
    expected_status = "com_holds" if holds else "sem_holds"
    if (
        document.get("status") != expected_status
        or type(document.get("total_registros")) is not int
        or document["total_registros"] != len(holds)
    ):
        raise ValueError("total ou status GERP divergente")
    canonical_rows = sorted(normalized, key=canonical)
    fingerprint = sha256(
        canonical(
            {
                "version": VERSION,
                "filters": filters,
                "organizations": sorted(expected),
                "holds": canonical_rows,
            }
        )
    ).hexdigest()
    return {
        "schema_version": VERSION,
        "status": expected_status,
        "filtros": filters,
        "organizacoes": [by_org[org] for org in sorted(by_org)],
        "total_registros": len(holds),
        "holds": canonical_rows,
    }, fingerprint
