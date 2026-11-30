from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from app.db_roles import (
    APPEND_ONLY_COLUMN_UPDATES,
    APPEND_ONLY_TABLES,
    RUNTIME_DELETE_TABLES,
    column_update_privileges_for_runtime,
    table_privileges_for_runtime,
)
from app.deployment_environment import (
    FORBIDDEN_RUNTIME_DB_KEYS,
    validate_database_role_separation,
)

ROOT = Path(__file__).resolve().parents[2]


def _load_yaml(name: str) -> dict[str, Any]:
    return yaml.safe_load((ROOT / name).read_text(encoding="utf-8"))


def _service_env(service: dict[str, Any]) -> dict[str, Any]:
    env = service.get("environment") or {}
    if isinstance(env, list):
        return dict(item.partition("=")[::2] for item in env)
    return env


def test_compose_isolates_admin_migrator_and_runtime_credentials() -> None:
    compose = _load_yaml("docker-compose.yml")
    services = compose["services"]

    for runtime_service in (
        "backend",
        "email-worker",
        "graylog-worker",
        "nfp-worker",
        "web",
    ):
        env = _service_env(services[runtime_service])
        leaked = FORBIDDEN_RUNTIME_DB_KEYS & set(env)
        assert leaked == set(), f"{runtime_service} leaked {leaked}"
        if runtime_service != "web":
            assert "${DB_RUNTIME_USER:-" in str(env["PGUSER"])
            assert "${DB_RUNTIME_PASSWORD:-" in str(env["PGPASSWORD"])
            assert "MIGRATION_BASELINE_THROUGH" not in env

    migrate_env = _service_env(services["migrate"])
    assert "${DB_MIGRATOR_USER:-" in str(migrate_env["PGUSER"])
    assert "${DB_MIGRATOR_PASSWORD:-" in str(migrate_env["PGPASSWORD"])
    assert "POSTGRES_PASSWORD" not in migrate_env


def test_compose_local_binds_postgres_to_loopback_and_delivery_removes_port() -> None:
    compose = _load_yaml("docker-compose.yml")
    ports = compose["services"]["postgres"]["ports"]
    assert ports == ["127.0.0.1:${POSTGRES_PORT:-5432}:5432"]

    delivery_raw = (ROOT / "docker-compose.delivery.yml").read_text(encoding="utf-8")
    assert "postgres:" in delivery_raw
    assert "ports: !reset []" in delivery_raw


def test_delivery_env_templates_define_distinct_db_identities() -> None:
    for filename in (".env.homologation.example", ".env.production.example"):
        text = (ROOT / filename).read_text(encoding="utf-8")
        for key in (
            "POSTGRES_PASSWORD=",
            "DB_MIGRATOR_USER=",
            "DB_MIGRATOR_PASSWORD=",
            "DB_RUNTIME_USER=",
            "DB_RUNTIME_PASSWORD=",
        ):
            assert key in text, f"{filename} missing {key}"


def test_validate_database_role_separation_accepts_distinct_delivery_roles() -> None:
    validate_database_role_separation(
        selected="production",
        postgres_environment={
            "POSTGRES_USER": "synergia",
            "POSTGRES_PASSWORD": "synthetic-admin-password",
        },
        migrate_environment={
            "PGUSER": "synergia_migrator",
            "PGPASSWORD": "synthetic-migrator-password",
        },
        runtime_environments={
            "backend": {
                "PGUSER": "synergia_runtime",
                "PGPASSWORD": "synthetic-runtime-password",
            },
            "email-worker": {
                "PGUSER": "synergia_runtime",
                "PGPASSWORD": "synthetic-runtime-password",
            },
        },
        postgres_ports=None,
    )


@pytest.mark.parametrize(
    ("mutation", "match"),
    [
        ("leak_admin_key", "POSTGRES_PASSWORD"),
        ("same_migrator_user", "DB_MIGRATOR_USER"),
        ("same_migrator_password", "DB_MIGRATOR_PASSWORD"),
        ("same_runtime_user_as_migrator", "DB_RUNTIME_USER"),
        ("same_runtime_password_as_migrator", "DB_RUNTIME_PASSWORD"),
        ("publish_postgres_port", "POSTGRES_PORT"),
    ],
)
def test_validate_database_role_separation_rejects_unsafe_delivery_configs(
    mutation: str, match: str
) -> None:
    pg_env = {
        "POSTGRES_USER": "synergia",
        "POSTGRES_PASSWORD": "synthetic-admin-password",
    }
    mig_env = {
        "PGUSER": "synergia_migrator",
        "PGPASSWORD": "synthetic-migrator-password",
    }
    run_env = {
        "PGUSER": "synergia_runtime",
        "PGPASSWORD": "synthetic-runtime-password",
    }
    ports = None
    if mutation == "leak_admin_key":
        run_env["POSTGRES_PASSWORD"] = "synthetic-admin-password"
    elif mutation == "same_migrator_user":
        mig_env["PGUSER"] = "synergia"
    elif mutation == "same_migrator_password":
        mig_env["PGPASSWORD"] = pg_env["POSTGRES_PASSWORD"]
    elif mutation == "same_runtime_user_as_migrator":
        run_env["PGUSER"] = "synergia_migrator"
    elif mutation == "same_runtime_password_as_migrator":
        run_env["PGPASSWORD"] = mig_env["PGPASSWORD"]
    elif mutation == "publish_postgres_port":
        ports = [{"target": 5432, "published": "5432", "host_ip": "127.0.0.1"}]

    with pytest.raises(ValueError, match=match):
        validate_database_role_separation(
            selected="homologation",
            postgres_environment=pg_env,
            migrate_environment=mig_env,
            runtime_environments={"backend": run_env},
            postgres_ports=ports,
        )


def test_runtime_table_privilege_classification_forbids_truncate_and_audit() -> None:
    assert APPEND_ONLY_TABLES.isdisjoint(RUNTIME_DELETE_TABLES)
    for table in APPEND_ONLY_TABLES:
        privs = table_privileges_for_runtime(table)
        assert privs == ("SELECT", "INSERT")
        assert "UPDATE" not in privs
        assert "DELETE" not in privs
        assert "TRUNCATE" not in privs
    for table in RUNTIME_DELETE_TABLES:
        privs = table_privileges_for_runtime(table)
        assert privs == ("SELECT", "INSERT", "UPDATE", "DELETE")
        assert "TRUNCATE" not in privs
    assert table_privileges_for_runtime("executions") == ("SELECT", "INSERT", "UPDATE")
    assert set(APPEND_ONLY_COLUMN_UPDATES).issubset(APPEND_ONLY_TABLES)
    assert column_update_privileges_for_runtime("notification_occurrences") == (
        "notification_id",
    )
    assert column_update_privileges_for_runtime("audit_events") == ()


def test_deploy_runner_includes_delivery_overlay_for_homologation_and_production(
    tmp_path: Path,
) -> None:
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    import deploy

    root = tmp_path / "repo"
    root.mkdir()
    (root / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    (root / "docker-compose.delivery.yml").write_text(
        "services:\n  postgres:\n    ports: !reset []\n", encoding="utf-8"
    )
    runner = deploy.CommandRunner(root=root)

    for env_name, expect_delivery in (
        ("homologation", True),
        ("production", True),
        ("development", False),
        ("test", False),
    ):
        env_file = tmp_path / f"{env_name}.env"
        env_file.write_text(f"SYNERGIA_ENV={env_name}\n", encoding="utf-8")
        env_file.chmod(0o600)
        deployment = deploy.Deployment(
            project="synergia-test",
            env_file=env_file,
            state_dir=tmp_path / f"state-{env_name}",
            runner=runner,
        )
        delivery_path = str(root / "docker-compose.delivery.yml")
        assert (delivery_path in deployment.compose) is expect_delivery
