from __future__ import annotations

import http.server
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.container_runtime import (
    resolve_api_docs_enabled,
    validate_deployment_environment,
)
from app.main import create_app

ROOT = Path(__file__).resolve().parents[2]


def _valid_env(environment: str) -> dict[str, str]:
    base = {
        "SYNERGIA_ENV": environment,
        "PGPASSWORD": "synthetic-postgres-password",
        "AUTH_JWT_SIGNING_KEY": "synthetic-signing-key-with-at-least-32-bytes",
        "RATE_LIMIT_KEY_SECRET": "synthetic-rate-limit-key-with-at-least-32-bytes",
        "AUTH_ALLOWED_ORIGINS": "http://synergia.internal.example",
        "SYNERGIA_API_ORIGIN": "http://synergia-api.internal.example",
        "AUTH_REFRESH_COOKIE_SECURE": "false",
        "SYNERGIA_LOCAL_AUTH_ENABLED": "false",
        "AUTH_IDENTITY_PROVIDER": "local",
    }
    if environment == "production":
        base.update(
            {
                "AUTH_ALLOWED_ORIGINS": "https://synergia.internal.example",
                "SYNERGIA_API_ORIGIN": "https://synergia-api.internal.example",
                "AUTH_REFRESH_COOKIE_SECURE": "true",
                "AUTH_IDENTITY_PROVIDER": "corporate",
                "AUTH_CORPORATE_ISSUER": "https://identity.internal.example",
                "AUTH_CORPORATE_DISCOVERY_URL": (
                    "https://identity.internal.example/.well-known/openid-configuration"
                ),
                "AUTH_CORPORATE_AUDIENCE": "synergia-api",
                "AUTH_CORPORATE_CLIENT_ID": "synergia-client",
                "AUTH_CORPORATE_CLIENT_SECRET_FILE": "/run/secrets/identity-client",
                "AUTH_CORPORATE_MAPPING_FILE": "/run/secrets/identity-mapping.json",
                "AUTH_CORPORATE_REQUIRE_MFA": "true",
            }
        )
    return base


@pytest.mark.parametrize(
    ("env_name", "flag_value", "expected"),
    [
        ("development", None, True),
        ("development", "", True),
        ("development", "true", True),
        ("development", "TRUE", True),
        ("development", "false", False),
        ("development", "FALSE", False),
        ("test", None, True),
        ("test", "", True),
        ("test", "true", True),
        ("test", "false", False),
        ("homologation", None, False),
        ("homologation", "", False),
        ("homologation", "false", False),
        ("homologation", "true", True),
        ("production", None, False),
        ("production", "", False),
        ("production", "false", False),
        ("production", "FALSE", False),
    ],
)
def test_api_docs_policy_matrix(
    env_name: str, flag_value: str | None, expected: bool
) -> None:
    env = _valid_env(env_name)
    if flag_value is not None:
        env["SYNERGIA_API_DOCS_ENABLED"] = flag_value

    assert resolve_api_docs_enabled(env) is expected
    assert validate_deployment_environment(env) == env_name


@pytest.mark.parametrize("flag_value", ["true", "TRUE", " true "])
def test_production_rejects_enabled_api_docs(flag_value: str) -> None:
    env = _valid_env("production")
    env["SYNERGIA_API_DOCS_ENABLED"] = flag_value

    with pytest.raises(ValueError, match="SYNERGIA_API_DOCS_ENABLED"):
        resolve_api_docs_enabled(env)
    with pytest.raises(ValueError, match="SYNERGIA_API_DOCS_ENABLED"):
        validate_deployment_environment(env)


@pytest.mark.parametrize(
    "env_name", ["development", "test", "homologation", "production"]
)
@pytest.mark.parametrize("invalid_value", ["1", "0", "yes", "no", "on", "off", "maybe"])
def test_rejects_non_strict_boolean_values(env_name: str, invalid_value: str) -> None:
    env = _valid_env(env_name)
    env["SYNERGIA_API_DOCS_ENABLED"] = invalid_value

    with pytest.raises(ValueError, match="SYNERGIA_API_DOCS_ENABLED"):
        resolve_api_docs_enabled(env)
    with pytest.raises(ValueError, match="SYNERGIA_API_DOCS_ENABLED"):
        validate_deployment_environment(env)


def test_create_app_fails_before_serving_when_production_enables_docs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SYNERGIA_ENV", "production")
    monkeypatch.setenv("SYNERGIA_API_DOCS_ENABLED", "true")
    with pytest.raises(ValueError, match="SYNERGIA_API_DOCS_ENABLED"):
        create_app()


def test_create_app_fails_before_serving_on_invalid_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SYNERGIA_ENV", "homologation")
    monkeypatch.setenv("SYNERGIA_API_DOCS_ENABLED", "1")
    with pytest.raises(ValueError, match="SYNERGIA_API_DOCS_ENABLED"):
        create_app()


@pytest.mark.parametrize(
    ("env_name", "flag_value"),
    [
        ("production", None),
        ("production", "false"),
        ("homologation", None),
        ("homologation", "false"),
        ("development", "false"),
        ("test", "false"),
    ],
)
def test_disabled_docs_return_404_while_health_auth_csp_and_offline_openapi_work(
    monkeypatch: pytest.MonkeyPatch, env_name: str, flag_value: str | None
) -> None:
    monkeypatch.setenv("SYNERGIA_ENV", env_name)
    if flag_value is None:
        monkeypatch.delenv("SYNERGIA_API_DOCS_ENABLED", raising=False)
    else:
        monkeypatch.setenv("SYNERGIA_API_DOCS_ENABLED", flag_value)

    application = create_app()
    assert application.docs_url is None
    assert application.redoc_url is None
    assert application.openapi_url is None

    # Offline OpenAPI schema generation for CI/contracts still works
    offline_schema = application.openapi()
    assert offline_schema["info"]["title"] == "SYNERGIA API"
    assert "/health/live" in offline_schema["paths"]
    assert "/me" in offline_schema["paths"]
    assert "x-ai-assistance" in offline_schema

    client = TestClient(application)
    for endpoint in ("/docs", "/redoc", "/openapi.json"):
        response = client.get(endpoint, follow_redirects=False)
        assert response.status_code == 404
        assert "swagger-ui" not in response.text.lower()
        assert '"openapi"' not in response.text
        assert response.headers.get("Content-Security-Policy")
        assert response.headers.get("X-Content-Type-Options") == "nosniff"

    health = client.get("/health/live")
    assert health.status_code == 200
    assert health.headers.get("Content-Security-Policy")

    # Authenticated route remains active and enforces 401
    unauth = client.get("/me")
    assert unauth.status_code == 401


@pytest.mark.parametrize(
    ("env_name", "flag_value"),
    [
        ("development", None),
        ("test", None),
        ("homologation", "true"),
    ],
)
def test_enabled_docs_serve_docs_redoc_and_openapi(
    monkeypatch: pytest.MonkeyPatch, env_name: str, flag_value: str | None
) -> None:
    monkeypatch.setenv("SYNERGIA_ENV", env_name)
    if flag_value is None:
        monkeypatch.delenv("SYNERGIA_API_DOCS_ENABLED", raising=False)
    else:
        monkeypatch.setenv("SYNERGIA_API_DOCS_ENABLED", flag_value)

    application = create_app()
    client = TestClient(application)
    assert client.get("/docs").status_code == 200
    assert client.get("/redoc").status_code == 200
    openapi_response = client.get("/openapi.json")
    assert openapi_response.status_code == 200
    assert "openapi" in openapi_response.json()


def test_delivery_examples_and_compose_do_not_enable_docs_by_default() -> None:
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "SYNERGIA_API_DOCS_ENABLED: ${SYNERGIA_API_DOCS_ENABLED:-}" in compose

    for filename in (".env.homologation.example", ".env.production.example"):
        lines = (ROOT / filename).read_text(encoding="utf-8").splitlines()
        assert "SYNERGIA_API_DOCS_ENABLED=false" in lines
        assert "SYNERGIA_API_DOCS_ENABLED=true" not in lines

    dev_lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    assert "SYNERGIA_API_DOCS_ENABLED=true" in dev_lines


@pytest.mark.parametrize(
    ("env_name", "flag_value", "expected_code"),
    [
        ("production", "true", 1),
        ("homologation", "yes", 1),
        ("production", "false", 0),
        ("homologation", "", 0),
    ],
)
def test_container_entrypoint_enforces_api_docs_policy(
    env_name: str, flag_value: str, expected_code: int
) -> None:
    env = {
        **os.environ,
        **_valid_env(env_name),
        "PYTHONPATH": str(ROOT / "backend"),
        "PGHOST": "postgres",
        "PGPORT": "5432",
        "PGDATABASE": "synergia",
        "PGUSER": "synergia",
        "SYNERGIA_API_DOCS_ENABLED": flag_value,
    }
    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/container_entrypoint.py"),
            sys.executable,
            "-c",
            "print('started')",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == expected_code
    if expected_code != 0:
        assert "SYNERGIA_API_DOCS_ENABLED" in completed.stderr
        assert "started" not in completed.stdout
    else:
        assert "started" in completed.stdout


def test_smoke_containers_verifies_api_docs_exposure() -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    import smoke_containers

    class _Handler(http.server.BaseHTTPRequestHandler):
        mode = "disabled"

        def do_GET(self) -> None:  # noqa: N802
            if self.mode == "disabled":
                self.send_response(404)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"error":{"code":"not_found"}}')
            elif self.mode == "redirect":
                self.send_response(302)
                self.send_header("Location", "/other")
                self.end_headers()
            else:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"openapi":"3.1.0","paths":{}}')

        def log_message(self, format: str, *args: object) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{port}"
        _Handler.mode = "disabled"
        smoke_containers.verify_api_docs_exposure(base, expect_enabled=False)

        _Handler.mode = "redirect"
        with pytest.raises(RuntimeError, match="HTTP 302"):
            smoke_containers.verify_api_docs_exposure(base, expect_enabled=False)

        _Handler.mode = "enabled"
        with pytest.raises(RuntimeError, match="HTTP 200"):
            smoke_containers.verify_api_docs_exposure(base, expect_enabled=False)
        smoke_containers.verify_api_docs_exposure(base, expect_enabled=True)
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(
    ("flag", "exposed", "must_fail"),
    [("false", False, False), ("false", True, True), ("true", True, False)],
)
def test_image_smoke_enforces_docs_policy_from_its_environment(
    monkeypatch: pytest.MonkeyPatch, flag: str, exposed: bool, must_fail: bool
) -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    import smoke_containers

    requests: list[str] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            requests.append(self.path)
            code, content_type, body = 200, "application/json", b"{}"
            if self.path == "/health/ready":
                body = b'{"status":"ready"}'
            elif self.path == "/":
                content_type, body = "text/html", b"<html></html>"
            elif self.path == "/runtime-config.js":
                content_type = "application/javascript"
                body = b"apiUrl: 'http://api.internal.example'"
            elif self.path in {"/docs", "/redoc", "/openapi.json"}:
                code = 200 if exposed else 404
                body = b'{"openapi":"3.1.0"}' if exposed else b"{}"
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setenv("SYNERGIA_ENV", "homologation")
    monkeypatch.setenv("SYNERGIA_API_DOCS_ENABLED", flag)
    monkeypatch.delenv("SMOKE_EXPECT_API_DOCS", raising=False)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "smoke_containers.py",
            "--backend-url",
            base,
            "--web-url",
            base,
            "--expected-api-origin",
            "http://api.internal.example",
        ],
    )
    try:
        if must_fail:
            with pytest.raises(RuntimeError, match="HTTP 200"):
                smoke_containers.main()
        else:
            smoke_containers.main()
            if not exposed:
                assert {"/docs", "/redoc", "/openapi.json"} <= set(requests)
            else:
                assert "/openapi.json" in requests
    finally:
        server.shutdown()
        server.server_close()
