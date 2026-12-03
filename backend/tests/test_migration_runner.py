from __future__ import annotations

import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = sorted((ROOT / "database" / "migrations").glob("*.sql"))
RUNNER = ROOT / "scripts" / "apply_migrations.py"

pytestmark = pytest.mark.integration


@pytest.fixture
def migration_database():
    name = f"synergia_migration_{uuid.uuid4().hex}"
    with psycopg.connect("", dbname="postgres", autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield name
    finally:
        with psycopg.connect("", dbname="postgres", autocommit=True) as admin:
            admin.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = %s AND pid <> pg_backend_pid()",
                (name,),
            )
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


def test_sync_baseline_requires_scheduler_tables(migration_database):
    apply_legacy_schema(migration_database, len(MIGRATIONS))
    with psycopg.connect("", dbname=migration_database) as c:
        c.execute("DROP TABLE synergia.nfp_sync_runs CASCADE")
    result = run_migrations(migration_database, MIGRATIONS[-1].name, check=False)
    assert result.returncode != 0
    assert "0045_create_nfp_synchronization.sql" in result.stderr


def test_sync_baseline_accepts_complete_scheduler_schema(migration_database):
    apply_legacy_schema(migration_database, len(MIGRATIONS))
    result = run_migrations(migration_database, MIGRATIONS[-1].name, check=False)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("disabled", [False, True])
def test_report_email_baseline_rejects_missing_immutable_history(
    migration_database, disabled
):
    apply_legacy_schema(migration_database, len(MIGRATIONS))
    with psycopg.connect("", dbname=migration_database) as connection:
        if disabled:
            connection.execute(
                "ALTER TABLE synergia.report_email_events "
                "DISABLE TRIGGER report_email_events_immutable"
            )
        else:
            connection.execute("DROP TABLE synergia.report_email_events")
    result = run_migrations(migration_database, MIGRATIONS[-1].name, check=False)
    assert result.returncode != 0
    assert "0048_report_email_foundation.sql" in result.stderr


def test_report_email_empty_rollback_restores_provider_contract(migration_database):
    apply_legacy_schema(migration_database, len(MIGRATIONS))
    rollback = ROOT / "database/rollbacks/0048_report_email_foundation.down.sql"
    with psycopg.connect("", dbname=migration_database) as connection:
        connection.execute(
            (ROOT / "database/rollbacks/0050_report_email_previews.down.sql").read_text(
                encoding="utf-8"
            ),
            prepare=False,
        )
        connection.execute(
            (
                ROOT / "database/rollbacks/0049_report_email_snapshots.down.sql"
            ).read_text(encoding="utf-8"),
            prepare=False,
        )
        connection.execute(rollback.read_text(encoding="utf-8"), prepare=False)
        assert (
            connection.execute(
                "SELECT to_regclass('synergia.report_email_events')"
            ).fetchone()[0]
            is None
        )
        constraints = connection.execute(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid='synergia.email_delivery_reconciliations'::regclass"
        ).fetchall()
        assert not any("provider_log" in row[0] for row in constraints)
        for migration in MIGRATIONS[-3:]:
            connection.execute(migration.read_text(encoding="utf-8"), prepare=False)


@pytest.mark.parametrize("mutation", ["package", "trigger", "origin"])
def test_periodic_baseline_rejects_partial_delivery_contract(
    migration_database, mutation
):
    apply_legacy_schema(migration_database, len(MIGRATIONS))
    with psycopg.connect("", dbname=migration_database) as connection:
        if mutation == "package":
            connection.execute("DROP TABLE synergia.report_email_packages")
        elif mutation == "trigger":
            connection.execute(
                "ALTER TABLE synergia.report_email_attachments "
                "DISABLE TRIGGER report_email_attachments_immutable"
            )
        else:
            connection.execute(
                "ALTER TABLE synergia.email_deliveries "
                "DROP CONSTRAINT email_delivery_origin"
            )
    result = run_migrations(migration_database, MIGRATIONS[-1].name, check=False)
    assert result.returncode != 0
    assert "0049_report_email_snapshots.sql" in result.stderr


def runner_environment(database: str, baseline: str | None = None) -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("DATABASE_URL", None)
    environment["PGDATABASE"] = database
    if baseline:
        environment["MIGRATION_BASELINE_THROUGH"] = baseline
    else:
        environment.pop("MIGRATION_BASELINE_THROUGH", None)
    return environment


def run_migrations(
    database: str, baseline: str | None = None, *, check: bool = True
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(RUNNER)],
        cwd=ROOT,
        env=runner_environment(database, baseline),
        text=True,
        capture_output=True,
        check=check,
    )


def apply_legacy_schema(database: str, through: int) -> None:
    with psycopg.connect("", dbname=database, autocommit=True) as connection:
        for migration in MIGRATIONS[:through]:
            with connection.transaction():
                connection.execute(migration.read_text(encoding="utf-8"), prepare=False)


def migration_count(database: str) -> int:
    with psycopg.connect("", dbname=database) as connection:
        return connection.execute(
            "SELECT count(*) FROM public.synergia_schema_migrations"
        ).fetchone()[0]


@pytest.mark.parametrize("table", ["executions", "source_files", "file_inspections"])
def test_total_decision_baseline_requires_all_source_constraints(
    migration_database: str,
    table: str,
) -> None:
    index = next(i for i, path in enumerate(MIGRATIONS) if path.name.startswith("0032"))
    apply_legacy_schema(migration_database, index)
    with psycopg.connect("", dbname=migration_database) as connection:
        connection.execute(
            sql.SQL(
                "ALTER TABLE synergia.{} DROP CONSTRAINT {}, "
                "ADD CONSTRAINT {} CHECK (source IN "
                "('N-FP', 'OWM', 'GMES/OQC', 'TMS', 'WO Status', 'Total Decision'))"
            ).format(
                sql.Identifier(table),
                sql.Identifier(f"{table}_source_check"),
                sql.Identifier(f"{table}_source_check"),
            )
        )
    result = run_migrations(migration_database, MIGRATIONS[index].name, check=False)
    assert result.returncode != 0
    assert "partial or incompatible" in result.stderr
    assert migration_count(migration_database) == 0


def test_adopts_completely_legacy_database(migration_database: str) -> None:
    apply_legacy_schema(migration_database, len(MIGRATIONS))

    run_migrations(migration_database, MIGRATIONS[-1].name)

    assert migration_count(migration_database) == len(MIGRATIONS)


ACCENT_MIGRATION = next(p for p in MIGRATIONS if p.name.startswith("0043_"))
LEGACY_DESCRIPTIONS = re.findall(
    r"UPDATE synergia\.(roles|permissions).*?"
    r"WHERE normalized_key = '([^']+)'\s+AND description = '([^']+)'",
    ACCENT_MIGRATION.read_text(encoding="utf-8"),
    flags=re.DOTALL,
)
assert len(LEGACY_DESCRIPTIONS) == 14


@pytest.mark.parametrize("table,key,description", LEGACY_DESCRIPTIONS)
def test_accent_baseline_refuses_each_unmodified_legacy_default(
    migration_database: str, table: str, key: str, description: str
) -> None:
    apply_legacy_schema(migration_database, len(MIGRATIONS))
    with psycopg.connect("", dbname=migration_database) as connection:
        connection.execute(
            sql.SQL(
                "UPDATE synergia.{} SET description=%s WHERE normalized_key=%s"
            ).format(sql.Identifier(table)),
            (description, key),
        )

    result = run_migrations(migration_database, ACCENT_MIGRATION.name, check=False)

    assert result.returncode != 0
    assert ACCENT_MIGRATION.name in result.stderr
    assert "partial or incompatible" in result.stderr
    assert migration_count(migration_database) == 0
    with psycopg.connect("", dbname=migration_database) as connection:
        assert (
            connection.execute(
                sql.SQL(
                    "SELECT description FROM synergia.{} WHERE normalized_key=%s"
                ).format(sql.Identifier(table)),
                (key,),
            ).fetchone()[0]
            == description
        )


def test_accent_baseline_accepts_and_preserves_custom_descriptions(
    migration_database: str,
) -> None:
    apply_legacy_schema(migration_database, MIGRATIONS.index(ACCENT_MIGRATION) + 1)
    custom = "Descricao livre definida pelo cliente"
    with psycopg.connect("", dbname=migration_database) as connection:
        connection.execute(
            "UPDATE synergia.roles SET description=%s WHERE normalized_key='admin'",
            (custom,),
        )
        connection.execute(
            "UPDATE synergia.permissions SET description=%s "
            "WHERE normalized_key='import.create'",
            (custom,),
        )

    run_migrations(migration_database, ACCENT_MIGRATION.name)

    assert migration_count(migration_database) == len(MIGRATIONS)
    with psycopg.connect("", dbname=migration_database) as connection:
        assert (
            connection.execute(
                "SELECT description FROM synergia.roles WHERE normalized_key='admin'"
            ).fetchone()[0]
            == custom
        )
        assert (
            connection.execute(
                "SELECT description FROM synergia.permissions "
                "WHERE normalized_key='import.create'"
            ).fetchone()[0]
            == custom
        )


@pytest.mark.parametrize(
    "kind,name",
    [
        ("COLUMN", "verification_status"),
        ("COLUMN", "legacy_attested_at"),
        ("COLUMN", "verification_provider"),
        ("CONSTRAINT", "ck_user_emails_verification_status"),
        ("CONSTRAINT", "ck_user_emails_verification_consistency"),
    ],
)
def test_email_verification_baseline_refuses_partial_schema(
    migration_database: str, kind: str, name: str
) -> None:
    index = next(i for i, path in enumerate(MIGRATIONS) if path.name.startswith("0042"))
    apply_legacy_schema(migration_database, index + 1)
    with psycopg.connect("", dbname=migration_database) as connection:
        connection.execute(
            sql.SQL("ALTER TABLE synergia.user_emails DROP {} {} CASCADE").format(
                sql.SQL(kind), sql.Identifier(name)
            )
        )

    result = run_migrations(migration_database, MIGRATIONS[index].name, check=False)

    assert result.returncode != 0
    assert "0042_email_verification_origin.sql" in result.stderr
    assert "partial or incompatible" in result.stderr
    assert migration_count(migration_database) == 0


def test_email_verification_baseline_refuses_unvalidated_constraint(
    migration_database: str,
) -> None:
    index = next(i for i, path in enumerate(MIGRATIONS) if path.name.startswith("0042"))
    apply_legacy_schema(migration_database, index + 1)
    with psycopg.connect("", dbname=migration_database) as connection:
        definition = connection.execute(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid = 'synergia.user_emails'::regclass "
            "AND conname = 'ck_user_emails_verification_consistency'"
        ).fetchone()[0]
        connection.execute(
            "ALTER TABLE synergia.user_emails "
            "DROP CONSTRAINT ck_user_emails_verification_consistency"
        )
        connection.execute(
            sql.SQL(
                "ALTER TABLE synergia.user_emails ADD CONSTRAINT {} {} NOT VALID"
            ).format(
                sql.Identifier("ck_user_emails_verification_consistency"),
                sql.SQL(definition),
            )
        )

    result = run_migrations(migration_database, MIGRATIONS[index].name, check=False)

    assert result.returncode != 0
    assert "partial or incompatible" in result.stderr
    assert migration_count(migration_database) == 0


@pytest.mark.parametrize(
    "trigger", ["zz_nfp_graylog_metadata", "nfp_buckets_immutable"]
)
def test_nfp_baseline_refuses_disabled_operational_guard(migration_database, trigger):
    apply_legacy_schema(migration_database, len(MIGRATIONS))
    table = (
        "identity_access_events" if trigger.startswith("zz_") else "nfp_plan_buckets"
    )
    with psycopg.connect("", dbname=migration_database) as connection:
        connection.execute(
            sql.SQL("ALTER TABLE synergia.{} DISABLE TRIGGER {}").format(
                sql.Identifier(table), sql.Identifier(trigger)
            )
        )
    result = run_migrations(migration_database, MIGRATIONS[-1].name, check=False)
    assert result.returncode != 0
    assert "0044_create_nfp_collections.sql" in result.stderr
    assert migration_count(migration_database) == 0


@pytest.mark.parametrize(
    "damage,role,permission",
    [
        ("catalog_inactive", None, None),
        *(
            ("permission_inactive", None, permission)
            for permission in ("ai.assistance.read", "ai.assistance.generate")
        ),
        *(
            ("missing_grant", role, permission)
            for role in ("gestor", "analista")
            for permission in ("ai.assistance.read", "ai.assistance.generate")
        ),
        *(
            ("unexpected_grant", role, "ai.assistance.read")
            for role in ("admin", "operador", "consulta")
        ),
        ("revoked_grant", "analista", "ai.assistance.generate"),
        ("inactive_role", "gestor", None),
    ],
)
def test_ai_assistance_baseline_refuses_partial_access_contract(
    migration_database: str,
    damage: str,
    role: str | None,
    permission: str | None,
) -> None:
    index = next(i for i, path in enumerate(MIGRATIONS) if path.name.startswith("0037"))
    apply_legacy_schema(migration_database, index + 1)
    with psycopg.connect("", dbname=migration_database) as connection:
        if damage == "catalog_inactive":
            connection.execute(
                "UPDATE synergia.permission_catalog_versions SET is_active = false "
                "WHERE version = '1.6.0'"
            )
        elif damage == "permission_inactive":
            connection.execute(
                "UPDATE synergia.permissions SET is_active = false, "
                "deactivated_at = now() WHERE normalized_key = %s",
                (permission,),
            )
        elif damage == "inactive_role":
            connection.execute(
                "UPDATE synergia.roles SET is_active = false, deactivated_at = now() "
                "WHERE normalized_key = %s",
                (role,),
            )
        elif damage == "unexpected_grant":
            connection.execute(
                """INSERT INTO synergia.role_permissions (role_id, permission_id)
                SELECT r.id, p.id FROM synergia.roles r
                CROSS JOIN synergia.permissions p
                WHERE r.normalized_key = %s AND p.normalized_key = %s""",
                (role, permission),
            )
        else:
            operation = (
                "DELETE FROM synergia.role_permissions rp USING "
                if damage == "missing_grant"
                else "UPDATE synergia.role_permissions rp SET revoked_at = now() FROM "
            )
            connection.execute(
                operation
                + """synergia.roles r, synergia.permissions p
                WHERE rp.role_id = r.id AND rp.permission_id = p.id
                  AND r.normalized_key = %s AND p.normalized_key = %s""",
                (role, permission),
            )
    result = run_migrations(migration_database, MIGRATIONS[index].name, check=False)
    assert result.returncode != 0
    assert "partial or incompatible" in result.stderr
    assert MIGRATIONS[index].name in result.stderr
    assert migration_count(migration_database) == 0


@pytest.mark.parametrize("missing", ["provider", "reconciliations"])
def test_smtp_baseline_requires_provider_and_reconciliation_schema(
    migration_database: str, missing: str
) -> None:
    index = next(i for i, path in enumerate(MIGRATIONS) if path.name.startswith("0033"))
    apply_legacy_schema(migration_database, index + 1)
    with psycopg.connect("", dbname=migration_database) as connection:
        if missing == "provider":
            connection.execute(
                "ALTER TABLE synergia.email_deliveries "
                "DROP CONSTRAINT email_deliveries_provider_check, "
                "ADD CONSTRAINT email_deliveries_provider_check "
                "CHECK (provider IN ('local_capture'))"
            )
        else:
            connection.execute("DROP TABLE synergia.email_delivery_reconciliations")
    result = run_migrations(migration_database, MIGRATIONS[index].name, check=False)
    assert result.returncode != 0
    assert "partial or incompatible" in result.stderr
    assert migration_count(migration_database) == 0


@pytest.mark.parametrize("missing", ["view", "ledger", "trigger", "terminal_index"])
def test_audit_baseline_refuses_partial_export_contract(
    migration_database: str,
    missing: str,
) -> None:
    index = next(i for i, path in enumerate(MIGRATIONS) if path.name.startswith("0034"))
    apply_legacy_schema(migration_database, index + 1)
    with psycopg.connect("", dbname=migration_database) as connection:
        if missing == "view":
            connection.execute("DROP VIEW synergia.audit_event_catalog")
        elif missing == "ledger":
            connection.execute("DROP VIEW synergia.audit_event_catalog")
            connection.execute("DROP TABLE synergia.audit_export_events")
        elif missing == "trigger":
            connection.execute(
                "DROP TRIGGER audit_export_events_immutable "
                "ON synergia.audit_export_events"
            )
        else:
            connection.execute("DROP INDEX synergia.audit_export_events_one_result")
    result = run_migrations(migration_database, MIGRATIONS[index].name, check=False)
    assert result.returncode != 0
    assert "partial or incompatible" in result.stderr
    assert migration_count(migration_database) == 0


def test_runs_migrations_after_partial_baseline(migration_database: str) -> None:
    baseline_count = 25
    apply_legacy_schema(migration_database, baseline_count)

    result = run_migrations(migration_database, MIGRATIONS[baseline_count - 1].name)

    assert f"apply {MIGRATIONS[baseline_count].name}" in result.stdout
    assert migration_count(migration_database) == len(MIGRATIONS)


@pytest.mark.parametrize("missing", ["trigger", "history", "snapshot"])
def test_graylog_baseline_refuses_partial_contract(migration_database, missing):
    apply_legacy_schema(migration_database, len(MIGRATIONS))
    with psycopg.connect("", dbname=migration_database) as connection:
        if missing == "trigger":
            connection.execute(
                "ALTER TABLE synergia.identity_access_events "
                "DISABLE TRIGGER graylog_source_insert"
            )
        elif missing == "history":
            connection.execute("DROP TABLE synergia.graylog_delivery_history")
        else:
            connection.execute(
                "ALTER TABLE synergia.graylog_deliveries DROP COLUMN source_snapshot"
            )
    result = run_migrations(migration_database, MIGRATIONS[-1].name, check=False)
    assert result.returncode != 0
    assert "partial or incompatible" in result.stderr
    assert migration_count(migration_database) == 0


def test_rejects_incompatible_partial_baseline(migration_database: str) -> None:
    apply_legacy_schema(migration_database, 24)

    result = run_migrations(migration_database, MIGRATIONS[24].name, check=False)

    assert result.returncode != 0
    assert "partial or incompatible" in result.stderr
    assert migration_count(migration_database) == 0


def test_adoption_notices_a_missing_source_constraint_widening(
    migration_database: str,
) -> None:
    # 0031 only widens a CHECK, so adopting a database that stopped at 0030 as if
    # it had 0031 must be refused by the baseline probe.
    index = next(i for i, m in enumerate(MIGRATIONS) if m.name.startswith("0031"))
    apply_legacy_schema(migration_database, index)

    result = run_migrations(migration_database, MIGRATIONS[index].name, check=False)

    assert result.returncode != 0
    assert "partial or incompatible" in result.stderr
    assert migration_count(migration_database) == 0


@pytest.mark.parametrize(
    "widened",
    [
        ("file_inspections",),
        ("executions",),
        ("source_files",),
        ("executions", "source_files"),
        ("source_files", "file_inspections"),
    ],
)
def test_adoption_requires_every_source_constraint_to_be_widened(
    migration_database: str, widened: tuple[str, ...]
) -> None:
    index = next(i for i, m in enumerate(MIGRATIONS) if m.name.startswith("0031"))
    apply_legacy_schema(migration_database, index)
    with psycopg.connect("", dbname=migration_database) as connection:
        for table in widened:
            name = f"{table}_source_check"
            connection.execute(
                f"ALTER TABLE synergia.{table} DROP CONSTRAINT {name}, "
                f"ADD CONSTRAINT {name} CHECK (source IN "
                "('N-FP', 'OWM', 'GMES/OQC', 'TMS', 'WO Status'))"
            )
        connection.commit()

    result = run_migrations(migration_database, MIGRATIONS[index].name, check=False)

    assert result.returncode != 0
    assert "partial or incompatible" in result.stderr


def test_adoption_accepts_a_fully_widened_database(migration_database: str) -> None:
    apply_legacy_schema(migration_database, len(MIGRATIONS))

    run_migrations(migration_database, MIGRATIONS[-1].name)

    assert migration_count(migration_database) == len(MIGRATIONS)


def test_rejects_checksum_divergence(migration_database: str) -> None:
    run_migrations(migration_database)
    with psycopg.connect("", dbname=migration_database) as connection:
        connection.execute(
            "UPDATE public.synergia_schema_migrations SET sha256 = %s "
            "WHERE filename = %s",
            ("invalid", MIGRATIONS[0].name),
        )
        connection.commit()

    result = run_migrations(migration_database, check=False)

    assert result.returncode != 0
    assert "published migration changed" in result.stderr


def test_serializes_two_concurrent_runs(migration_database: str) -> None:
    command = [sys.executable, str(RUNNER)]
    environment = runner_environment(migration_database)
    first = subprocess.Popen(
        command, cwd=ROOT, env=environment, text=True, stderr=subprocess.PIPE
    )
    second = subprocess.Popen(
        command, cwd=ROOT, env=environment, text=True, stderr=subprocess.PIPE
    )

    assert first.wait(timeout=60) == 0, first.stderr.read()
    assert second.wait(timeout=60) == 0, second.stderr.read()
    assert migration_count(migration_database) == len(MIGRATIONS)


@pytest.mark.parametrize(
    "trigger",
    ["feedback_events_immutable", "feedback_mutation_guard", "feedback_audit_created"],
)
def test_feedback_baseline_requires_history_and_mutation_guards(
    migration_database: str, trigger: str
) -> None:
    apply_legacy_schema(migration_database, len(MIGRATIONS))
    table = "feedback_events" if trigger == "feedback_events_immutable" else "feedback"
    with psycopg.connect("", dbname=migration_database) as connection:
        connection.execute(
            sql.SQL("DROP TRIGGER {} ON synergia.{}").format(
                sql.Identifier(trigger), sql.Identifier(table)
            )
        )
    result = run_migrations(migration_database, MIGRATIONS[-1].name, check=False)
    assert result.returncode != 0
    assert "partial or incompatible" in result.stderr


@pytest.mark.parametrize(
    "missing",
    ["reservation_index", "immutable_trigger", "queue_trigger", "result_check"],
)
def test_ai_assistance_baseline_rejects_missing_guards(migration_database, missing):
    apply_legacy_schema(migration_database, len(MIGRATIONS))
    with psycopg.connect("", dbname=migration_database) as connection:
        if missing == "reservation_index":
            connection.execute("DROP INDEX synergia.ai_assistance_reservations")
        elif missing == "result_check":
            connection.execute(
                "ALTER TABLE synergia.ai_assistances "
                "DROP CONSTRAINT ai_assistances_result_check"
            )
        else:
            trigger = {
                "immutable_trigger": "ai_assistance_events_immutable",
                "queue_trigger": "graylog_ai_assistance_insert",
            }[missing]
            connection.execute(
                sql.SQL(
                    "ALTER TABLE synergia.ai_assistance_events DISABLE TRIGGER {}"
                ).format(sql.Identifier(trigger))
            )
    result = run_migrations(migration_database, MIGRATIONS[-1].name, check=False)
    assert result.returncode != 0
    assert "partial or incompatible" in result.stderr
    assert migration_count(migration_database) == 0


def test_ai_assistance_rate_baseline_rejects_missing_index(migration_database):
    apply_legacy_schema(migration_database, len(MIGRATIONS))
    with psycopg.connect("", dbname=migration_database) as connection:
        connection.execute("DROP INDEX synergia.ai_assistance_rate_attempts_lookup")
    result = run_migrations(migration_database, MIGRATIONS[-1].name, check=False)
    assert result.returncode != 0
    assert "0039_create_ai_assistance_rate_attempts.sql" in result.stderr


@pytest.mark.parametrize(
    "guard",
    [
        "index",
        "shape",
        "dataset",
        "nonunique",
        "immutable",
        "outbox",
        "wrong_terminal_key",
        "wrong_terminal_dataset",
    ],
)
def test_ai_observability_baseline_requires_operational_guards(
    migration_database, guard
):
    apply_legacy_schema(migration_database, len(MIGRATIONS))
    with psycopg.connect("", dbname=migration_database) as connection:
        if guard == "index":
            connection.execute("DROP INDEX synergia.ai_maintenance_terminal_once")
        elif guard == "nonunique":
            connection.execute("DROP INDEX synergia.ai_maintenance_terminal_once")
            connection.execute(
                "CREATE INDEX ai_maintenance_terminal_once "
                "ON synergia.data_operation_events (correlation_id)"
            )
        elif guard in {"wrong_terminal_key", "wrong_terminal_dataset"}:
            connection.execute("DROP INDEX synergia.ai_maintenance_terminal_once")
            column = "id" if guard == "wrong_terminal_key" else "correlation_id"
            datasets = (
                "'ai_assistance_results','ai_assistance_reservations'"
                if guard == "wrong_terminal_key"
                else "'quarantine'"
            )
            connection.execute(
                sql.SQL(
                    "CREATE UNIQUE INDEX ai_maintenance_terminal_once "
                    "ON synergia.data_operation_events ({}) WHERE dataset IN ({}) "
                    "AND outcome IN ('succeeded','failed')"
                ).format(sql.Identifier(column), sql.SQL(datasets))
            )
        elif guard in {"immutable", "outbox"}:
            trigger = (
                "data_operation_events_immutable"
                if guard == "immutable"
                else "graylog_source_insert"
            )
            connection.execute(
                sql.SQL(
                    "ALTER TABLE synergia.data_operation_events DISABLE TRIGGER {}"
                ).format(sql.Identifier(trigger))
            )
        elif guard == "shape":
            connection.execute(
                "ALTER TABLE synergia.data_operation_events "
                "DROP CONSTRAINT ai_maintenance_event_shape"
            )
        else:
            connection.execute(
                "ALTER TABLE synergia.data_operation_events "
                "DROP CONSTRAINT data_operation_events_dataset_check"
            )
    result = run_migrations(migration_database, MIGRATIONS[-1].name, check=False)
    assert result.returncode != 0
    assert "0040_add_ai_assistance_observability.sql" in result.stderr
    assert migration_count(migration_database) == 0
