from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import compile_python_locks, security_release  # noqa: E402


def _build_synthetic_wheel(
    directory: Path, name: str = "synlockprobe", version: str = "1.0.0"
) -> tuple[Path, str]:
    wheel_path = directory / f"{name}-{version}-py3-none-any.whl"
    dist_info = f"{name}-{version}.dist-info"
    with zipfile.ZipFile(wheel_path, "w") as zf:
        zf.writestr(f"{name}/__init__.py", "__version__ = '1.0.0'\n")
        zf.writestr(
            f"{dist_info}/METADATA",
            f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n",
        )
        zf.writestr(
            f"{dist_info}/WHEEL",
            "Wheel-Version: 1.0\nGenerator: synthetic\n"
            "Root-Is-Purelib: true\nTag: py3-none-any\n",
        )
        zf.writestr(f"{dist_info}/RECORD", "")
    digest = hashlib.sha256(wheel_path.read_bytes()).hexdigest()
    return wheel_path, digest


def test_all_target_python_lockfiles_are_valid_pinned_and_hashed() -> None:
    summary = compile_python_locks.verify_all_locks()
    assert summary["requirements-py314.lock"] >= 25
    assert summary["requirements-py312.lock"] >= 25
    assert summary["requirements-dev-py312.lock"] >= 40
    assert summary["requirements-dev-py312-win.lock"] >= 40
    assert summary["requirements-ai-poc-py312.lock"] >= 10
    assert summary["requirements-security-py312.lock"] >= 60

    win_locked = compile_python_locks.parse_hashed_lockfile(
        ROOT / "backend/requirements-dev-py312-win.lock"
    )
    assert "uvloop" not in win_locked
    assert {"colorama", "tzdata", "fastapi", "pytest", "ruff"} <= set(win_locked)

    poc_locked = compile_python_locks.parse_hashed_lockfile(
        ROOT / "backend/requirements-ai-poc-py312.lock"
    )
    assert {"jsonschema", "openpyxl", "pydantic", "pydantic-core"} <= set(poc_locked)


def test_dockerfiles_and_ci_install_python_exclusively_with_require_hashes() -> None:
    for rel_path in ("backend/Dockerfile", "backend/Dockerfile.performance"):
        text = (ROOT / rel_path).read_text(encoding="utf-8")
        assert "--require-hashes -r requirements-py314.lock" in text
        assert "python -m pip check" in text
        assert "-r requirements.txt" not in text

    ci_text = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "pip install --require-hashes -r requirements-dev-py312.lock" in ci_text
    assert (
        "pip install --require-hashes -r backend/requirements-ai-poc-py312.lock"
        in ci_text
    )
    assert (
        "pip install --require-hashes -r backend/requirements-dev-py312.lock"
        in ci_text
    )
    assert (
        "pip install --require-hashes -r backend/requirements-security-py312.lock"
        in ci_text
    )
    assert "pip install -r requirements-dev.txt" not in ci_text
    assert "pip install -r backend/requirements-dev.txt" not in ci_text
    assert "pip-audit --no-deps --disable-pip -r backend/requirements-py314.lock" in (
        ci_text
    )
    assert (
        "pip-audit --no-deps --disable-pip -r backend/requirements-dev-py312.lock"
        in ci_text
    )
    assert (
        "pip-audit --no-deps --disable-pip -r backend/requirements-dev-py312-win.lock"
        in ci_text
    )
    assert (
        "pip-audit --no-deps --disable-pip -r backend/requirements-security-py312.lock"
        in ci_text
    )
    assert "--output-name python-py312-win-dependency-report.json" in ci_text
    assert "--output-name python-py312-security-dependency-report.json" in ci_text
    assert "run_ai_quality_explanation.py --freeze" in ci_text
    assert "requirements-dev-py312-win.lock" in ci_text
    assert (
        "python scripts/security_release.py sbom --backend-image synergia-backend:local"
        in ci_text
    )
    assert "npm audit --prefix web --omit=dev --json" in ci_text
    assert "npm audit --prefix web --json" in ci_text
    assert "--output-name node-dev-dependency-report.json" in ci_text


def test_local_and_poc_docs_use_hashed_locks_and_preserve_windows_path() -> None:
    for rel_path in (
        "README.md",
        "backend/README.md",
        "docs/local-environment.md",
        "docs/ai-poc-foundation.md",
        "docs/ai-quality-explanation.md",
    ):
        text = (ROOT / rel_path).read_text(encoding="utf-8")
        assert "--require-hashes" in text, f"{rel_path} must use --require-hashes"
        assert "pip check" in text, f"{rel_path} must verify with pip check"
        assert "pip install -r requirements-dev.txt" not in text
        assert "pip install -r backend/requirements-dev.txt" not in text

    local_env = (ROOT / "docs/local-environment.md").read_text(encoding="utf-8")
    assert "requirements-dev-py312-win.lock" in local_env
    assert "uvloop" in local_env
    assert "pip-compile" not in local_env

    for poc_doc in ("docs/ai-poc-foundation.md", "docs/ai-quality-explanation.md"):
        poc_text = (ROOT / poc_doc).read_text(encoding="utf-8")
        assert "backend/requirements-ai-poc-py312.lock" in poc_text


def test_ai_poc_lock_covers_every_third_party_import_in_poc_scripts() -> None:
    import ast

    poc_locked = set(
        compile_python_locks.parse_hashed_lockfile(
            ROOT / "backend/requirements-ai-poc-py312.lock"
        )
    )
    stdlib = set(sys.stdlib_module_names)
    local_modules = {p.stem for p in (ROOT / "scripts").glob("*.py")} | {
        "app",
        "scripts",
    }
    scripts_to_check = (
        "scripts/run_ai_poc.py",
        "scripts/ai_poc_foundation.py",
        "scripts/run_ai_quality_explanation.py",
        "scripts/ai_quality_explanation.py",
        "scripts/ai_quality_core.py",
        "scripts/ai_quality_diagnosis.py",
        "scripts/render_ai_quality_explanation.py",
    )
    missing: set[str] = set()
    for rel_path in scripts_to_check:
        tree = ast.parse((ROOT / rel_path).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module.split(".")[0]]
            else:
                continue
            for mod in names:
                if mod in stdlib or mod in local_modules:
                    continue
                if compile_python_locks.normalize_package_name(mod) not in poc_locked:
                    missing.add(f"{rel_path}:{mod}")
    assert not missing, f"AI PoC lock missing imported third-party modules: {missing}"


def test_lock_verifier_rejects_unpinned_missing_hash_and_warnings(
    tmp_path: Path,
) -> None:
    unpinned = tmp_path / "unpinned.lock"
    unpinned.write_text("fastapi>=0.141,<0.142\n", encoding="utf-8")
    with pytest.raises(ValueError, match="not strictly pinned"):
        compile_python_locks.parse_hashed_lockfile(unpinned)

    no_hash = tmp_path / "no-hash.lock"
    no_hash.write_text("fastapi==0.141.1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing sha256 hashes"):
        compile_python_locks.parse_hashed_lockfile(no_hash)

    bad_hash = tmp_path / "bad-hash.lock"
    bad_hash.write_text(
        "fastapi==0.141.1 \\\n    --hash=sha256:not-a-valid-hex-digest\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="invalid or missing sha256 hashes"):
        compile_python_locks.parse_hashed_lockfile(bad_hash)

    with_warning = tmp_path / "warn.lock"
    with_warning.write_text(
        "# WARNING: pip was not pinned\n"
        f"fastapi==0.141.1 \\\n    --hash=sha256:{'a' * 64}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="pip-compile warning"):
        compile_python_locks.parse_hashed_lockfile(with_warning)


def test_real_pip_require_hashes_rejects_tampered_hash_and_missing_package(
    tmp_path: Path,
) -> None:
    wheel_dir = tmp_path / "wheels"
    wheel_dir.mkdir()
    _, real_hash = _build_synthetic_wheel(wheel_dir)

    valid_lock = tmp_path / "valid.lock"
    valid_lock.write_text(
        f"synlockprobe==1.0.0 \\\n    --hash=sha256:{real_hash}\n",
        encoding="utf-8",
    )
    target_dir = tmp_path / "site-valid"
    ok = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-index",
            "--no-deps",
            "--find-links",
            str(wheel_dir),
            "--require-hashes",
            "--target",
            str(target_dir),
            "-r",
            str(valid_lock),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok.returncode == 0, ok.stderr or ok.stdout
    assert (target_dir / "synlockprobe" / "__init__.py").is_file()

    # Tampered SHA-256 hash must fail installation
    tampered_hash = ("0" if real_hash[0] != "0" else "1") + real_hash[1:]
    tampered_lock = tmp_path / "tampered.lock"
    tampered_lock.write_text(
        f"synlockprobe==1.0.0 \\\n    --hash=sha256:{tampered_hash}\n",
        encoding="utf-8",
    )
    tampered = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-index",
            "--no-deps",
            "--find-links",
            str(wheel_dir),
            "--require-hashes",
            "--target",
            str(tmp_path / "site-tampered"),
            "-r",
            str(tampered_lock),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert tampered.returncode != 0
    assert "DO NOT MATCH THE HASHES" in (tampered.stderr + tampered.stdout)

    # Missing package must fail installation
    missing_lock = tmp_path / "missing.lock"
    missing_lock.write_text(
        f"synlockprobe==1.0.0 \\\n    --hash=sha256:{real_hash}\n"
        f"missingpkg==9.9.9 \\\n    --hash=sha256:{'b' * 64}\n",
        encoding="utf-8",
    )
    missing = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-index",
            "--no-deps",
            "--find-links",
            str(wheel_dir),
            "--require-hashes",
            "--target",
            str(tmp_path / "site-missing"),
            "-r",
            str(missing_lock),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert missing.returncode != 0


def test_security_release_sbom_and_scoped_python_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(security_release, "EVIDENCE", tmp_path)
    sbom = security_release.generate_sbom()
    container_names = {
        c["name"] for c in sbom["components"] if c["type"] == "container"
    }
    assert any("python" in name for name in container_names)

    required_py = {
        c["name"]
        for c in sbom["components"]
        if c["purl"].startswith("pkg:pypi/") and c["scope"] == "required"
    }
    optional_py = {
        c["name"]
        for c in sbom["components"]
        if c["purl"].startswith("pkg:pypi/") and c["scope"] == "optional"
    }
    assert len(required_py) == 34
    assert "fastapi" in required_py
    assert "httpx" in required_py
    assert "pytest" not in required_py
    assert "ruff" not in required_py
    assert "pip-audit" not in required_py
    assert {"pytest", "ruff", "pip-audit"} <= optional_py

    raw_audit = tmp_path / "pip-audit.json"
    raw_audit.write_text(
        json.dumps(
            {"dependencies": [{"name": "fastapi", "version": "0.141.1", "vulns": []}]}
        ),
        encoding="utf-8",
    )
    report = security_release.normalize_audit(
        raw_audit,
        "python",
        scope="runtime",
        target="py314-alpine",
        output_name="python-py314-runtime-dependency-report.json",
    )
    assert report["scope"] == "runtime"
    assert report["target"] == "py314-alpine"
    assert report["findings"] == []
    assert (tmp_path / "python-py314-runtime-dependency-report.json").is_file()

    node_dev_raw = tmp_path / "node-dev.json"
    node_dev_raw.write_text(
        json.dumps(
            {
                "vulnerabilities": {
                    "glob": {"severity": "moderate"},
                }
            }
        ),
        encoding="utf-8",
    )
    node_dev_report = security_release.normalize_audit(
        node_dev_raw,
        "node",
        scope="dev",
        target="web-dev",
        output_name="node-dev-dependency-report.json",
    )
    assert node_dev_report["scope"] == "dev"
    assert node_dev_report["target"] == "web-dev"
    assert len(node_dev_report["findings"]) == 1
    assert node_dev_report["findings"][0]["severity"] == "moderate"
    assert (tmp_path / "node-dev-dependency-report.json").is_file()


def test_sbom_image_inspection_rejects_divergent_packages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeResult:
        returncode = 0
        stdout = json.dumps({"fastapi": "0.141.1", "pytest": "9.2.0"})
        stderr = ""

    monkeypatch.setattr(
        security_release.subprocess, "run", lambda *a, **k: FakeResult()
    )
    with pytest.raises(ValueError, match="diverge from requirements-py314.lock"):
        security_release.inspect_backend_image_packages("synergia-backend:fake")


def test_security_lock_audit_blocks_high_finding_without_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(security_release, "EVIDENCE", tmp_path)
    raw_security_audit = tmp_path / "pip-audit-security.json"
    raw_security_audit.write_text(
        json.dumps(
            {
                "dependencies": [
                    {
                        "name": "cyclonedx-python-lib",
                        "version": "11.13.0",
                        "vulns": [{"id": "GHSA-SYNTHETIC-SEC-TOOL-202"}],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="GHSA-SYNTHETIC-SEC-TOOL-202"):
        security_release.normalize_audit(
            raw_security_audit,
            "python",
            scope="build",
            target="py312-security",
            output_name="python-py312-security-dependency-report.json",
        )
    published = json.loads(
        (tmp_path / "python-py312-security-dependency-report.json").read_text(
            encoding="utf-8"
        )
    )
    assert published["scope"] == "build"
    assert published["target"] == "py312-security"
    assert published["findings"][0]["component"] == "cyclonedx-python-lib"
