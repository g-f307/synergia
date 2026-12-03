"""Versioned contracts, error catalog, and helpers for GMES/OQC integration."""

from __future__ import annotations

import calendar
import hashlib
import json
import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

GMES_CONTRACT_VERSION = "1.0.0"
GMES_RPA_SCHEMA_VERSION = "gmes-rpa@1.0.0"
GMES_API_SCHEMA_VERSION = "gmes-api@1.0.0"
GMES_RECONCILED_SCHEMA_VERSION = "gmes-reconciled@1.0.0"

MAX_API_PARTITION_DAYS = 7
MAX_NUMERIC_INTEGER_DIGITS = 25
MAX_NUMERIC_FRACTION_DIGITS = 12
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
EXT_ORG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

ERROR_MESSAGES: dict[str, str] = {
    "gmes_disabled": "Integração GMES/OQC desabilitada nesta implantação.",
    "gmes_rpa_disabled": "Coletor RPA GMES/OQC desabilitado nesta implantação.",
    "gmes_api_disabled": "Cliente API GMES desabilitado nesta implantação.",
    "gmes_configuration": "Configuração da integração GMES/OQC inválida ou incompleta.",
    "gmes_rpa_configuration": "Configuração do coletor RPA GMES/OQC inválida.",
    "gmes_credentials": "Credenciais GMES/OQC ausentes, expiradas ou recusadas.",
    "gmes_forbidden": "Acesso negado pela origem corporativa GMES/OQC.",
    "gmes_network": "Falha de conectividade ao acessar a origem GMES/OQC.",
    "gmes_timeout": "Tempo limite excedido na comunicação com o GMES/OQC.",
    "gmes_upstream": "A origem GMES/OQC retornou erro temporário de serviço.",
    "gmes_rate_limited": "Limite de requisições excedido na origem GMES/OQC.",
    "gmes_retry_after_exceeded": "Intervalo Retry-After acima do limite permitido.",
    "gmes_response_contract": (
        "Resposta ou manifesto GMES/OQC incompatível com o contrato."
    ),
    "gmes_response_too_large": (
        "Resposta da API GMES excedeu o orçamento de tamanho ou linhas."
    ),
    "gmes_catalog_empty": "Catálogo de organizações/grupos GMES retornou vazio.",
    "gmes_rpa_failed": "Falha durante a coleta RPA da Total Decision.",
    "gmes_rpa_timeout": "Tempo limite excedido na execução do coletor RPA GMES/OQC.",
    "gmes_rpa_invalid_xlsx": (
        "Arquivo XLSX exportado pelo RPA é inválido ou incompatível."
    ),
    "gmes_rpa_count_mismatch": (
        "Contagem de registros da grade divergiu do arquivo exportado."
    ),
    "gmes_awaiting_authentication": (
        "Sessão do portal GMES/OQC exige reautenticação ou desafio."
    ),
    "gmes_idempotency_conflict": (
        "Chave de idempotência já usada com parâmetros diferentes."
    ),
    "gmes_delegation_revoked": (
        "Delegação ou permissão do gestor revogada ou organização inativa."
    ),
    "gmes_not_found": "Coleta ou sincronização GMES/OQC não encontrada.",
    "gmes_replay_not_supported": "Reprodução offline indisponível para esta coleta.",
    "gmes_resume_not_allowed": (
        "Retomada permitida apenas para coletas incompletas ou aguardando autenticação."
    ),
    "gmes_cancel_not_allowed": (
        "Cancelamento permitido apenas para coletas em fila ou em andamento."
    ),
    "gmes_cancelled": "Coleta GMES/OQC cancelada pelo usuário.",
    "gmes_validation_failed": "Falha de validação dos dados GMES/OQC no pipeline.",
}


class GmesError(Exception):
    def __init__(
        self, code: str, message: str | None = None, *, status_code: int | None = None
    ) -> None:
        if code not in ERROR_MESSAGES:
            raise ValueError(f"Unknown GMES error code: {code}")
        self.code = code
        self.message = message or ERROR_MESSAGES[code]
        self.status_code = status_code
        super().__init__(self.message)


def canonical(payload: Any) -> bytes:
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def digest(payload: Any) -> str:
    if isinstance(payload, bytes | bytearray):
        return hashlib.sha256(bytes(payload)).hexdigest()
    return hashlib.sha256(canonical(payload)).hexdigest()


def calendar_month_window(today: date) -> tuple[date, date]:
    """Rolling 1-calendar-month inclusive window (e.g., 2026-03-31 ->
    2026-02-28..2026-03-31)."""
    year = today.year
    month = today.month - 1
    if month == 0:
        month = 12
        year -= 1
    last_day = calendar.monthrange(year, month)[1]
    start = date(year, month, min(today.day, last_day))
    return start, today


def partition_date_range(
    from_date: date, to_date: date, max_days: int = MAX_API_PARTITION_DAYS
) -> list[tuple[date, date]]:
    if to_date < from_date:
        raise GmesError("gmes_response_contract", "Intervalo de datas inválido.")
    if max_days < 1:
        raise GmesError("gmes_configuration")
    partitions: list[tuple[date, date]] = []
    cursor = from_date
    while cursor <= to_date:
        end = min(cursor + timedelta(days=max_days - 1), to_date)
        partitions.append((cursor, end))
        cursor = end + timedelta(days=1)
    return partitions


def parse_non_negative_decimal(
    value: Any, *, field_name: str = "quantity"
) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise GmesError(
            "gmes_response_contract", f"Campo numérico inválido: {field_name}."
        )
    text = str(value).strip()
    if not text:
        return None
    if (
        len(text) > 64
        or any(ch in text for ch in ("e", "E"))
        and abs(_exponent_estimate(text)) > 30
    ):
        raise GmesError(
            "gmes_response_contract",
            f"Expoente ou tamanho numérico inválido: {field_name}.",
        )
    try:
        dec = Decimal(text)
    except InvalidOperation:
        raise GmesError(
            "gmes_response_contract", f"Valor decimal inválido em {field_name}."
        ) from None
    if not dec.is_finite() or dec < 0:
        raise GmesError(
            "gmes_response_contract", f"Valor negativo ou não finito em {field_name}."
        )
    normalized = dec.normalize()
    sign, digits, exp = normalized.as_tuple()
    if isinstance(exp, int):
        int_digits = len(digits) + exp if exp >= 0 else max(len(digits) + exp, 0)
        frac_digits = max(-exp, 0)
        if (
            int_digits > MAX_NUMERIC_INTEGER_DIGITS
            or frac_digits > MAX_NUMERIC_FRACTION_DIGITS
        ):
            raise GmesError(
                "gmes_response_contract",
                f"Precisão excede numeric(37,12) em {field_name}.",
            )
    return dec


def _exponent_estimate(text: str) -> int:
    match = re.search(r"[eE]([+-]?\d+)", text)
    return int(match.group(1)) if match else 0


def validate_rpa_manifest(manifest: Any) -> dict[str, Any]:
    if not isinstance(manifest, dict):
        raise GmesError(
            "gmes_response_contract", "Manifesto RPA deve ser um objeto JSON."
        )
    if manifest.get("schema_version") != GMES_RPA_SCHEMA_VERSION:
        raise GmesError(
            "gmes_response_contract",
            f"schema_version obrigatório deve ser {GMES_RPA_SCHEMA_VERSION}.",
        )
    status = manifest.get("status", "ok")
    if status == "awaiting_authentication":
        return {
            "schema_version": GMES_RPA_SCHEMA_VERSION,
            "status": "awaiting_authentication",
            "reason": str(manifest.get("reason") or "sso_challenge"),
            "collected_at": str(manifest.get("collected_at") or ""),
        }
    if status != "ok":
        raise GmesError(
            "gmes_rpa_failed", f"Status inesperado no manifesto RPA: {status}."
        )

    organization = manifest.get("organization")
    if not isinstance(organization, str) or not EXT_ORG_RE.match(organization.strip()):
        raise GmesError(
            "gmes_response_contract", "Organização inválida no manifesto RPA."
        )

    period_from = manifest.get("period_from")
    period_to = manifest.get("period_to")
    if not isinstance(period_from, str) or not isinstance(period_to, str):
        raise GmesError(
            "gmes_response_contract", "Período obrigatório ausente no manifesto RPA."
        )
    try:
        d_from = date.fromisoformat(period_from)
        d_to = date.fromisoformat(period_to)
    except ValueError:
        raise GmesError(
            "gmes_response_contract", "Datas de período inválidas no manifesto RPA."
        ) from None
    if d_to < d_from:
        raise GmesError(
            "gmes_response_contract",
            "period_to anterior a period_from no manifesto RPA.",
        )

    searched_rows = manifest.get("searched_rows")
    if (
        isinstance(searched_rows, bool)
        or not isinstance(searched_rows, int)
        or searched_rows < 0
    ):
        raise GmesError(
            "gmes_response_contract", "searched_rows inválido no manifesto RPA."
        )

    xlsx_sha256 = manifest.get("xlsx_sha256")
    if not isinstance(xlsx_sha256, str) or not SHA256_RE.match(xlsx_sha256):
        raise GmesError(
            "gmes_response_contract", "xlsx_sha256 inválido no manifesto RPA."
        )

    discovered_orgs = manifest.get("discovered_organizations")
    if not isinstance(discovered_orgs, list) or not all(
        isinstance(x, str) and x.strip() for x in discovered_orgs
    ):
        raise GmesError(
            "gmes_response_contract",
            "discovered_organizations deve ser uma lista de strings.",
        )

    xlsx_filename = manifest.get("xlsx_filename")
    if not isinstance(xlsx_filename, str) or not xlsx_filename.lower().endswith(
        ".xlsx"
    ):
        raise GmesError(
            "gmes_response_contract",
            "xlsx_filename deve apontar para um arquivo .xlsx.",
        )

    collected_at = manifest.get("collected_at")
    if not isinstance(collected_at, str) or not collected_at.strip():
        raise GmesError(
            "gmes_response_contract", "collected_at obrigatório no manifesto RPA."
        )

    xlsx_data_rows = manifest.get("xlsx_data_rows")
    if xlsx_data_rows is not None and (
        not isinstance(xlsx_data_rows, int)
        or isinstance(xlsx_data_rows, bool)
        or xlsx_data_rows < 0
    ):
        raise GmesError(
            "gmes_response_contract", "xlsx_data_rows inválido no manifesto RPA."
        )

    out: dict[str, Any] = {
        "schema_version": GMES_RPA_SCHEMA_VERSION,
        "status": "ok",
        "collected_at": collected_at.strip(),
        "organization": organization.strip(),
        "period_from": d_from.isoformat(),
        "period_to": d_to.isoformat(),
        "total_decision_period": {"from": d_from.isoformat(), "to": d_to.isoformat()},
        "searched_rows": searched_rows,
        "xlsx_filename": xlsx_filename.strip(),
        "xlsx_sha256": xlsx_sha256,
        "discovered_organizations": [x.strip() for x in discovered_orgs],
        "runner_version": str(manifest.get("runner_version") or "1.0.0"),
        "judge_filter": str(manifest.get("judge_filter") or "OK,NG,HOLD,TEST,PROGRESS"),
        "source_org_ids": [
            str(x).strip()
            for x in (manifest.get("source_org_ids") or [])
            if str(x).strip()
        ],
        "source_line_ids": [
            str(x).strip()
            for x in (manifest.get("source_line_ids") or [])
            if str(x).strip()
        ],
        "earliest_prod_date": str(manifest["earliest_prod_date"]).strip()
        if manifest.get("earliest_prod_date")
        else None,
    }
    if xlsx_data_rows is not None:
        out["xlsx_data_rows"] = xlsx_data_rows
    return out


def filter_raw_production_status_rows(rows: Any) -> list[dict[str, Any]]:
    """Accept only detail rows (FLAG == '3-RAW') and exclude totals/subtotals."""
    if not isinstance(rows, list):
        raise GmesError(
            "gmes_response_contract",
            "Lista de registros esperada em production-status-by-line-select.",
        )
    accepted: list[dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            raise GmesError(
                "gmes_response_contract",
                "Registro inválido em production-status-by-line-select.",
            )
        flag = str(item.get("FLAG") or "").strip().upper()
        if flag == "3-RAW":
            accepted.append(item)
    return accepted
