"""Subprocess runner for GMES/OQC Total Decision RPA (primary channel)."""

from __future__ import annotations

import json
import os
import shlex
import signal
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from app.gmes_contract import GmesError, digest, validate_rpa_manifest

EXIT_CODE_AWAITING_AUTH = 2


def _int_env(
    env: Mapping[str, str], name: str, default: int, minimum: int, maximum: int
) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise GmesError("gmes_rpa_configuration") from None
    if value < minimum or value > maximum:
        raise GmesError("gmes_rpa_configuration")
    return value


@dataclass(frozen=True)
class GmesRpaConfig:
    enabled: bool = False
    command: tuple[str, ...] = ()
    timeout_seconds: int = 600

    @classmethod
    def from_environment(cls, env: Mapping[str, str] | None = None) -> GmesRpaConfig:
        source = env if env is not None else os.environ
        enabled = (source.get("GMES_RPA_ENABLED") or "false").strip().lower() == "true"
        timeout_seconds = _int_env(source, "GMES_RPA_TIMEOUT_SECONDS", 600, 30, 1800)
        raw_cmd = (source.get("GMES_RPA_COMMAND") or "").strip()
        command = tuple(shlex.split(raw_cmd)) if raw_cmd else ()
        return cls(enabled=enabled, command=command, timeout_seconds=timeout_seconds)


@dataclass(frozen=True)
class GmesRpaOutcome:
    manifest: dict[str, Any]
    xlsx_bytes: bytes | None
    search_rows: list[dict[str, Any]]
    awaiting_authentication: bool = False


def _terminate_process_group(proc: subprocess.Popen[str]) -> None:
    if os.name == "posix":
        try:
            pgid = os.getpgid(proc.pid)
        except ProcessLookupError:
            pgid = None
        if pgid is not None:
            try:
                os.killpg(pgid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            try:
                os.killpg(pgid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            return
    proc.kill()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def run_gmes_rpa(
    config: GmesRpaConfig,
    *,
    from_date: date,
    to_date: date,
    organization: str = "ALL",
) -> GmesRpaOutcome:
    if not config.enabled or not config.command:
        raise GmesError("gmes_rpa_disabled")

    with tempfile.TemporaryDirectory(prefix="gmes-rpa-run-") as tmpdir:
        os.chmod(tmpdir, 0o700)
        out_dir = Path(tmpdir)
        manifest_path = out_dir / "manifest.json"
        child_env = os.environ.copy()
        child_env["GMES_RPA_OUTPUT_DIR"] = str(out_dir)
        child_env["GMES_RPA_MANIFEST_JSON"] = str(manifest_path)
        child_env["GMES_RPA_PERIOD_FROM"] = from_date.isoformat()
        child_env["GMES_RPA_PERIOD_TO"] = to_date.isoformat()
        child_env["GMES_RPA_ORGANIZATION"] = organization

        try:
            proc = subprocess.Popen(
                list(config.command),
                shell=False,
                env=child_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=(os.name == "posix"),
            )
        except OSError:
            raise GmesError("gmes_rpa_failed") from None

        try:
            _stdout, stderr_text = proc.communicate(timeout=config.timeout_seconds)
        except subprocess.TimeoutExpired:
            _terminate_process_group(proc)
            raise GmesError("gmes_rpa_timeout") from None

        if proc.returncode == EXIT_CODE_AWAITING_AUTH:
            manifest: dict[str, Any] = {
                "schema_version": "gmes-rpa@1.0.0",
                "status": "awaiting_authentication",
                "reason": "sso_challenge",
            }
            if manifest_path.is_file():
                try:
                    manifest = validate_rpa_manifest(
                        json.loads(manifest_path.read_text(encoding="utf-8"))
                    )
                except (OSError, ValueError, GmesError):
                    pass
            return GmesRpaOutcome(
                manifest=manifest,
                xlsx_bytes=None,
                search_rows=[],
                awaiting_authentication=True,
            )

        if proc.returncode != 0 or not manifest_path.is_file():
            import logging

            from app.observability.telemetry import safe_log

            last_line = ""
            for line in (stderr_text or "").splitlines():
                stripped = line.strip()
                if stripped:
                    last_line = stripped[:200]
            safe_log(
                logging.WARNING,
                "gmes.rpa.subprocess_failed",
                returncode=proc.returncode,
                manifest_exists=manifest_path.is_file(),
                detail=last_line,
            )
            raise GmesError("gmes_rpa_failed")

        max_artifact_bytes = 50 * 1024 * 1024
        try:
            if manifest_path.stat().st_size > max_artifact_bytes:
                raise GmesError("gmes_response_too_large")
            raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except GmesError:
            raise
        except (OSError, ValueError):
            raise GmesError("gmes_response_contract") from None

        validated = validate_rpa_manifest(raw_manifest)
        if validated.get("status") == "awaiting_authentication":
            return GmesRpaOutcome(
                manifest=validated,
                xlsx_bytes=None,
                search_rows=[],
                awaiting_authentication=True,
            )

        xlsx_path = out_dir / validated["xlsx_filename"]
        if not xlsx_path.is_file():
            raise GmesError(
                "gmes_rpa_invalid_xlsx",
                "Arquivo XLSX referenciado no manifesto não encontrado.",
            )
        if xlsx_path.stat().st_size > max_artifact_bytes:
            raise GmesError("gmes_response_too_large")
        xlsx_bytes = xlsx_path.read_bytes()
        if digest(xlsx_bytes) != validated["xlsx_sha256"]:
            raise GmesError(
                "gmes_rpa_invalid_xlsx", "Hash SHA-256 do XLSX diverge do manifesto."
            )

        search_rows: list[dict[str, Any]] = []
        rows_path = out_dir / "search_rows.json"
        if rows_path.is_file():
            if rows_path.stat().st_size > max_artifact_bytes:
                raise GmesError("gmes_response_too_large")
            try:
                parsed_rows = json.loads(rows_path.read_text(encoding="utf-8"))
                if isinstance(parsed_rows, list):
                    search_rows = [r for r in parsed_rows if isinstance(r, dict)]
            except (OSError, ValueError):
                search_rows = []

        return GmesRpaOutcome(
            manifest=validated,
            xlsx_bytes=xlsx_bytes,
            search_rows=search_rows,
            awaiting_authentication=False,
        )
