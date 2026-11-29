from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request


def wait_for(name: str, url: str, expected_type: str) -> bytes:
    deadline = time.monotonic() + 120
    last_error = "not attempted"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=5) as response:
                body = response.read()
                content_type = response.headers.get_content_type()
                if response.status != 200:
                    raise RuntimeError(f"HTTP {response.status}")
                if expected_type not in content_type:
                    raise RuntimeError(
                        f"unexpected content type {content_type!r}, "
                        f"expected {expected_type!r}"
                    )
                print(f"ok: {name} ({url})", flush=True)
                return body
        except (OSError, RuntimeError, urllib.error.URLError) as exc:
            last_error = str(exc)
            time.sleep(2)
    raise RuntimeError(f"timeout waiting for {name}: {last_error}")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None


def verify_api_docs_exposure(backend: str, *, expect_enabled: bool) -> None:
    opener = urllib.request.build_opener(_NoRedirectHandler())
    if expect_enabled:
        wait_for("API OpenAPI", f"{backend}/openapi.json", "application/json")
        return
    for endpoint in ("/docs", "/redoc", "/openapi.json"):
        url = f"{backend}{endpoint}"
        request = urllib.request.Request(url, method="GET")
        try:
            with opener.open(request, timeout=5) as response:
                raise RuntimeError(
                    f"expected {endpoint} to be disabled (HTTP 404), "
                    f"got HTTP {response.status}"
                )
        except urllib.error.HTTPError as exc:
            body = exc.read()
            if exc.code != 404:
                raise RuntimeError(
                    f"expected {endpoint} to return HTTP 404 without redirect, "
                    f"got HTTP {exc.code}"
                ) from exc
            if b'"openapi"' in body or b"swagger-ui" in body.lower():
                raise RuntimeError(
                    f"disabled docs endpoint {endpoint} leaked OpenAPI/Swagger content"
                ) from exc
            print(f"ok: API docs disabled ({url} -> 404)", flush=True)


def _resolve_expected_api_docs(raw_arg: str | None) -> bool | None:
    if raw_arg is not None:
        normalized = raw_arg.strip().lower()
        if normalized not in {"true", "false"}:
            raise ValueError("--expect-api-docs must be 'true' or 'false'")
        return normalized == "true"
    env_name = os.environ.get("SYNERGIA_ENV", "").strip().lower()
    if not env_name:
        return None
    flag = os.environ.get("SYNERGIA_API_DOCS_ENABLED", "").strip().lower()
    if not flag:
        return env_name in {"development", "test"}
    if flag not in {"true", "false"}:
        raise ValueError("SYNERGIA_API_DOCS_ENABLED must be 'true' or 'false'")
    return flag == "true"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--backend-url",
        default=os.environ.get(
            "SMOKE_BACKEND_URL",
            f"http://127.0.0.1:{os.environ.get('BACKEND_PORT', '8000')}",
        ),
    )
    parser.add_argument(
        "--web-url",
        default=os.environ.get(
            "SMOKE_WEB_URL",
            f"http://127.0.0.1:{os.environ.get('WEB_PORT', '8080')}",
        ),
    )
    parser.add_argument(
        "--expected-api-origin",
        default=os.environ.get(
            "SMOKE_EXPECTED_API_ORIGIN",
            os.environ.get("SYNERGIA_API_ORIGIN", "http://localhost:8000"),
        ),
    )
    parser.add_argument(
        "--expect-api-docs",
        default=os.environ.get("SMOKE_EXPECT_API_DOCS"),
        help=(
            "Expected API docs exposure ('true' or 'false'). "
            "Defaults from SYNERGIA_ENV."
        ),
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    backend = args.backend_url.rstrip("/")
    web = args.web_url.rstrip("/")
    targets = (
        ("API liveness", f"{backend}/health/live", "application/json"),
        ("API readiness", f"{backend}/health/ready", "application/json"),
        ("Web", f"{web}/", "text/html"),
        ("Web runtime config", f"{web}/runtime-config.js", "javascript"),
    )
    responses = {
        name: wait_for(name, url, expected_type) for name, url, expected_type in targets
    }
    readiness = json.loads(responses["API readiness"])
    if readiness.get("status") != "ready":
        raise RuntimeError(f"API is not ready: {readiness}")
    runtime = responses["Web runtime config"].decode("utf-8")
    expected = f"apiUrl: '{args.expected_api_origin}'"
    if expected not in runtime:
        raise RuntimeError(
            f"runtime config does not expose expected API origin: {expected!r}"
        )
    expect_api_docs = _resolve_expected_api_docs(args.expect_api_docs)
    if expect_api_docs is not None:
        verify_api_docs_exposure(backend, expect_enabled=expect_api_docs)


if __name__ == "__main__":
    main()
