"""PostgreSQL 16 integration tests for migration 0043 (Issue #203)."""

from __future__ import annotations

import os
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg.rows import dict_row

pytestmark = [pytest.mark.integration]

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "database" / "migrations"

EXPECTED_ROLE_DESCRIPTIONS = {
    "admin": "Administração de identidade e acesso",
    "gestor": "Supervisão operacional",
    "analista": "Investigação e auditoria operacional",
    "operador": "Importação e acompanhamento operacional",
    "consulta": "Consulta de indicadores e resultados",
}

EXPECTED_PERMISSION_DESCRIPTIONS = {
    "execution.read": "Consultar execuções",
    "pending.read": "Consultar pendências",
    "import.create": "Iniciar importação",
    "import.read": "Acompanhar importação",
    "artifact.export": "Baixar evidências",
    "report.export": "Exportar relatórios",
    "session.revoke.any": "Revogar sessões de terceiros",
    "session.revoke.own": "Revogar a própria sessão",
    "ai.assistance.read": "Ler assistência informativa de IA",
    "ai.assistance.generate": "Solicitar assistência informativa de IA",
}


def _base_database_url() -> str:
    return (
        os.environ.get("TEST_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or "postgresql://synergia:synergia-local-only@127.0.0.1:5432/synergia"
    )


def _create_temp_db(base_url: str, db_name: str) -> str:
    with psycopg.connect(base_url, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{db_name}"')
        conn.execute(f'CREATE DATABASE "{db_name}"')
    info = psycopg.conninfo.conninfo_to_dict(base_url)
    info["dbname"] = db_name
    return psycopg.conninfo.make_conninfo(**info)


def _drop_temp_db(base_url: str, db_name: str) -> None:
    with psycopg.connect(base_url, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (db_name,),
        )
        conn.execute(f'DROP DATABASE IF EXISTS "{db_name}"')


def _apply_migrations(url: str, *, up_to: str | None = None) -> None:
    files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    with psycopg.connect(url) as conn:
        for migration in files:
            if up_to is not None and migration.name > up_to:
                break
            conn.execute(migration.read_text(encoding="utf-8"))
        conn.commit()


def _apply_single_migration(url: str, name: str) -> None:
    sql = (MIGRATIONS_DIR / name).read_text(encoding="utf-8")
    with psycopg.connect(url) as conn:
        conn.execute(sql)
        conn.commit()


def test_migration_0043_empty_db_upgrade_and_custom_description_preservation() -> None:
    base_url = _base_database_url()
    db_empty = f"synergia_203_emp_{uuid4().hex[:10]}"
    db_upgrade = f"synergia_203_upg_{uuid4().hex[:10]}"
    try:
        # 1. Empty PostgreSQL 16 database: apply 0001..0043
        empty_url = _create_temp_db(base_url, db_empty)
        _apply_migrations(empty_url)

        with psycopg.connect(empty_url, row_factory=dict_row) as conn:
            roles = {
                row["normalized_key"]: row["description"]
                for row in conn.execute(
                    "SELECT normalized_key, description FROM synergia.roles"
                ).fetchall()
            }
            permissions = {
                row["normalized_key"]: row["description"]
                for row in conn.execute(
                    "SELECT normalized_key, description FROM synergia.permissions"
                ).fetchall()
            }

        for key, expected in EXPECTED_ROLE_DESCRIPTIONS.items():
            assert roles[key] == expected
        for key, expected in EXPECTED_PERMISSION_DESCRIPTIONS.items():
            assert permissions[key] == expected

        # 2. Upgrade from existing 0042 database preserving custom user descriptions
        upg_url = _create_temp_db(base_url, db_upgrade)
        _apply_migrations(upg_url, up_to="0042_email_verification_origin.sql")

        custom_role_desc = "Operacao customizada sem acento pelo administrador"
        custom_perm_desc = "Importacao customizada sem acento pelo cliente"
        custom_new_role_desc = "Administracao local sem acento"

        with psycopg.connect(upg_url) as conn:
            conn.execute(
                "UPDATE synergia.roles SET description = %s "
                "WHERE normalized_key = 'operador'",
                (custom_role_desc,),
            )
            conn.execute(
                "UPDATE synergia.permissions SET description = %s "
                "WHERE normalized_key = 'import.create'",
                (custom_perm_desc,),
            )
            conn.execute(
                "INSERT INTO synergia.roles (role_key, description) VALUES (%s, %s)",
                ("papel_custom_203", custom_new_role_desc),
            )
            conn.commit()

        _apply_single_migration(
            upg_url, "0043_accent_system_role_and_permission_descriptions.sql"
        )
        # Reapplying 0043 must be idempotent and safe
        _apply_single_migration(
            upg_url, "0043_accent_system_role_and_permission_descriptions.sql"
        )

        with psycopg.connect(upg_url, row_factory=dict_row) as conn:
            upg_roles = {
                row["normalized_key"]: row["description"]
                for row in conn.execute(
                    "SELECT normalized_key, description FROM synergia.roles"
                ).fetchall()
            }
            upg_permissions = {
                row["normalized_key"]: row["description"]
                for row in conn.execute(
                    "SELECT normalized_key, description FROM synergia.permissions"
                ).fetchall()
            }

        # Untouched system defaults received proper Portuguese accents
        assert upg_roles["admin"] == "Administração de identidade e acesso"
        assert upg_roles["gestor"] == "Supervisão operacional"
        assert upg_roles["analista"] == "Investigação e auditoria operacional"
        assert upg_permissions["execution.read"] == "Consultar execuções"
        assert upg_permissions["pending.read"] == "Consultar pendências"
        assert (
            upg_permissions["ai.assistance.read"]
            == "Ler assistência informativa de IA"
        )
        assert (
            upg_permissions["ai.assistance.generate"]
            == "Solicitar assistência informativa de IA"
        )

        # Custom descriptions and custom roles were preserved verbatim
        assert upg_roles["operador"] == custom_role_desc
        assert upg_permissions["import.create"] == custom_perm_desc
        assert upg_roles["papel_custom_203"] == custom_new_role_desc
    finally:
        _drop_temp_db(base_url, db_empty)
        _drop_temp_db(base_url, db_upgrade)
