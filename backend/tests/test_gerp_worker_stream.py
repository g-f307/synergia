"""Unit tests for non-blocking stdout supervision in GERP worker."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

import pytest

from app import gerp_worker
from app.deployment_environment import validate_worker_environment
from app.gerp_rpa_contract import VERSION, ProgressUpdate

ROOT = Path(__file__).resolve().parents[2]

DAY = date(2026, 12, 1)
SCOPE = frozenset({"NW4"})


def _patch_subprocess(monkeypatch: pytest.MonkeyPatch, script: str) -> None:
    real_popen = subprocess.Popen

    def fake_popen(command, *args, **kwargs):
        output_path = command[command.index("--output") + 1]
        return real_popen(
            [sys.executable, "-c", script, output_path],
            *args,
            **kwargs,
        )

    monkeypatch.setenv("GERP_RPA_DISPLAY_MODE", "direct")
    monkeypatch.setattr(gerp_worker.subprocess, "Popen", fake_popen)


def test_collect_enforces_timeout_when_subprocess_emits_partial_line_without_newline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_subprocess(
        monkeypatch,
        (
            "import sys, time; "
            "sys.stdout.write('partial-without-newline'); "
            "sys.stdout.flush(); time.sleep(5)"
        ),
    )
    started = time.monotonic()
    with pytest.raises(gerp_worker.CollectionError, match="gerp_runtime_timeout"):
        gerp_worker.collect(DAY, DAY, SCOPE, timeout=1)
    elapsed = time.monotonic() - started
    assert elapsed < 2.5


def test_collect_enforces_cancellation_when_subprocess_emits_partial_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_subprocess(
        monkeypatch,
        (
            "import sys, time; "
            "sys.stdout.write('partial'); "
            "sys.stdout.flush(); time.sleep(5)"
        ),
    )
    started = time.monotonic()
    calls = 0

    def is_cancelled() -> bool:
        nonlocal calls
        calls += 1
        return calls >= 2

    with pytest.raises(gerp_worker.CollectionCancelled, match="gerp_cancelled_by_user"):
        gerp_worker.collect(DAY, DAY, SCOPE, timeout=5, is_cancelled=is_cancelled)
    elapsed = time.monotonic() - started
    assert elapsed < 2.5


def test_collect_parses_fragmented_progress_and_eof_without_newline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    doc = {
        "schema_version": VERSION,
        "status": "sem_holds",
        "filtros": {
            "receipt_date_inicio": DAY.isoformat(),
            "receipt_date_fim": DAY.isoformat(),
            "outgoing_status": "Hold",
        },
        "organizacoes": [
            {
                "organizacao": "NW4",
                "total_registros": 0,
                "sha256_tsv": "0" * 64,
                "hold_conferido": None,
            }
        ],
        "total_registros": 0,
        "holds": [],
    }
    script = (
        "import json, pathlib, sys, time\n"
        'sys.stdout.write(\'GERP_PROGRESS {"stage":"sso",\')\n'
        "sys.stdout.flush()\n"
        "time.sleep(0.05)\n"
        "sys.stdout.write('\"percent\":25}\\n')\n"
        "sys.stdout.flush()\n"
        'sys.stdout.write(\'GERP_PROGRESS {"stage":"validating","percent":92}\')\n'
        "sys.stdout.flush()\n"
        f"pathlib.Path(sys.argv[1]).write_text(json.dumps({doc!r}), encoding='utf-8')\n"
    )
    _patch_subprocess(monkeypatch, script)
    updates: list[ProgressUpdate] = []
    result, _ = gerp_worker.collect(
        DAY, DAY, SCOPE, timeout=5, on_progress=updates.append
    )
    assert result["status"] == "sem_holds"
    assert updates == [
        ProgressUpdate(stage="sso", percent=25),
        ProgressUpdate(stage="validating", percent=92),
    ]


def test_terminate_process_group_kills_descendant_ignoring_sigterm(
    tmp_path: Path,
) -> None:
    pid_file = tmp_path / "descendant.pid"
    child_code = (
        "import os, pathlib, signal, sys, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "pathlib.Path(sys.argv[1]).write_text(str(os.getpid()), encoding='utf-8')\n"
        "time.sleep(30)\n"
    )
    leader_code = (
        "import signal, subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]])\n"
        "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
        "time.sleep(30)\n"
    )
    leader = subprocess.Popen(
        [sys.executable, "-c", leader_code, child_code, str(pid_file)],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    deadline = time.monotonic() + 5.0
    while not pid_file.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert pid_file.exists()
    descendant_pid = int(pid_file.read_text(encoding="utf-8").strip())

    gerp_worker._terminate_process_group(leader)
    assert not gerp_worker._process_group_alive(leader.pid)
    try:
        stat = Path(f"/proc/{descendant_pid}/stat").read_text(encoding="utf-8")
        state = stat.rsplit(")", 1)[1].split()[0]
        assert state == "Z"
    except FileNotFoundError:
        pass


@pytest.mark.parametrize("env_name", ["homologation", "production"])
def test_worker_entrypoint_starts_with_compose_env_in_homologation_and_production(
    env_name: str,
) -> None:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(ROOT / "backend"),
        "SYNERGIA_ENV": env_name,
        "SYNERGIA_ENTRYPOINT_MODE": "worker",
        "PGHOST": "postgres",
        "PGPORT": "5432",
        "PGDATABASE": "synergia",
        "PGUSER": "synergia_app",
        "PGPASSWORD": "strong-homolog-db-password-242",
        "GERP_RPA_ENABLED": "true",
        "GERP_RPA_SSO_FILE": "/run/synergia-gerp-rpa/.env",
        "GERP_RPA_DISPLAY_MODE": "isolated",
    }
    assert validate_worker_environment(env) == env_name
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/container_entrypoint.py"),
            sys.executable,
            "-c",
            "import os; print(os.environ['DATABASE_URL'])",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "host=postgres" in result.stdout

    weak_env = dict(env, PGPASSWORD="synergia-local-only")
    with pytest.raises(ValueError, match="local development default"):
        validate_worker_environment(weak_env)
