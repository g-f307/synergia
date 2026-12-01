"""Automatic and manual RPA fallback orchestration for N-FP."""

from __future__ import annotations

import json
import logging
import os
import shlex
import signal
import subprocess
import tempfile
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from app.nfp_contract import NfpError
from app.nfp_rpa_repository import NfpRpaRepository
from app.observability.telemetry import safe_log

FALLBACK_ELIGIBLE_ERRORS = frozenset(
    {
        "nfp_network",
        "nfp_timeout",
        "nfp_upstream",
        "nfp_rate_limited",
        "nfp_retry_after_exceeded",
        "nfp_attempts_exhausted",
        "nfp_credentials",
        "nfp_disabled",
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
        raise NfpError("nfp_rpa_configuration") from None
    if value < minimum or value > maximum:
        raise NfpError("nfp_rpa_configuration")
    return value


@dataclass(frozen=True)
class NfpRpaFallbackConfig:
    enabled: bool = False
    after_attempts: int = 3
    command: tuple[str, ...] = ()
    timeout_seconds: int = 600

    @classmethod
    def from_environment(cls, env: Mapping[str, str]) -> NfpRpaFallbackConfig:
        enabled = (env.get("NFP_RPA_FALLBACK_ENABLED") or "false").strip().lower() == (
            "true"
        )
        after_attempts = _int_env(env, "NFP_RPA_FALLBACK_AFTER_ATTEMPTS", 3, 1, 10)
        timeout_seconds = _int_env(env, "NFP_RPA_TIMEOUT_SECONDS", 600, 30, 1800)
        raw_cmd = (env.get("NFP_RPA_COMMAND") or "").strip()
        command = tuple(shlex.split(raw_cmd)) if raw_cmd else ()
        return cls(
            enabled=enabled,
            after_attempts=after_attempts,
            command=command,
            timeout_seconds=timeout_seconds,
        )


def is_fallback_eligible(
    error_code: str,
    attempts: int,
    config: NfpRpaFallbackConfig,
    *,
    unit_error_codes: Iterable[str] = (),
) -> bool:
    if not config.enabled or not config.command or attempts < config.after_attempts:
        return False
    if error_code in FALLBACK_ELIGIBLE_ERRORS:
        return True
    if error_code == "nfp_units_incomplete":
        codes = tuple(c for c in unit_error_codes if c)
        return bool(codes) and all(c in FALLBACK_ELIGIBLE_ERRORS for c in codes)
    return False


def _terminate_process_group(proc: subprocess.Popen[str]) -> None:
    """Terminate the entire process session/group and reap the leader."""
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
            # Ensure no descendant in the session/group survives after leader exit.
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


def run_rpa_command(config: NfpRpaFallbackConfig) -> dict[str, Any]:
    if not config.enabled or not config.command:
        raise NfpError("nfp_rpa_disabled")
    with tempfile.TemporaryDirectory(prefix="nfp-rpa-run-") as tmpdir:
        os.chmod(tmpdir, 0o700)
        output_path = Path(tmpdir) / "production_plan_unificado.json"
        child_env = os.environ.copy()
        child_env["NFP_RPA_OUTPUT_JSON"] = str(output_path)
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
            raise NfpError("nfp_rpa_failed") from None
        try:
            proc.communicate(timeout=config.timeout_seconds)
        except subprocess.TimeoutExpired:
            _terminate_process_group(proc)
            raise NfpError("nfp_rpa_timeout") from None
        if proc.returncode != 0 or not output_path.is_file():
            raise NfpError("nfp_rpa_failed")
        try:
            return json.loads(output_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise NfpError("nfp_response_contract") from None


def _api_attempts_for_collection(repo: Any, collection: dict[str, Any]) -> int:
    with repo.connect() as c:
        row = c.execute(
            """SELECT
                COALESCE(c.discovery_attempts, 0) AS discovery_attempts,
                COALESCE(c.sync_round, 0) AS sync_round,
                COALESCE(MAX(u.attempts), 0) AS unit_attempts
            FROM synergia.nfp_collections c
            LEFT JOIN synergia.nfp_collection_units u ON u.collection_id = c.id
            WHERE c.id = %s
            GROUP BY c.id""",
            (collection["id"],),
        ).fetchone()
    if row is None:
        return 0
    return max(
        int(row["discovery_attempts"]),
        int(row["sync_round"]),
        int(row["unit_attempts"]),
    )


def _failed_unit_error_codes(repo: Any, collection: dict[str, Any]) -> tuple[str, ...]:
    with repo.connect() as c:
        rows = c.execute(
            """SELECT DISTINCT error_code
            FROM synergia.nfp_collection_units
            WHERE collection_id = %s AND state = 'failed'""",
            (collection["id"],),
        ).fetchall()
    return tuple(
        str(row["error_code"]) for row in rows if row.get("error_code") is not None
    )


def maybe_run_automatic_fallback(
    repo: Any,
    collection: dict[str, Any],
    error_code: str,
    storage_root: Path,
    env: Mapping[str, str] | None = None,
    runner=run_rpa_command,
    config: NfpRpaFallbackConfig | None = None,
) -> dict[str, Any] | None:
    resolved_config = (
        config
        if config is not None
        else NfpRpaFallbackConfig.from_environment(env or os.environ)
    )
    attempts = _api_attempts_for_collection(repo, collection)
    unit_codes = (
        _failed_unit_error_codes(repo, collection)
        if error_code == "nfp_units_incomplete"
        else ()
    )
    if not is_fallback_eligible(
        error_code, attempts, resolved_config, unit_error_codes=unit_codes
    ):
        return None
    try:
        rpa_repo = NfpRpaRepository(repo.database_url)
        # Revalidate live authorization and sync revision BEFORE running RPA.
        live_actor = rpa_repo.revalidate_collection_actor(collection)
        batch = runner(resolved_config)
        ref_date = collection["to_date"]
        if isinstance(ref_date, str):
            ref_date = date.fromisoformat(ref_date)
        sync_run_id = (
            UUID(str(collection["sync_run_id"]))
            if collection.get("sync_run_id")
            else None
        )
        # Revalidate AGAIN transactionally during publication (locking sync_run).
        result = rpa_repo.ingest(
            actor=live_actor,
            organization_id=UUID(str(collection["organization_id"])),
            idempotency_key=uuid4(),
            reference_date=ref_date,
            batch=batch,
            storage_root=storage_root,
            sync_run_id=sync_run_id,
            revalidate_actor=True,
        )
        safe_log(
            logging.INFO,
            "nfp.rpa_fallback.completed",
            source_collection_id=str(collection["id"]),
            fallback_collection_id=str(result["collection_id"]),
            api_error_code=error_code,
            api_attempts=attempts,
        )
        return result
    except Exception as exc:
        code = exc.code if isinstance(exc, NfpError) else "nfp_rpa_failed"
        safe_log(
            logging.WARNING,
            "nfp.rpa_fallback.failed",
            source_collection_id=str(collection["id"]),
            api_error_code=error_code,
            fallback_error_code=code,
            api_attempts=attempts,
        )
        return None
