"""Closed-route HTTP client for GMES Local API (complementary channel to Total Decision
RPA)."""

from __future__ import annotations

import json
import os
import random
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.gmes_contract import (
    MAX_API_PARTITION_DAYS,
    GmesError,
    filter_raw_production_status_rows,
    partition_date_range,
)

CLOSED_GMES_ROUTES = frozenset(
    {
        "/api/v1/gmes/org-combo",
        "/api/v1/gmes/schedule-group-combo",
        "/api/v1/gmes/wip-line-combo",
        "/api/v1/gmes/production-status-by-line-select",
        "/api/v1/gmes/pom-workorder-result-view",
    }
)


def _int_env(
    env: Mapping[str, str], name: str, default: int, minimum: int, maximum: int
) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise GmesError("gmes_configuration") from None
    if value < minimum or value > maximum:
        raise GmesError("gmes_configuration")
    return value


def _normalized_origin(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise GmesError("gmes_configuration")
    port = parsed.port or (80 if parsed.scheme == "http" else 443)
    return f"{parsed.scheme}://{parsed.hostname.lower()}:{port}"


@dataclass(frozen=True)
class GmesApiConfig:
    enabled: bool = False
    base_url: str = ""
    token: str = field(default="", repr=False)
    http_approved_origin: str = ""
    max_days: int = MAX_API_PARTITION_DAYS
    connect_timeout: int = 5
    read_timeout: int = 60
    attempt_deadline: int = 90
    max_bytes: int = 10 * 1024 * 1024
    max_rows: int = 100_000
    attempts: int = 3
    retry_after_limit: int = 60

    @classmethod
    def from_environment(cls, env: Mapping[str, str] | None = None) -> GmesApiConfig:
        source = env if env is not None else os.environ
        enabled = (source.get("GMES_API_ENABLED") or "false").strip().lower() == "true"
        base_url = (source.get("GMES_API_BASE_URL") or "").strip().rstrip("/")
        token = (source.get("GMES_API_TOKEN") or "").strip()
        http_approved_origin = (
            (source.get("GMES_API_HTTP_APPROVED_ORIGIN") or "").strip().rstrip("/")
        )
        cfg = cls(
            enabled=enabled,
            base_url=base_url,
            token=token,
            http_approved_origin=http_approved_origin,
            max_days=_int_env(
                source, "GMES_API_MAX_DAYS", MAX_API_PARTITION_DAYS, 1, 7
            ),
            connect_timeout=_int_env(source, "GMES_API_CONNECT_TIMEOUT", 5, 1, 30),
            read_timeout=_int_env(source, "GMES_API_READ_TIMEOUT", 60, 5, 180),
            attempt_deadline=_int_env(source, "GMES_API_ATTEMPT_DEADLINE", 90, 10, 300),
            max_bytes=_int_env(
                source, "GMES_API_MAX_BYTES", 10 * 1024 * 1024, 1024, 64 * 1024 * 1024
            ),
            max_rows=_int_env(source, "GMES_API_MAX_ROWS", 100_000, 100, 500_000),
            attempts=_int_env(source, "GMES_API_ATTEMPTS", 3, 1, 5),
            retry_after_limit=_int_env(
                source, "GMES_API_RETRY_AFTER_LIMIT", 60, 1, 120
            ),
        )
        if cfg.enabled:
            cfg.validate_ready()
        return cfg

    def validate_ready(self) -> None:
        if not self.base_url or not self.token:
            raise GmesError("gmes_credentials")
        parsed = urlsplit(self.base_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
        ):
            raise GmesError("gmes_configuration")
        if parsed.scheme == "http":
            if not self.http_approved_origin:
                raise GmesError(
                    "gmes_configuration",
                    (
                        "Origem HTTP interna exige GMES_API_HTTP_APPROVED_ORIGIN "
                        "explícita."
                    ),
                )
            if _normalized_origin(self.base_url) != _normalized_origin(
                self.http_approved_origin
            ):
                raise GmesError(
                    "gmes_configuration",
                    "GMES_API_BASE_URL diverge de GMES_API_HTTP_APPROVED_ORIGIN.",
                )


def _extract_rows(body: Any) -> list[dict[str, Any]]:
    if isinstance(body, list):
        if not all(isinstance(r, dict) for r in body):
            raise GmesError("gmes_response_contract")
        return body
    if isinstance(body, dict):
        for key in ("data", "rows", "result", "list", "items", "OUTDATA"):
            val = body.get(key)
            if isinstance(val, list):
                if not all(isinstance(r, dict) for r in val):
                    raise GmesError("gmes_response_contract")
                return val
            if isinstance(val, dict):
                for sub in val.values():
                    if isinstance(sub, list):
                        if not all(isinstance(r, dict) for r in sub):
                            raise GmesError("gmes_response_contract")
                        return sub
    raise GmesError(
        "gmes_response_contract", "Estrutura de lista não encontrada na resposta GMES."
    )


class GmesApiClient:
    def __init__(
        self,
        config: GmesApiConfig,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep_fn=time.sleep,
        deadline: float | None = None,
    ) -> None:
        self.config = config
        self._transport = transport
        self._sleep = sleep_fn
        self._deadline = deadline
        self._auth_blocked = False

    def _remaining_deadline(self) -> float | None:
        if self._deadline is None:
            return None
        rem = self._deadline - time.perf_counter()
        if rem <= 0:
            raise GmesError("gmes_timeout")
        return rem

    def _post(self, route: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
        if not self.config.enabled:
            raise GmesError("gmes_api_disabled")
        self.config.validate_ready()
        if route not in CLOSED_GMES_ROUTES:
            raise GmesError(
                "gmes_configuration", f"Rota fora da allowlist GMES: {route}"
            )
        if self._auth_blocked:
            raise GmesError("gmes_credentials")

        url = f"{self.config.base_url}{route}"
        headers = {
            "Authorization": f"Bearer {self.config.token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        last_error: GmesError | None = None
        for attempt in range(1, self.config.attempts + 1):
            rem = self._remaining_deadline()
            eff_read = (
                min(float(self.config.read_timeout), rem)
                if rem is not None
                else float(self.config.read_timeout)
            )
            eff_connect = min(float(self.config.connect_timeout), eff_read)
            timeout = httpx.Timeout(timeout=eff_read, connect=eff_connect)
            deadline_start = time.monotonic()
            try:
                with (
                    httpx.Client(
                        headers=headers,
                        timeout=timeout,
                        verify=True,
                        follow_redirects=False,
                        transport=self._transport,
                    ) as client,
                    client.stream("POST", url, json=payload) as response,
                ):
                    status_code = response.status_code
                    resp_headers = response.headers
                    if 300 <= status_code < 400:
                        raise GmesError(
                            "gmes_response_contract",
                            "Redirect bloqueado para proteger credenciais.",
                        )
                    if status_code == 401:
                        self._auth_blocked = True
                        raise GmesError("gmes_credentials")
                    if status_code == 403:
                        raise GmesError("gmes_forbidden")
                    if status_code == 429:
                        retry_after = self._parse_retry_after(
                            resp_headers.get("Retry-After")
                        )
                        if retry_after > self.config.retry_after_limit:
                            raise GmesError("gmes_retry_after_exceeded")
                        last_error = GmesError("gmes_rate_limited")
                        if attempt < self.config.attempts:
                            rem = self._remaining_deadline()
                            if rem is not None and retry_after >= rem:
                                raise GmesError("gmes_timeout")
                            self._sleep(retry_after)
                        continue
                    if status_code >= 500:
                        last_error = GmesError("gmes_upstream")
                    elif status_code != 200:
                        raise GmesError(
                            "gmes_response_contract",
                            f"HTTP inesperado da API GMES: {status_code}",
                        )
                    else:
                        content_type = (resp_headers.get("content-type") or "").lower()
                        if "html" in content_type:
                            raise GmesError(
                                "gmes_response_contract",
                                "Resposta HTML recebida no lugar de JSON.",
                            )
                        buf = bytearray()
                        for chunk in response.iter_bytes():
                            self._remaining_deadline()
                            buf.extend(chunk)
                            if len(buf) > self.config.max_bytes:
                                raise GmesError("gmes_response_too_large")
                            if (
                                time.monotonic() - deadline_start
                                > self.config.attempt_deadline
                            ):
                                raise httpx.ReadTimeout("deadline exceeded")
                        if (
                            time.monotonic() - deadline_start
                            > self.config.attempt_deadline
                        ):
                            last_error = GmesError("gmes_timeout")
                        else:
                            try:
                                body = json.loads(buf.decode("utf-8"))
                            except (UnicodeDecodeError, ValueError):
                                raise GmesError("gmes_response_contract") from None
                            rows = _extract_rows(body)
                            if len(rows) > self.config.max_rows:
                                raise GmesError("gmes_response_too_large")
                            return rows
            except httpx.TimeoutException:
                last_error = GmesError("gmes_timeout")
            except httpx.HTTPError:
                last_error = GmesError("gmes_network")

            if attempt < self.config.attempts:
                rem = self._remaining_deadline()
                backoff = min(2 ** (attempt - 1) + random.uniform(0.05, 0.25), 10.0)
                if rem is not None and backoff >= rem:
                    raise GmesError("gmes_timeout")
                self._sleep(backoff)

        raise last_error or GmesError("gmes_upstream")

    @staticmethod
    def _parse_retry_after(raw: str | None) -> float:
        if not raw:
            return 1.0
        text = raw.strip()
        try:
            return max(float(text), 0.0)
        except ValueError:
            pass
        try:
            dt = parsedate_to_datetime(text)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            return max((dt - datetime.now(UTC)).total_seconds(), 0.0)
        except (TypeError, ValueError):
            return 1.0

    def discover_organizations(self) -> list[dict[str, str]]:
        rows = self._post("/api/v1/gmes/org-combo", {"langId": "en-US"})
        orgs: list[dict[str, str]] = []
        for row in rows:
            code = str(row.get("CBO_CODE") or row.get("ORGANIZATION_ID") or "").strip()
            name = str(
                row.get("CBO_NAME") or row.get("ORGANIZATION_NAME") or ""
            ).strip()
            if code:
                orgs.append(
                    {"organization_id": code, "organization_name": name or code}
                )
        if not orgs:
            raise GmesError("gmes_catalog_empty")
        return orgs

    def discover_schedule_groups(self, org_id: str) -> list[dict[str, str]]:
        rows = self._post(
            "/api/v1/gmes/schedule-group-combo",
            {"ORGANIZATION_ID_LIST": org_id, "langId": "en-US"},
        )
        groups: list[dict[str, str]] = []
        for row in rows:
            gid = str(row.get("SCHEDULE_GROUP_ID") or row.get("CBO_CODE") or "").strip()
            gname = str(
                row.get("SCHEDULE_GROUP_NAME") or row.get("CBO_NAME") or ""
            ).strip()
            fac = str(row.get("FACILITY_CODE") or "").strip()
            if gid:
                groups.append(
                    {
                        "schedule_group_id": gid,
                        "schedule_group_name": gname or gid,
                        "facility_code": fac,
                    }
                )
        return groups

    def discover_wip_lines(self, schedule_group_id: str) -> list[dict[str, str]]:
        rows = self._post(
            "/api/v1/gmes/wip-line-combo",
            {"SCHEDULE_GROUP_ID": schedule_group_id, "USE_FLAG": "Y"},
        )
        lines: list[dict[str, str]] = []
        for row in rows:
            lid = str(
                row.get("CBO_CODE")
                or row.get("WIP_LINE_ID")
                or row.get("LINE_ID")
                or ""
            ).strip()
            lname = str(row.get("CBO_NAME") or row.get("WIP_LINE_CODE") or lid).strip()
            if lid:
                lines.append({"wip_line_id": lid, "wip_line_name": lname})
        return lines

    def fetch_production_status(
        self,
        *,
        org_id: str,
        schedule_group_id: str,
        facility_code: str,
        wip_line_ids: list[str],
        from_date: date,
        to_date: date,
    ) -> list[dict[str, Any]]:
        if not wip_line_ids:
            return []
        collected: list[dict[str, Any]] = []
        line_csv = ",".join(wip_line_ids)
        for p_from, p_to in partition_date_range(
            from_date, to_date, self.config.max_days
        ):
            rows = self._post(
                "/api/v1/gmes/production-status-by-line-select",
                {
                    "ORGANIZATION_ID": org_id,
                    "SCHEDULE_GROUP_ID": schedule_group_id,
                    "FROM_YMD": p_from.strftime("%Y%m%d"),
                    "TO_YMD": p_to.strftime("%Y%m%d"),
                    "WIP_LINE_ID_LIST": line_csv,
                    "PRODUCT_SPECIFICATION_ID": "",
                    "WORK_ORDER_NAME": "",
                    "REWORK_FLAG": "",
                    "FACILITY_CODE": facility_code,
                },
            )
            collected.extend(filter_raw_production_status_rows(rows))
        return collected

    def fetch_pom_workorder_results(
        self,
        *,
        wip_line_ids: list[str],
        from_date: date,
        to_date: date,
        workorder_name: str = "",
    ) -> list[dict[str, Any]]:
        if not wip_line_ids:
            return []
        collected: list[dict[str, Any]] = []
        line_csv = ",".join(wip_line_ids)
        for p_from, p_to in partition_date_range(
            from_date, to_date, self.config.max_days
        ):
            rows = self._post(
                "/api/v1/gmes/pom-workorder-result-view",
                {
                    "FROM_DATE": p_from.strftime("%Y%m%d"),
                    "TO_DATE": p_to.strftime("%Y%m%d"),
                    "WIP_LINE_ID": line_csv,
                    "WORK_ORDER_NAME": workorder_name,
                    "PRODUCT_SPECIFICATION_ID": "",
                },
            )
            collected.extend(rows)
        return collected
