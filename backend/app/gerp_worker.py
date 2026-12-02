"""Linux worker for scheduled and manual GERP RPA runs with real-time progress."""

from __future__ import annotations

import argparse
import codecs
import json
import logging
import os
import select
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import psycopg

from app.gerp_rpa_contract import (
    MAX_BYTES,
    ProgressUpdate,
    parse_progress_line,
    validate,
)
from app.gerp_rpa_repository import GerpDelegationError, GerpRpaRepository

ROOT = Path(__file__).resolve().parents[2]
LOCK = (242, 1)
DEFAULT_POLL_SECONDS = 15
DEFAULT_TIMEOUT_SECONDS = 1800
LOGGER = logging.getLogger(__name__)


class CollectionError(RuntimeError):
    """Sanitized operational failure code for GERP RPA execution."""


class CollectionCancelled(RuntimeError):
    """Raised when the active GERP run was cancelled by the user."""


def _process_group_alive(pgid: int) -> bool:
    proc = Path("/proc")
    if proc.is_dir():
        for entry in proc.iterdir():
            if not entry.name.isdigit():
                continue
            try:
                stat = (entry / "stat").read_text(encoding="utf-8")
                fields = stat.rsplit(")", 1)[1].split()
                state, pgrp = fields[0], int(fields[2])
                if pgrp == pgid and state != "Z":
                    return True
            except (OSError, ValueError, IndexError):
                continue
        return False
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False


def _terminate_process_group(child: subprocess.Popen[bytes]) -> None:
    pgid = child.pid
    try:
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        child.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        child.wait()

    grace_deadline = time.monotonic() + 1.5
    while _process_group_alive(pgid) and time.monotonic() < grace_deadline:
        time.sleep(0.05)

    if _process_group_alive(pgid):
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            return
        kill_deadline = time.monotonic() + 2.0
        while _process_group_alive(pgid) and time.monotonic() < kill_deadline:
            time.sleep(0.05)


def collect(
    start: date,
    end: date,
    expected: frozenset[str],
    timeout: int,
    on_progress: Callable[[ProgressUpdate], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> tuple[dict[str, Any], str]:
    with (
        tempfile.TemporaryDirectory(prefix="gerp-rpa-out-") as out_dir,
        tempfile.TemporaryDirectory(prefix="gerp-rpa-dl-") as dl_dir,
    ):
        output = Path(out_dir) / "wip-check.json"
        command = [
            "node",
            str(ROOT / "integrations/gerp-rpa/src/web.cjs"),
            "--desktop",
            "--todas",
            "--inicio",
            start.isoformat(),
            "--fim",
            end.isoformat(),
            "--downloads",
            dl_dir,
            "--output",
            str(output),
            "--responsabilidades",
            *sorted(expected),
        ]
        if os.getenv("GERP_RPA_DISPLAY_MODE", "isolated") == "isolated":
            command.insert(
                0, str(ROOT / "integrations/gerp-rpa/src/isolated-session.sh")
            )
        environment = {
            key: value
            for key, value in os.environ.items()
            if key
            in {
                "PATH",
                "HOME",
                "DISPLAY",
                "WAYLAND_DISPLAY",
                "XAUTHORITY",
                "LANG",
                "LC_ALL",
                "JAVA_HOME",
                "DBUS_SESSION_BUS_ADDRESS",
                "TMPDIR",
                "LD_LIBRARY_PATH",
                "PLAYWRIGHT_BROWSERS_PATH",
                "GERP_ITW_PUBLISHER_STORE",
                "GERP_RPA_SSO_FILE",
                "GERP_RPA_PYTHON",
            }
            or key.startswith("XDG_")
        }
        environment["GERP_RPA_DOWNLOADS"] = dl_dir
        deadline = time.monotonic() + timeout
        recent_messages: list[str] = []

        def _consume_line(raw_line: str) -> None:
            nonlocal recent_messages
            line = raw_line.rstrip("\r")
            update = parse_progress_line(line)
            if update is not None:
                if on_progress is not None:
                    on_progress(update)
            else:
                stripped = line.strip()
                if (
                    stripped
                    and "dbus-daemon" not in stripped
                    and "xfconfd" not in stripped
                    and "A connection to the bus" not in stripped
                ):
                    recent_messages.append(stripped[:200])
                    recent_messages = recent_messages[-5:]

        try:
            with subprocess.Popen(
                command,
                env=environment,
                cwd=ROOT,
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,
            ) as child:
                try:
                    assert child.stdout is not None
                    stdout_fd = child.stdout.fileno()
                    os.set_blocking(stdout_fd, False)
                    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
                    pending_text = ""
                    last_cancel_check = 0.0
                    eof = False

                    def _drain_pending_lines(*, final: bool = False) -> None:
                        nonlocal pending_text
                        while "\n" in pending_text:
                            line, pending_text = pending_text.split("\n", 1)
                            _consume_line(line)
                        if final and pending_text:
                            _consume_line(pending_text)
                            pending_text = ""

                    while not eof:
                        now = time.monotonic()
                        if now > deadline:
                            raise subprocess.TimeoutExpired(command, timeout)
                        if is_cancelled is not None and now - last_cancel_check >= 0.5:
                            last_cancel_check = now
                            if is_cancelled():
                                raise CollectionCancelled("gerp_cancelled_by_user")
                        wait_slice = max(0.05, min(0.5, deadline - now))
                        ready, _, _ = select.select([stdout_fd], [], [], wait_slice)
                        if ready:
                            try:
                                chunk = os.read(stdout_fd, 4096)
                            except BlockingIOError:
                                continue
                            if not chunk:
                                pending_text += decoder.decode(b"", final=True)
                                _drain_pending_lines(final=True)
                                eof = True
                                break
                            pending_text += decoder.decode(chunk)
                            _drain_pending_lines()
                        elif child.poll() is not None:
                            while True:
                                try:
                                    chunk = os.read(stdout_fd, 4096)
                                except BlockingIOError:
                                    break
                                if not chunk:
                                    break
                                pending_text += decoder.decode(chunk)
                                _drain_pending_lines()
                            pending_text += decoder.decode(b"", final=True)
                            _drain_pending_lines(final=True)
                            break
                    remaining = max(0.5, deadline - time.monotonic())
                    status = child.wait(timeout=remaining)
                except BaseException as exc:
                    _terminate_process_group(child)
                    if isinstance(exc, subprocess.TimeoutExpired):
                        raise CollectionError("gerp_runtime_timeout") from None
                    raise
            if is_cancelled is not None and is_cancelled():
                raise CollectionCancelled("gerp_cancelled_by_user")
            if status or not output.is_file():
                if recent_messages:
                    LOGGER.warning(
                        "gerp_runtime_detail: %s", " || ".join(recent_messages)
                    )
                raise CollectionError("gerp_runtime_failed")
            with output.open("rb") as stream:
                payload = stream.read(MAX_BYTES + 1)
            if len(payload) > MAX_BYTES:
                raise CollectionError("gerp_batch_limit")
            return validate(json.loads(payload), start, end, expected)
        except CollectionCancelled:
            raise
        except ValueError:
            raise CollectionError("gerp_batch_invalid") from None
        except OSError:
            raise CollectionError("gerp_runtime_failed") from None


def process_one(
    repo: GerpRpaRepository,
    database_url: str,
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
    collector: Callable[..., tuple[dict[str, Any], str]] = collect,
) -> str:
    with psycopg.connect(database_url, autocommit=True) as lock_conn:
        if not lock_conn.execute(
            "SELECT pg_try_advisory_lock(%s, %s)", LOCK
        ).fetchone()[0]:
            return "busy"
        repo.fail_interrupted_runs()
        repo.enqueue_due_scheduled_runs()
        job = repo.claim_next_queued_run()
        if job is None:
            return "idle"
        run_id = job["id"]
        organization_id = job["organization_id"]
        actor_id = job["requested_by"]
        expected = frozenset(job["responsibilities"])
        try:
            kwargs: dict[str, Any] = {
                "on_progress": lambda update: repo.update_progress(run_id, update)
            }
            if collector is collect:
                kwargs["is_cancelled"] = lambda: repo.is_run_cancelled(run_id)
            document, fingerprint = collector(
                job["from_date"],
                job["to_date"],
                expected,
                timeout,
                **kwargs,
            )
            if repo.is_run_cancelled(run_id):
                return "cancelled"
            repo.update_progress(
                run_id,
                ProgressUpdate(
                    stage="publishing",
                    percent=96,
                    completed_organizations=len(expected),
                    total_organizations=len(expected),
                ),
            )
            saved = repo.complete_run(
                run_id, organization_id, actor_id, document, fingerprint
            )
            return "completed" if saved else "cancelled"
        except CollectionCancelled:
            LOGGER.info("gerp_rpa_cancelled")
            return "cancelled"
        except (CollectionError, GerpDelegationError) as exc:
            if repo.is_run_cancelled(run_id):
                return "cancelled"
            repo.fail_run(run_id, organization_id, actor_id, str(exc))
            raise CollectionError(str(exc)) from None


def _bounded_int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.getenv(name)
    value = default if raw is None or not raw.strip() else int(raw)
    if not minimum <= value <= maximum:
        raise ValueError(name)
    return value


def _stop(signum: int, _frame: Any) -> None:
    raise SystemExit(128 + signum)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    signal.signal(signal.SIGTERM, _stop)
    if os.getenv("GERP_RPA_ENABLED", "false").strip().lower() != "true":
        LOGGER.info("gerp_rpa_disabled")
        return 0
    try:
        db = os.environ["DATABASE_URL"]
        sso = Path(os.environ["GERP_RPA_SSO_FILE"])
        poll = _bounded_int("GERP_RPA_POLL_SECONDS", DEFAULT_POLL_SECONDS, 5, 3600)
        timeout = _bounded_int(
            "GERP_RPA_TIMEOUT_SECONDS", DEFAULT_TIMEOUT_SECONDS, 60, 7200
        )
        display_mode = os.getenv("GERP_RPA_DISPLAY_MODE", "isolated")
        sso_stat = sso.stat()
        bad_mode = (
            bool(sso_stat.st_mode & 0o077)
            if sso_stat.st_uid == os.getuid()
            else bool(sso_stat.st_mode & 0o022)
        )
        if (
            not sso.is_absolute()
            or not sso.is_file()
            or sso.resolve().is_relative_to(ROOT)
            or bad_mode
            or not os.access(sso, os.R_OK)
            or display_mode not in {"isolated", "desktop"}
            or (display_mode == "desktop" and not os.getenv("DISPLAY"))
        ):
            raise ValueError("runtime")
    except (KeyError, ValueError, OSError):
        LOGGER.error("gerp_rpa_configuration")
        return 1

    repo = GerpRpaRepository(db)
    while True:
        try:
            result = process_one(repo, db, timeout=timeout)
            if result == "completed":
                LOGGER.info("gerp_rpa_completed")
        except CollectionError as exc:
            LOGGER.warning("%s", exc)
            if args.once:
                return 1
        except psycopg.Error:
            LOGGER.warning("gerp_rpa_database_failed")
            if args.once:
                return 1
        if args.once:
            return 0
        time.sleep(poll)


if __name__ == "__main__":
    raise SystemExit(main())
