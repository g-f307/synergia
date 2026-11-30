#!/usr/bin/env python3
"""Release-security gates and sanitized evidence generation.

The module intentionally uses the standard library so the policy can be tested
without network access. External scanners feed their normalized findings into
the same blocking policy in CI.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "docs/security-release-policy.json"
EVIDENCE = ROOT / "reports/security"
SEVERITY = {"unknown": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}
SECRET_PATTERNS = {
    "private-key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "github-token": re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b"),
    "aws-access-key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "jwt": re.compile(
        r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"
    ),
}
TEXT_SUFFIXES = {
    ".cfg",
    ".conf",
    ".css",
    ".csv",
    ".dockerfile",
    ".env",
    ".html",
    ".ini",
    ".js",
    ".json",
    ".md",
    ".py",
    ".sh",
    ".sql",
    ".toml",
    ".ts",
    ".txt",
    ".yaml",
    ".yml",
}
IGNORED_PARTS = {
    ".git",
    ".venv",
    "node_modules",
    "coverage",
    "dist",
    "reports",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
}
SAFE_JUNIT_CASE_NAME = re.compile(r"^[A-Za-z0-9_.:/\-[\]]{1,200}$")
SAFE_JUNIT_NUMBER = re.compile(r"^\d+(?:\.\d+)?$")
JUNIT_COUNT_ATTRIBUTES = {"tests", "errors", "failures", "skipped", "time"}
FORBIDDEN_ARTIFACT_PATTERNS = {
    "active-html": re.compile(
        r"(?:<|&lt;)\s*(?:script|iframe|object)\b", re.IGNORECASE
    ),
    "javascript": re.compile(r"\b(?:javascript:|function\s+\w+\s*\()", re.IGNORECASE),
    "authorization": re.compile(
        r"\b(?:authorization|set-cookie)\s*[:=]", re.IGNORECASE
    ),
    "binary-repr": re.compile(
        r"\bb(?:'|&(?:apos|quot);)(?:PK\\x03\\x04|MZ\\x90)", re.IGNORECASE
    ),
}


def _write(name: str, document: dict) -> Path:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    target = EVIDENCE / name
    target.write_text(
        json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return target


def load_policy() -> dict:
    policy = json.loads(POLICY.read_text(encoding="utf-8"))
    if policy.get("schema_version") != 1:
        raise ValueError("unsupported security policy schema")
    return policy


def enforce_findings(document: dict, *, now: datetime | None = None) -> None:
    policy = load_policy()
    threshold = SEVERITY[policy["blocking_severity"]]
    clock = now or datetime.now(UTC)
    exceptions = {item["id"]: item for item in policy.get("exceptions", [])}
    blocked: list[str] = []
    for finding in document.get("findings", []):
        if not finding.get("owner") or finding.get("retest") not in {
            "pending",
            "passed",
        }:
            raise ValueError("security finding lacks owner or retest evidence")
        severity = str(finding.get("severity", "unknown")).lower()
        if SEVERITY.get(severity, 0) < threshold or finding.get("status") == "fixed":
            continue
        exception = exceptions.get(finding.get("id"))
        valid_exception = False
        if exception:
            expires = datetime.fromisoformat(
                exception["expires_at"].replace("Z", "+00:00")
            )
            valid_exception = bool(
                exception.get("owner")
                and exception.get("rationale")
                and exception.get("mitigation")
                and expires > clock
            )
        if not valid_exception:
            blocked.append(f"{finding.get('id', 'unknown')} ({severity})")
    if blocked:
        raise ValueError("blocking security findings: " + ", ".join(blocked))


def _candidate_files(root: Path):
    for path in root.rglob("*"):
        ignored = any(
            part in IGNORED_PARTS
            or part.startswith((".test-tmp", ".pytest-", ".tmp", ".review-tmp"))
            for part in path.parts
        )
        if not path.is_file() or ignored:
            continue
        if path.suffix.lower() in TEXT_SUFFIXES or path.name in {
            "Dockerfile",
            ".env.example",
        }:
            yield path


def scan_secrets(root: Path = ROOT) -> dict:
    findings = []
    for path in _candidate_files(root):
        try:
            content = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for line_number, line in enumerate(content.splitlines(), 1):
            for kind, pattern in SECRET_PATTERNS.items():
                if pattern.search(line):
                    digest = hashlib.sha256(line.encode()).hexdigest()[:12]
                    findings.append(
                        {
                            "id": f"secret:{kind}:{digest}",
                            "severity": "critical",
                            "status": "open",
                            "owner": "security",
                            "retest": "pending",
                            "location": (
                                f"{path.relative_to(root).as_posix()}:{line_number}"
                            ),
                            "kind": kind,
                        }
                    )
    document = {
        "schema_version": 1,
        "scanner": "synergia-secret-scan/1",
        "findings": findings,
    }
    _write("secret-scan.json", document)
    enforce_findings(document)
    return document


LOCK_PIN_RE = re.compile(
    r"^([A-Za-z0-9][A-Za-z0-9._-]*)\s*==\s*([A-Za-z0-9.+!_-]+)"
)
BACKEND_RUNTIME_LOCK = ROOT / "backend/requirements-py314.lock"
BACKEND_DEV_LOCKS = (
    ROOT / "backend/requirements-dev-py312.lock",
    ROOT / "backend/requirements-dev-py312-win.lock",
    ROOT / "backend/requirements-security-py312.lock",
)


def _normalize_pypi_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _parse_lock_packages(lock_path: Path) -> dict[str, str]:
    packages: dict[str, str] = {}
    for raw_line in lock_path.read_text(encoding="utf-8").splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith(("#", "--")):
            continue
        line = stripped.rstrip("\\").strip()
        match = LOCK_PIN_RE.match(line)
        if match:
            packages[_normalize_pypi_name(match.group(1))] = match.group(2)
    return packages


def inspect_backend_image_packages(image_ref: str) -> dict[str, str]:
    """Read installed Python distributions directly from the built backend image."""
    code = (
        "import json; from importlib import metadata; "
        "print(json.dumps({d.metadata['Name']: d.version "
        "for d in metadata.distributions() if d.metadata.get('Name')}))"
    )
    completed = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--entrypoint",
            "python",
            image_ref,
            "-c",
            code,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise ValueError(
            f"failed to inspect Python packages in backend image {image_ref}: "
            f"{(completed.stderr or completed.stdout).strip()}"
        )
    raw = json.loads(completed.stdout)
    installed = {_normalize_pypi_name(k): str(v) for k, v in raw.items()}
    expected = _parse_lock_packages(BACKEND_RUNTIME_LOCK)
    if installed != expected:
        extra = sorted(set(installed) - set(expected))
        missing = sorted(set(expected) - set(installed))
        mismatched = sorted(
            pkg
            for pkg in set(installed) & set(expected)
            if installed[pkg] != expected[pkg]
        )
        raise ValueError(
            "backend image Python packages diverge from requirements-py314.lock "
            f"(extra={extra}, missing={missing}, mismatched={mismatched})"
        )
    return installed


def _component(name: str, version: str, component_type: str, scope: str) -> dict:
    return {"type": component_type, "name": name, "version": version, "scope": scope}


def generate_sbom(*, backend_image: str | None = None) -> dict:
    components: dict[tuple[str, str, str], dict] = {}
    runtime_packages = (
        inspect_backend_image_packages(backend_image)
        if backend_image
        else _parse_lock_packages(BACKEND_RUNTIME_LOCK)
    )
    for name, version in sorted(runtime_packages.items()):
        item = _component(name, version, "library", "required")
        components[("python", name, version)] = item | {
            "purl": f"pkg:pypi/{name}@{version}"
        }
    dev_packages: dict[str, str] = {}
    for lock_path in BACKEND_DEV_LOCKS:
        if lock_path.is_file():
            for name, version in _parse_lock_packages(lock_path).items():
                if name not in runtime_packages and name not in dev_packages:
                    dev_packages[name] = version
    for name, version in sorted(dev_packages.items()):
        item = _component(name, version, "library", "optional")
        components[("python", name, version)] = item | {
            "purl": f"pkg:pypi/{name}@{version}"
        }
    lock = json.loads((ROOT / "web/package-lock.json").read_text(encoding="utf-8"))
    for path, package in lock.get("packages", {}).items():
        if not path.startswith("node_modules/") or not package.get("version"):
            continue
        name = path.removeprefix("node_modules/")
        version = package["version"]
        scope = "optional" if package.get("dev") else "required"
        item = _component(name, version, "library", scope)
        components[("npm", name, version)] = item | {
            "purl": f"pkg:npm/{name}@{version}"
        }
    docker_sources = [
        ROOT / "backend/Dockerfile",
        ROOT / "web/Dockerfile",
        ROOT / "docker-compose.yml",
    ]
    image_pattern = re.compile(r"(?:FROM|image:)\s+([^\s]+)", re.IGNORECASE)
    for source in docker_sources:
        for image in image_pattern.findall(source.read_text(encoding="utf-8")):
            name, _, version = image.partition(":")
            version = version or "latest"
            item = _component(name, version, "container", "required")
            components[("container", name, version)] = item | {
                "purl": f"pkg:docker/{name}@{version}"
            }
    document = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": "urn:uuid:00000000-0000-4000-8000-000000000092",
        "version": 1,
        "metadata": {
            "component": {"type": "application", "name": "synergia"},
            "properties": [
                {
                    "name": "synergia:backend_sbom_source",
                    "value": (
                        f"docker-image:{backend_image}"
                        if backend_image
                        else "lockfile:backend/requirements-py314.lock"
                    ),
                }
            ],
        },
        "components": [components[key] for key in sorted(components)],
    }
    _write("sbom.cdx.json", document)
    return document


def _request(
    url: str,
    *,
    method: str = "GET",
    headers: dict | None = None,
    data: bytes | None = None,
):
    request = urllib.request.Request(
        url, method=method, headers=headers or {}, data=data
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers), error.read()


def run_dast(target: str) -> dict:
    parsed = urllib.parse.urlparse(target)
    authorized = {"127.0.0.1", "localhost", "::1"}
    if parsed.scheme != "http" or parsed.hostname not in authorized:
        raise ValueError(
            "DAST target must be an explicitly disposable loopback HTTP environment"
        )
    base = target.rstrip("/")
    checks = []
    status, headers, body = _request(base + "/health")
    checks.append({"id": "health", "passed": status == 200})
    baseline = {
        "content-security-policy",
        "x-content-type-options",
        "x-frame-options",
        "referrer-policy",
        "cache-control",
    }
    checks.append(
        {
            "id": "security-headers",
            "passed": baseline <= {key.lower() for key in headers},
        }
    )
    payloads = {
        "xss": "<script>synergia-probe</script>",
        "sql-injection": "' UNION SELECT 'synergia-probe' --",
        "command-injection": "; id synergia-probe",
        "html-injection": "<img src=x alt=synergia-probe>",
    }
    for threat, value in payloads.items():
        query = urllib.parse.urlencode({"q": value})
        status, _, body = _request(base + "/definitely-missing?" + query)
        checks.append(
            {
                "id": f"no-reflection-{threat}",
                "passed": b"synergia-probe" not in body and status == 404,
            }
        )
    payload = json.dumps(
        {"email": "nobody@example.invalid' OR '1'='1", "password": "invalid"}
    ).encode()
    status, _, body = _request(
        base + "/auth/login",
        method="POST",
        headers={"Content-Type": "application/json"},
        data=payload,
    )
    checks.append(
        {
            "id": "login-injection-safe",
            "passed": status in {401, 422, 429} and b"traceback" not in body.lower(),
        }
    )
    email = os.environ.get("DAST_EMAIL")
    password = os.environ.get("DAST_PASSWORD")
    if not email or not password:
        raise ValueError(
            "DAST_EMAIL and DAST_PASSWORD are required for authenticated checks"
        )
    login = json.dumps({"email": email, "password": password}).encode()
    status, _, body = _request(
        base + "/auth/login",
        method="POST",
        headers={"Content-Type": "application/json"},
        data=login,
    )
    try:
        access_token = json.loads(body).get("access_token") if status == 200 else None
    except json.JSONDecodeError:
        access_token = None
    checks.append({"id": "authenticated-session", "passed": bool(access_token)})
    if access_token:
        authorization = {"Authorization": f"Bearer {access_token}"}
        status, _, body = _request(base + "/me", headers=authorization)
        checks.append(
            {
                "id": "authenticated-profile",
                "passed": status == 200 and access_token.encode() not in body,
            }
        )
        for threat, value in payloads.items():
            offensive_query = urllib.parse.urlencode(
                {
                    "type": "workorder",
                    "query": value,
                }
            )
            status, _, body = _request(
                base + "/search?" + offensive_query, headers=authorization
            )
            checks.append(
                {
                    "id": f"authenticated-query-{threat}",
                    "passed": status == 200 and b"traceback" not in body.lower(),
                }
            )
        status, _, body = _request(
            base + "/imports/%2e%2e%2f%2e%2e%2fetc%2fpasswd",
            headers=authorization,
        )
        checks.append(
            {
                "id": "path-traversal",
                "passed": status in {400, 404, 422} and b"root:" not in body,
            }
        )
    findings = [
        {
            "id": f"dast:{item['id']}",
            "severity": "high",
            "status": "open",
            "owner": "security",
            "retest": "pending",
        }
        for item in checks
        if not item["passed"]
    ]
    document = {
        "schema_version": 1,
        "scanner": "synergia-controlled-dast/1",
        "target": f"{parsed.scheme}://{parsed.hostname}:{parsed.port or 80}",
        "checks": checks,
        "findings": findings,
    }
    _write("dast-report.json", document)
    enforce_findings(document)
    return document


def normalize_audit(
    source: Path,
    ecosystem: str,
    *,
    scope: str = "runtime",
    target: str | None = None,
    output_name: str | None = None,
) -> dict:
    raw = json.loads(source.read_text(encoding="utf-8"))
    findings = []
    if ecosystem == "python":
        if not isinstance(raw.get("dependencies"), list):
            raise ValueError("invalid or incomplete pip-audit report")
        for dependency in raw.get("dependencies", []):
            for vulnerability in dependency.get("vulns", []):
                finding = {
                    "id": vulnerability["id"],
                    "severity": "high",
                    "status": "open",
                    "owner": "security",
                    "retest": "pending",
                    "component": dependency["name"],
                    "version": dependency["version"],
                    "scope": scope,
                }
                if target:
                    finding["target"] = target
                findings.append(finding)
    elif ecosystem == "node":
        if raw.get("error") or not isinstance(raw.get("vulnerabilities"), dict):
            raise ValueError("invalid or incomplete npm audit report")
        for name, vulnerability in raw.get("vulnerabilities", {}).items():
            finding = {
                "id": f"npm:{name}",
                "severity": vulnerability.get("severity", "unknown"),
                "status": "open",
                "owner": "security",
                "retest": "pending",
                "component": name,
                "scope": scope,
            }
            if target:
                finding["target"] = target
            findings.append(finding)
    elif ecosystem.startswith("trivy-"):
        if not isinstance(raw.get("Results"), list):
            raise ValueError("invalid or incomplete Trivy report")
        for result in raw["Results"]:
            result_target = str(result.get("Target", "unknown"))
            for finding_type, items in (
                ("vulnerability", result.get("Vulnerabilities", [])),
                ("misconfiguration", result.get("Misconfigurations", [])),
                ("secret", result.get("Secrets", [])),
            ):
                for item in items or []:
                    identifier = item.get("VulnerabilityID") or item.get("ID")
                    if not identifier:
                        rule = item.get("RuleID", "unknown")
                        identifier = f"secret:{rule}"
                    findings.append(
                        {
                            "id": str(identifier),
                            "severity": str(item.get("Severity", "high")).lower(),
                            "status": "open",
                            "owner": "security",
                            "retest": "pending",
                            "target": result_target,
                            "kind": finding_type,
                            "scope": scope,
                        }
                    )
    else:
        raise ValueError(f"unsupported ecosystem: {ecosystem}")
    document: dict = {
        "schema_version": 1,
        "scanner": ecosystem,
        "scope": scope,
        "findings": findings,
    }
    if target:
        document["target"] = target
    _write(output_name or f"{ecosystem}-dependency-report.json", document)
    enforce_findings(document)
    return document


def validate_junit_artifact(source: Path) -> None:
    raw = source.read_text(encoding="utf-8")
    for kind, pattern in SECRET_PATTERNS.items():
        if pattern.search(raw):
            raise ValueError(f"JUnit artifact contains {kind} material")
    for kind, pattern in FORBIDDEN_ARTIFACT_PATTERNS.items():
        if pattern.search(raw):
            raise ValueError(f"JUnit artifact contains {kind} payload material")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as error:
        raise ValueError("invalid JUnit artifact") from error
    cases = root.findall(".//testcase")
    if not cases:
        raise ValueError("JUnit artifact contains no test cases")
    allowed_tags = {
        "testsuites",
        "testsuite",
        "testcase",
        "failure",
        "error",
        "skipped",
    }
    for element in root.iter():
        if element.tag not in allowed_tags:
            raise ValueError("JUnit artifact contains an unexpected element")
        if element.tag in {"testsuites", "testsuite"}:
            allowed_attributes = JUNIT_COUNT_ATTRIBUTES | {"name"}
        elif element.tag == "testcase":
            allowed_attributes = {"classname", "name", "time"}
        elif element.tag in {"failure", "error"}:
            allowed_attributes = {"type"}
        else:
            allowed_attributes = set()
        if set(element.attrib) - allowed_attributes:
            raise ValueError("JUnit artifact contains an unexpected attribute")
        if element.text and element.text.strip():
            raise ValueError("JUnit artifact contains unexpected text")
    for case in cases:
        name = case.get("name", "")
        if not SAFE_JUNIT_CASE_NAME.fullmatch(name):
            raise ValueError("JUnit artifact contains an unsafe test case name")


def sanitize_junit_artifact(source: Path) -> None:
    try:
        tree = ET.parse(source)
    except ET.ParseError as error:
        raise ValueError("invalid JUnit artifact") from error
    source_root = tree.getroot()

    def safe_name(value: str | None, fallback: str) -> str:
        return value if value and SAFE_JUNIT_CASE_NAME.fullmatch(value) else fallback

    def copy_counts(source_element: ET.Element, target: ET.Element) -> None:
        for attribute in JUNIT_COUNT_ATTRIBUTES:
            value = source_element.get(attribute)
            if value and SAFE_JUNIT_NUMBER.fullmatch(value):
                target.set(attribute, value)

    def sanitized_case(source_case: ET.Element) -> ET.Element:
        target = ET.Element("testcase")
        target.set("name", safe_name(source_case.get("name"), "sanitized-test-case"))
        target.set("classname", safe_name(source_case.get("classname"), "security"))
        duration = source_case.get("time")
        if duration and SAFE_JUNIT_NUMBER.fullmatch(duration):
            target.set("time", duration)
        for outcome in source_case:
            if outcome.tag in {"failure", "error"}:
                ET.SubElement(target, outcome.tag, {"type": "sanitized"})
            elif outcome.tag == "skipped":
                ET.SubElement(target, "skipped")
        return target

    def sanitized_suite(source_suite: ET.Element) -> ET.Element:
        target = ET.Element("testsuite")
        target.set("name", safe_name(source_suite.get("name"), "pytest"))
        copy_counts(source_suite, target)
        for source_case in source_suite.findall("testcase"):
            target.append(sanitized_case(source_case))
        return target

    if source_root.tag == "testsuite":
        root = sanitized_suite(source_root)
    elif source_root.tag == "testsuites":
        root = ET.Element("testsuites")
        root.set("name", safe_name(source_root.get("name"), "pytest"))
        copy_counts(source_root, root)
        for source_suite in source_root.findall("testsuite"):
            root.append(sanitized_suite(source_suite))
    else:
        raise ValueError("invalid JUnit root element")
    ET.ElementTree(root).write(source, encoding="utf-8", xml_declaration=True)


def validate() -> None:
    policy = load_policy()
    required = {"owner", "rationale", "mitigation", "expires_at"}
    for exception in policy.get("exceptions", []):
        if not required <= exception.keys():
            raise ValueError(
                "security exception lacks owner, rationale, mitigation or expiry"
            )
    scan_secrets()
    sbom = generate_sbom()
    if not any(item["type"] == "container" for item in sbom["components"]):
        raise ValueError("SBOM does not include container images")


def main() -> int:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("validate")
    subparsers.add_parser("secrets")
    sbom_parser = subparsers.add_parser("sbom")
    sbom_parser.add_argument(
        "--backend-image",
        default=None,
        help=(
            "Optional built backend image ref to inspect and verify "
            "against the runtime lock."
        ),
    )
    dast = subparsers.add_parser("dast")
    dast.add_argument("--target", required=True)
    audit = subparsers.add_parser("audit")
    audit.add_argument(
        "--ecosystem",
        choices=("python", "node", "trivy-filesystem", "trivy-image"),
        required=True,
    )
    audit.add_argument("--input", type=Path, required=True)
    audit.add_argument(
        "--scope",
        choices=("runtime", "dev", "build"),
        default="runtime",
    )
    audit.add_argument("--target", default=None)
    audit.add_argument("--output-name", default=None)
    junit = subparsers.add_parser("validate-junit")
    junit.add_argument("--input", type=Path, required=True)
    sanitize_junit = subparsers.add_parser("sanitize-junit")
    sanitize_junit.add_argument("--input", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "validate":
            validate()
        elif args.command == "secrets":
            scan_secrets()
        elif args.command == "sbom":
            generate_sbom(backend_image=args.backend_image)
        elif args.command == "dast":
            run_dast(args.target)
        elif args.command == "validate-junit":
            validate_junit_artifact(args.input)
        elif args.command == "sanitize-junit":
            sanitize_junit_artifact(args.input)
        else:
            normalize_audit(
                args.input,
                args.ecosystem,
                scope=args.scope,
                target=args.target,
                output_name=args.output_name,
            )
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"security gate failed: {error}", file=sys.stderr)
        return 1
    print(f"Security release command '{args.command}' passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
