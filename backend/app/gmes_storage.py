"""Private staging and artifact storage for GMES/OQC collections (0700/0600)."""

from __future__ import annotations

import os
from pathlib import Path
from uuid import UUID

from app.gmes_contract import GmesError, canonical, digest


def _safe_segment(value: str) -> str:
    cleaned = "".join(
        ch if ch.isalnum() or ch in {"-", "_", "."} else "_" for ch in value
    )
    if not cleaned or cleaned in {".", ".."}:
        raise GmesError("gmes_configuration")
    return cleaned


def write_gmes_artifact(
    storage_root: Path,
    collection_id: UUID,
    channel: str,
    name: str,
    payload: bytes | dict | list,
) -> tuple[str, str, int]:
    """Persist bytes or canonical JSON privately under IMPORT_STORAGE_DIR/gmes-
    oqc/<collection_id>/."""
    raw = payload if isinstance(payload, bytes | bytearray) else canonical(payload)
    content = bytes(raw)
    sha = digest(content)

    base = storage_root.resolve()
    target_dir = (
        base / "gmes-oqc" / str(collection_id) / _safe_segment(channel)
    ).resolve()
    if base not in target_dir.parents:
        raise GmesError("gmes_configuration")
    target_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(target_dir, 0o700)

    filename = f"{sha[:12]}-{_safe_segment(name)}"
    target_file = (target_dir / filename).resolve()
    if target_file.parent != target_dir:
        raise GmesError("gmes_configuration")
    if not target_file.exists():
        tmp_file = target_dir / f".{filename}.{os.getpid()}.tmp"
        tmp_file.write_bytes(content)
        os.chmod(tmp_file, 0o600)
        tmp_file.replace(target_file)
        os.chmod(target_file, 0o600)

    rel_key = target_file.relative_to(base).as_posix()
    return rel_key, sha, len(content)


def read_gmes_artifact(
    storage_root: Path, relative_key: str, expected_sha256: str
) -> bytes:
    base = storage_root.resolve()
    target = (base / relative_key).resolve()
    if base not in target.parents or not target.is_file():
        raise GmesError(
            "gmes_replay_not_supported", "Artefato local ausente para reprodução."
        )
    content = target.read_bytes()
    if digest(content) != expected_sha256:
        raise GmesError(
            "gmes_response_contract",
            "Integridade do artefato violada (SHA-256 divergente).",
        )
    return content
