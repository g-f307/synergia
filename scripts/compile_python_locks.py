#!/usr/bin/env python3
"""Deterministic Python lockfile compiler and structural verifier (Issue #202).

Uses a pinned pip-tools version per target Python environment so runtime
(Python 3.14 Alpine) and CI/local (Python 3.12) resolve exact versions and
SHA-256 hashes without relying on local caches.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
PIP_TOOLS_VERSION = "7.7.0"
CUSTOM_COMPILE_COMMAND = "python scripts/compile_python_locks.py --compile"

PACKAGE_PIN_RE = re.compile(
    r"^([A-Za-z0-9][A-Za-z0-9._-]*)\s*==\s*([A-Za-z0-9.+!_-]+)(?:\s*;.*)?$"
)
HASH_RE = re.compile(r"--hash=sha256:([0-9a-f]{64})\b")
INTENT_PKG_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)")


@dataclass(frozen=True)
class LockTarget:
    name: str
    image: str
    source: str
    lockfile: str
    scope: str
    allow_unsafe: bool = False
    cross_platform: bool = False


LOCK_TARGETS: tuple[LockTarget, ...] = (
    LockTarget(
        name="py314-alpine",
        image="docker.io/library/python:3.14-alpine",
        source="requirements.txt",
        lockfile="requirements-py314.lock",
        scope="runtime",
    ),
    LockTarget(
        name="py312-runtime",
        image="docker.io/library/python:3.12-slim",
        source="requirements.txt",
        lockfile="requirements-py312.lock",
        scope="runtime",
    ),
    LockTarget(
        name="py312-dev",
        image="docker.io/library/python:3.12-slim",
        source="requirements-dev.txt",
        lockfile="requirements-dev-py312.lock",
        scope="dev",
    ),
    LockTarget(
        name="py312-dev-win",
        image="docker.io/library/python:3.12-slim",
        source="requirements-dev-win.txt",
        lockfile="requirements-dev-py312-win.lock",
        scope="dev",
        cross_platform=True,
    ),
    LockTarget(
        name="py312-ai-poc",
        image="docker.io/library/python:3.12-slim",
        source="requirements-ai-poc.txt",
        lockfile="requirements-ai-poc-py312.lock",
        scope="dev",
        cross_platform=True,
    ),
    LockTarget(
        name="py312-security",
        image="docker.io/library/python:3.12-slim",
        source="requirements-security.txt",
        lockfile="requirements-security-py312.lock",
        scope="dev",
        allow_unsafe=True,
    ),
)

LINUX_ONLY_PACKAGES = frozenset({"uvloop"})


def normalize_package_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def collect_intent_packages(source_path: Path) -> set[str]:
    packages: set[str] = set()
    for raw_line in source_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("-r "):
            included = source_path.parent / line[3:].strip()
            packages |= collect_intent_packages(included)
            continue
        if line.startswith("-"):
            continue
        match = INTENT_PKG_RE.match(line)
        if match:
            packages.add(normalize_package_name(match.group(1)))
    return packages


def parse_hashed_lockfile(lock_path: Path) -> dict[str, tuple[str, list[str]]]:
    """Parse a pip-compile hashed lockfile and reject unpinned/unhashed entries."""
    if not lock_path.is_file():
        raise ValueError(f"Missing lockfile: {lock_path}")

    entries: dict[str, tuple[str, list[str]]] = {}
    logical_lines: list[str] = []
    buffer = ""
    for line_no, raw_line in enumerate(
        lock_path.read_text(encoding="utf-8").splitlines(), 1
    ):
        stripped = raw_line.strip()
        if stripped.startswith("# WARNING:"):
            raise ValueError(
                f"{lock_path.name}:{line_no}: contains pip-compile warning"
            )
        if not stripped or stripped.startswith("#"):
            if buffer:
                logical_lines.append(buffer)
                buffer = ""
            continue
        if stripped.endswith("\\"):
            buffer += " " + stripped[:-1].strip()
        else:
            buffer += " " + stripped
            logical_lines.append(buffer.strip())
            buffer = ""
    if buffer:
        logical_lines.append(buffer.strip())

    for entry in logical_lines:
        parts = entry.split("--hash=")
        spec = parts[0].strip()
        if spec.startswith("-"):
            raise ValueError(
                f"{lock_path.name}: unexpected pip option in lockfile: {spec}"
            )
        match = PACKAGE_PIN_RE.match(spec)
        if not match:
            raise ValueError(
                f"{lock_path.name}: requirement is not strictly pinned with ==: {spec}"
            )
        pkg_name = normalize_package_name(match.group(1))
        version = match.group(2)
        hashes = HASH_RE.findall(entry)
        if not hashes or len(hashes) != len(parts) - 1:
            raise ValueError(
                f"{lock_path.name}: invalid or missing sha256 hashes for {pkg_name}"
            )
        if pkg_name in entries:
            raise ValueError(
                f"{lock_path.name}: duplicate package entry: {pkg_name}"
            )
        entries[pkg_name] = (version, hashes)

    if not entries:
        raise ValueError(f"{lock_path.name}: lockfile contains no packages")
    return entries


def verify_all_locks(backend_dir: Path = BACKEND) -> dict[str, int]:
    summary: dict[str, int] = {}
    for target in LOCK_TARGETS:
        source_path = backend_dir / target.source
        lock_path = backend_dir / target.lockfile
        intent = collect_intent_packages(source_path)
        locked = parse_hashed_lockfile(lock_path)
        missing = sorted(intent - set(locked))
        if missing:
            raise ValueError(
                f"{target.lockfile}: missing direct requirements from "
                f"{target.source}: {', '.join(missing)}"
            )
        if target.cross_platform:
            non_portable = sorted(LINUX_ONLY_PACKAGES & set(locked))
            if non_portable:
                raise ValueError(
                    f"{target.lockfile}: contains OS-specific packages: "
                    f"{', '.join(non_portable)}"
                )
        summary[target.lockfile] = len(locked)
    return summary


def compile_target(target: LockTarget, backend_dir: Path = BACKEND) -> None:
    flags = [
        "--generate-hashes",
        "--no-emit-index-url",
        "--strip-extras",
    ]
    if target.allow_unsafe:
        flags.append("--allow-unsafe")
    inner_cmd = (
        f"python -m pip install --no-cache-dir -q pip-tools=={PIP_TOOLS_VERSION} "
        f"&& pip-compile {' '.join(flags)} -o /tmp/{target.lockfile} {target.source} "
        f">/dev/null && cat /tmp/{target.lockfile}"
    )
    completed = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "-e",
            f"CUSTOM_COMPILE_COMMAND={CUSTOM_COMPILE_COMMAND}",
            "-v",
            f"{backend_dir}:/work:ro",
            "-w",
            "/work",
            target.image,
            "sh",
            "-c",
            inner_cmd,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"Failed compiling {target.lockfile} ({target.image}): "
            f"{completed.stderr or completed.stdout}"
        )
    (backend_dir / target.lockfile).write_text(completed.stdout, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Compile or verify hashed Python lockfiles for Synergia."
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--verify",
        action="store_true",
        help="Verify all lockfiles are pinned, hashed, and cover intent files.",
    )
    group.add_argument(
        "--compile",
        action="store_true",
        help="Recompile lockfiles via Docker using pinned pip-tools.",
    )
    parser.add_argument(
        "--target",
        choices=[t.name for t in LOCK_TARGETS],
        default=None,
        help="Optional single target name when compiling.",
    )
    args = parser.parse_args()
    try:
        if args.compile:
            selected = [
                t
                for t in LOCK_TARGETS
                if args.target is None or t.name == args.target
            ]
            for target in selected:
                print(f"Compiling {target.lockfile} using {target.image}...")
                compile_target(target)
        summary = verify_all_locks()
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"python lock verification failed: {exc}", file=sys.stderr)
        return 1
    for name, count in summary.items():
        print(f"verified {name}: {count} pinned packages with sha256 hashes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
