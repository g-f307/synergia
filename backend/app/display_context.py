"""Safe, RBAC-scoped readable display context helpers (Issue #204)."""

from __future__ import annotations

import re
import unicodedata
from datetime import UTC, datetime
from pathlib import PurePosixPath, PureWindowsPath
from uuid import UUID

from pydantic import BaseModel

from app.execution_projection import ExecutionOutcome, execution_outcome

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_PURE_HEX_NAME = re.compile(r"^[0-9a-f]{40,}$", re.IGNORECASE)
_SAFE_FILENAME_CHARS = re.compile(r"[^a-zA-Z0-9._-]+")
_MULTI_DASH = re.compile(r"-{2,}")

REPORT_TYPE_SLUGS: dict[str, str] = {
    "workorder_consolidated": "consolidado-workorders",
    "oqc_summary": "sumario-oqc",
}


class ExecutionDisplayContext(BaseModel):
    source_code: str | None = None
    source_name: str | None = None
    file_name: str | None = None
    file_count: int = 0
    started_at: datetime | None = None


class DuplicateOriginContext(BaseModel):
    execution_id: str
    started_at: datetime | None = None
    submitted_by_display_name: str | None = None
    status: str
    outcome: ExecutionOutcome


def sanitize_display_filename(raw: str | None) -> str | None:
    """Return a safe display basename or None; never leak paths or raw hashes."""
    if not raw or not isinstance(raw, str):
        return None
    cleaned = _CONTROL_CHARS.sub("", raw).strip()
    if not cleaned:
        return None
    # Reject path traversal or directory components by extracting basename only
    # when it isn't a storage path/key; if separators exist, strip to basename.
    if "/" in cleaned or "\\" in cleaned:
        cleaned = PureWindowsPath(PurePosixPath(cleaned).name).name.strip()
    if not cleaned or cleaned in {".", ".."}:
        return None
    stem = PurePosixPath(cleaned).stem
    if _PURE_HEX_NAME.match(stem):
        return None
    return cleaned[:180]


def build_execution_display_context(
    *,
    source: str | None,
    single_file_name: str | None,
    file_count: int,
    started_at: datetime | None,
    include_file_name: bool = True,
) -> ExecutionDisplayContext:
    """Build additive execution display context without inventing names."""
    normalized_source = (
        source.strip() if isinstance(source, str) and source.strip() else None
    )
    count = max(int(file_count or 0), 0)
    safe_name = (
        sanitize_display_filename(single_file_name)
        if include_file_name and count == 1
        else None
    )
    return ExecutionDisplayContext(
        source_code=normalized_source,
        source_name=normalized_source,
        file_name=safe_name,
        file_count=count,
        started_at=started_at,
    )


def build_duplicate_origin_context(
    *,
    execution_id: str,
    started_at: datetime | None,
    submitted_by_display_name: str | None,
    status: str,
) -> DuplicateOriginContext:
    display_name = (
        submitted_by_display_name.strip()
        if isinstance(submitted_by_display_name, str)
        and submitted_by_display_name.strip()
        else None
    )
    return DuplicateOriginContext(
        execution_id=execution_id,
        started_at=started_at,
        submitted_by_display_name=display_name,
        status=status,
        outcome=execution_outcome(status),
    )


def _ascii_slug(value: str, fallback: str) -> str:
    normalized = (
        unicodedata.normalize("NFKD", value)
        .encode("ascii", "ignore")
        .decode("ascii")
    )
    slug = _SAFE_FILENAME_CHARS.sub("-", normalized).strip(".-").lower()
    slug = _MULTI_DASH.sub("-", slug)
    return slug or fallback


def safe_report_download_filename(
    report_type: str,
    reference_at: datetime,
    version: int,
    report_id: UUID | str,
    export_format: str,
) -> str:
    """Build ASCII-safe, readable, unique report filename ([a-zA-Z0-9._-]+)."""
    slug = REPORT_TYPE_SLUGS.get(report_type) or _ascii_slug(report_type, "relatorio")
    utc_ref = (
        reference_at.replace(tzinfo=UTC)
        if reference_at.tzinfo is None
        else reference_at.astimezone(UTC)
    )
    timestamp = utc_ref.strftime("%Y%m%d-%H%M%S")
    short_id = re.sub(r"[^a-zA-Z0-9]", "", str(report_id))[:8].lower() or "report"
    ext = re.sub(r"[^a-zA-Z0-9]", "", str(export_format)).lower() or "dat"
    candidate = f"{slug}-{timestamp}-v{int(version)}-{short_id}.{ext}"
    return _SAFE_FILENAME_CHARS.sub("-", candidate)


def content_disposition_attachment(filename: str) -> str:
    """Build CRLF-safe Content-Disposition attachment header."""
    cleaned = _CONTROL_CHARS.sub("", filename)
    cleaned = _SAFE_FILENAME_CHARS.sub("-", cleaned).strip(".-")
    if not cleaned:
        cleaned = "download.dat"
    return f'attachment; filename="{cleaned}"'
