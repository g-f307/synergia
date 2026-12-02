"""Unit tests for non-blocking stdout supervision in GERP worker."""

from __future__ import annotations

import subprocess
import sys
import time
from datetime import date

import pytest

from app import gerp_worker
from app.gerp_rpa_contract import VERSION, ProgressUpdate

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
