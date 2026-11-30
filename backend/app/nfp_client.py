"""Bounded backend-only HTTP transport. No enrollment, redirects or raw errors."""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import httpx

from app.nfp_contract import NfpError

ROUTES = {
    "organizations": ("GET", "/api/v1/common/user-org"),
    "plan": ("POST", "/api/v1/nfp/production-plan-rf-raw"),
}


@dataclass(frozen=True)
class NfpConfig:
    enabled: bool = False
    base_url: str = ""
    token: str = field(default="", repr=False)
    connect_timeout: float = 5
    read_timeout: float = 60
    deadline: float = 90
    max_bytes: int = 10 * 1024 * 1024
    attempts: int = 3
    retry_limit: float = 60
    max_days: int = 7
    collection_bytes: int = 128 * 1024 * 1024
    collection_rows: int = 100_000

    @classmethod
    def from_environment(cls, env):
        enabled = env.get("NFP_ENABLED", "false").lower()
        if enabled not in {"true", "false"}:
            raise NfpError("nfp_configuration")
        if enabled == "false":
            return cls()
        try:
            base = env.get("NFP_BASE_URL", "").rstrip("/")
            url = urlsplit(base)
            if (
                url.scheme not in {"http", "https"}
                or not url.hostname
                or not re.fullmatch(
                    r"[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?", url.hostname
                )
                or ".." in url.hostname
                or len(url.hostname) > 253
                or any(
                    not re.fullmatch(
                        r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label
                    )
                    for label in url.hostname.split(".")
                )
                or url.username
                or url.password
                or url.path
                or url.query
                or url.fragment
                or url.port == 0
                or any(c.isspace() or ord(c) < 32 for c in base)
                or "change_me" in base.lower()
            ):
                raise ValueError
            if url.scheme == "http" and env.get("NFP_HTTP_APPROVED_ORIGIN") != base:
                raise ValueError
            token = env.get("NFP_TOKEN", "").strip()
            if not token or any(ord(c) < 33 or ord(c) > 126 for c in token):
                raise ValueError
            values = {}
            for name, key, default, upper in (
                ("connect_timeout", "NFP_CONNECT_TIMEOUT", 5, 30),
                ("read_timeout", "NFP_READ_TIMEOUT", 60, 120),
                ("deadline", "NFP_ATTEMPT_DEADLINE", 90, 180),
                ("retry_limit", "NFP_RETRY_AFTER_LIMIT", 60, 300),
                ("max_bytes", "NFP_MAX_BYTES", 10485760, 10485760),
                ("attempts", "NFP_ATTEMPTS", 3, 3),
                ("max_days", "NFP_MAX_DAYS", 7, 7),
                ("collection_bytes", "NFP_COLLECTION_MAX_BYTES", 134217728, 536870912),
                ("collection_rows", "NFP_COLLECTION_MAX_ROWS", 100000, 500000),
            ):
                value = float(env.get(key, str(default)))
                if not math.isfinite(value) or value <= 0 or value > upper:
                    raise ValueError
                if name in {
                    "max_bytes",
                    "attempts",
                    "max_days",
                    "collection_bytes",
                    "collection_rows",
                }:
                    if not value.is_integer():
                        raise ValueError
                    value = int(value)
                values[name] = value
            return cls(enabled=True, base_url=base, token=token, **values)
        except (ValueError, TypeError, OverflowError):
            raise NfpError("nfp_configuration") from None


@dataclass(frozen=True)
class NfpResponse:
    document: object
    sha256: str


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError


def _retry_after(value: str | None) -> float:
    if not value:
        return 0
    try:
        seconds = float(value)
    except ValueError:
        try:
            seconds = (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return 0
    return max(0, seconds) if math.isfinite(seconds) else 0


class NfpClient:
    def __init__(self, config: NfpConfig, *, transport=None):
        self.config = config
        self.http = httpx.AsyncClient(
            base_url=config.base_url,
            follow_redirects=False,
            trust_env=False,
            verify=True,
            transport=transport,
            headers={
                "Authorization": "Bearer " + config.token,
                "Accept": "application/json",
            },
            timeout=httpx.Timeout(
                connect=config.connect_timeout,
                read=config.read_timeout,
                write=config.read_timeout,
                pool=5,
            ),
        )

    async def __aenter__(self):
        await self.http.__aenter__()
        return self

    async def __aexit__(self, *args):
        await self.http.__aexit__(*args)

    async def request(self, operation: str, payload=None) -> NfpResponse:
        if not self.config.enabled:
            raise NfpError("nfp_disabled")
        method, path = ROUTES[operation]
        try:
            async with asyncio.timeout(self.config.deadline):
                async with self.http.stream(
                    method, path, params={"format": "json"}, json=payload
                ) as response:
                    status = response.status_code
                    if 300 <= status < 400:
                        raise NfpError("nfp_redirect")
                    if status == 401:
                        raise NfpError("nfp_credentials")
                    if status == 403:
                        raise NfpError("nfp_forbidden")
                    if status == 429:
                        delay = _retry_after(response.headers.get("Retry-After"))
                        raise NfpError(
                            "nfp_rate_limited", retryable=True, retry_after=delay
                        )
                    if status >= 500:
                        raise NfpError("nfp_upstream", retryable=True)
                    if status != 200:
                        raise NfpError("nfp_request_rejected")
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(raw) + len(chunk) > self.config.max_bytes:
                            raise NfpError("nfp_response_limit")
                        raw.extend(chunk)
                    try:
                        # Preserve decimals as exact strings, not binary floats.
                        document = json.loads(
                            raw,
                            object_pairs_hook=_unique_object,
                            parse_float=str,
                            parse_constant=_invalid_constant,
                        )
                    except (ValueError, UnicodeError, RecursionError):
                        raise NfpError("nfp_json") from None
                    return NfpResponse(document, hashlib.sha256(raw).hexdigest())
        except (TimeoutError, httpx.TimeoutException):
            raise NfpError("nfp_timeout", retryable=True) from None
        except (httpx.HTTPError, OSError):
            raise NfpError("nfp_network", retryable=True) from None
