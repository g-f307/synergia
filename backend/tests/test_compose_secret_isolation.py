from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SMTP_SECRET_KEYS = {"EMAIL_SMTP_PASSWORD", "EMAIL_SMTP_PASSWORD_FILE"}
SENDERS = {"email-worker", "email-scheduler"}


def _load(name: str) -> dict[str, Any]:
    # safe_load resolves the YAML anchors and merge keys the Compose file uses.
    return yaml.safe_load((ROOT / name).read_text(encoding="utf-8"))


def _environment(service: dict[str, Any]) -> dict[str, Any]:
    environment = service.get("environment") or {}
    if isinstance(environment, list):
        return dict(item.partition("=")[::2] for item in environment)
    return environment


@pytest.fixture(scope="module")
def base() -> dict[str, Any]:
    return _load("docker-compose.yml")


@pytest.fixture(scope="module")
def overlay() -> dict[str, Any]:
    return _load("docker-compose.smtp.yml")


def test_only_the_services_that_transmit_receive_the_smtp_secret(base) -> None:
    for name, service in base["services"].items():
        leaked = SMTP_SECRET_KEYS & set(_environment(service))
        if name in SENDERS:
            assert leaked == SMTP_SECRET_KEYS, name
        else:
            assert leaked == set(), f"{name} must not receive the SMTP secret"


def test_the_api_keeps_the_public_email_settings_it_reports(base) -> None:
    backend = _environment(base["services"]["backend"])

    for key in ("EMAIL_DELIVERY_ENABLED", "EMAIL_PROVIDER", "EMAIL_SMTP_HOST"):
        assert key in backend


def test_the_secret_file_overlay_mounts_only_on_the_senders(base, overlay) -> None:
    assert set(overlay["services"]) <= SENDERS
    assert "backend" not in overlay["services"]
    for name, service in overlay["services"].items():
        assert service["secrets"] == ["smtp_password"], name
        assert _environment(service)["EMAIL_SMTP_PASSWORD"] == ""
        assert (
            _environment(service)["EMAIL_SMTP_PASSWORD_FILE"]
            == "/run/secrets/smtp_password"
        )
    assert set(overlay["secrets"]) == {"smtp_password"}


def test_gerp_profile_mounts_only_its_private_sso_file(base) -> None:
    services = base["services"]
    worker = services["gerp-worker"]
    assert worker["profiles"] == ["gerp"]
    assert (
        worker["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
    )
    target = _environment(worker)["GERP_RPA_SSO_FILE"]
    mounts = [
        (name, mount)
        for name, service in services.items()
        for mount in service.get("volumes", ())
        if isinstance(mount, dict) and mount.get("target") == target
    ]
    assert len(mounts) == 1
    name, mount = mounts[0]
    assert name == "gerp-worker"
    assert mount["read_only"] is True
    assert mount["bind"]["create_host_path"] is False
    assert _environment(worker)["GERP_RPA_ENABLED"] == _environment(
        services["backend"]
    )["GERP_RPA_ENABLED"]


def test_gmes_profile_isolates_worker_environment_and_credentials(base) -> None:
    services = base["services"]
    worker = services["gmes-worker"]
    assert worker["profiles"] == ["gmes"]
    assert worker.get("init") is True
    assert (
        worker["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
    )
    worker_env = _environment(worker)
    assert worker_env["SYNERGIA_ENTRYPOINT_MODE"] == "worker"
    assert worker_env["GMES_RPA_ENABLED"] == _environment(services["backend"])[
        "GMES_RPA_ENABLED"
    ]
    gmes_overlay = _load("docker-compose.gmes-rpa.yml")
    assert set(gmes_overlay["services"]) == {"gmes-worker"}
    mounts = gmes_overlay["services"]["gmes-worker"].get("volumes", ())
    assert len(mounts) == 1
    assert mounts[0]["read_only"] is True
    assert mounts[0]["bind"]["create_host_path"] is False


def test_no_service_outside_the_senders_mounts_any_secret(base, overlay) -> None:
    merged: dict[str, list[str]] = {}
    for document in (base, overlay):
        for name, service in document["services"].items():
            merged.setdefault(name, []).extend(service.get("secrets") or [])

    assert {name for name, secrets in merged.items() if secrets} <= SENDERS


def test_the_overlay_secret_path_is_required_and_external(overlay) -> None:
    source = overlay["secrets"]["smtp_password"]["file"]

    assert source.startswith("${EMAIL_SMTP_SECRET_PATH:?")


def test_compose_requires_an_explicit_deployment_environment(base) -> None:
    for name in ("config-check", "migrate", "backend", "email-worker"):
        assert _environment(base["services"][name])["SYNERGIA_ENV"].startswith(
            "${SYNERGIA_ENV:?"
        )


def test_compose_forwards_deployment_validation_settings(base) -> None:
    for service_name in ("config-check", "backend"):
        environment = _environment(base["services"][service_name])
        for name in (
            "AUTH_LOCAL_LOGIN_EXPIRES_AT",
            "AUTH_IDENTITY_PROVIDER",
            "AUTH_CORPORATE_CLIENT_SECRET_FILE",
            "AUTH_CORPORATE_MAPPING_FILE",
            "SYNERGIA_API_ORIGIN",
        ):
            assert name in environment


def test_ci_compose_commands_select_the_environment_explicitly() -> None:
    workflow = _load(".github/workflows/ci.yml")

    for job_name, job in workflow["jobs"].items():
        for step in job.get("steps", []):
            command = step.get("run", "")
            if "docker compose" not in command:
                continue
            selected = (step.get("env") or {}).get("SYNERGIA_ENV") or (
                job.get("env") or {}
            ).get("SYNERGIA_ENV")
            assert selected, f"{job_name}: {step.get('name', command)}"
