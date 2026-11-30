"""PostgreSQL 16 integration tests for Issue #204 display context, RBAC, and no N+1."""
# ruff: noqa: E501

from __future__ import annotations

import hashlib
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb

from app.execution_monitoring import MonitoringRepository
from app.import_result_summary import read_import_result_summary
from app.imports import PostgresImportRepository
from app.queries import PostgresQueryRepository
from app.reports import PostgresReportRepository, _export_payload

pytestmark = [pytest.mark.integration]

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "database" / "migrations"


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


def _apply_migrations(url: str) -> None:
    with psycopg.connect(url) as conn:
        for migration in sorted(MIGRATIONS_DIR.glob("*.sql")):
            conn.execute(migration.read_text(encoding="utf-8"))
        conn.commit()


def test_issue_204_display_context_rbac_duplicate_reports_and_no_n_plus_one() -> None:
    base_url = _base_database_url()
    db_name = f"synergia_204_{uuid4().hex[:10]}"
    try:
        url = _create_temp_db(base_url, db_name)
        _apply_migrations(url)

        org_a = uuid4()
        org_b = uuid4()
        active_user = uuid4()
        inactive_user = uuid4()
        now = datetime(2026, 11, 29, 15, 0, 0, tzinfo=UTC)

        with psycopg.connect(url) as conn:
            conn.execute(
                "INSERT INTO synergia.iam_organizations (id, organization_code, display_name) "
                "VALUES (%s, 'org-a', 'Organização A'), (%s, 'org-b', 'Organização B')",
                (org_a, org_b),
            )
            conn.execute(
                "INSERT INTO synergia.identity_users (id, status, display_name, deactivated_at) "
                "VALUES (%s, 'active', 'Maria Operadora', NULL), (%s, 'inactive', 'Ex Operador', %s)",
                (active_user, inactive_user, now),
            )

            # 100 executions in org_a (1-file, multi-file, and legacy 0-file) + 1 in org_b
            for idx in range(100):
                exec_id = f"exec-a-{idx:03d}"
                conn.execute(
                    """INSERT INTO synergia.executions
                    (id, status, source, attempt, organization_id, initiated_by_user_id,
                     started_at, updated_at)
                    VALUES (%s, 'completed', 'N-FP', 1, %s, %s, %s, %s)""",
                    (
                        exec_id,
                        org_a,
                        active_user if idx % 2 == 0 else None,
                        now - timedelta(minutes=idx),
                        now - timedelta(minutes=idx),
                    ),
                )
                if idx == 0:
                    conn.execute(
                        """INSERT INTO synergia.source_files
                        (execution_id, source, file_name, extension, content_hash, storage_key)
                        VALUES (%s, 'N-FP', 'lote_unico_204.csv', 'csv', %s, %s)""",
                        (
                            exec_id,
                            hashlib.sha256(f"hash-single-{idx}".encode()).hexdigest(),
                            f"storage/{idx}",
                        ),
                    )
                elif idx == 1:
                    for part in range(3):
                        conn.execute(
                            """INSERT INTO synergia.source_files
                            (execution_id, source, file_name, extension, content_hash, storage_key)
                            VALUES (%s, 'N-FP', %s, 'csv', %s, %s)""",
                            (
                                exec_id,
                                f"parte_{part}.csv",
                                hashlib.sha256(
                                    f"hash-multi-{idx}-{part}".encode()
                                ).hexdigest(),
                                f"storage/{idx}/{part}",
                            ),
                        )

            # Execution in org_b + duplicate in org_a pointing to org_a and org_b
            conn.execute(
                """INSERT INTO synergia.executions
                (id, status, source, attempt, organization_id, initiated_by_user_id,
                 started_at, updated_at)
                VALUES ('exec-b-orig', 'completed_with_errors', 'OWM', 1, %s, %s, %s, %s)""",
                (org_b, active_user, now, now),
            )
            conn.execute(
                """INSERT INTO synergia.executions
                (id, status, source, attempt, organization_id, initiated_by_user_id,
                 duplicate_of_execution_id, started_at, updated_at)
                VALUES
                ('exec-a-dup-same', 'duplicate', 'N-FP', 1, %s, %s, 'exec-a-000', %s, %s),
                ('exec-a-dup-cross', 'duplicate', 'N-FP', 1, %s, %s, 'exec-b-orig', %s, %s)""",
                (org_a, active_user, now, now, org_a, active_user, now, now),
            )

            # Reports: one requested by active user, one by inactive user
            report_active = uuid4()
            report_inactive = uuid4()
            ver_active = uuid4()
            ver_inactive = uuid4()
            conn.execute(
                "INSERT INTO synergia.reports (id, report_type, organization_id, created_by_user_id) "
                "VALUES (%s, 'workorder_consolidated', %s, %s), (%s, 'oqc_summary', %s, %s)",
                (report_active, org_a, active_user, report_inactive, org_a, inactive_user),
            )
            conn.execute(
                """INSERT INTO synergia.report_versions
                (id, report_id, version, state, completeness, organization_id, execution_id,
                 requested_by_user_id, reference_at, filters, schema_version, created_at, completed_at)
                VALUES
                (%s, %s, 1, 'succeeded', 'complete', %s, 'exec-a-000', %s, %s, %s, '1.1.0', %s, %s),
                (%s, %s, 2, 'succeeded', 'partial', %s, 'exec-a-001', %s, %s, %s, '1.1.0', %s, %s)""",
                (
                    ver_active,
                    report_active,
                    org_a,
                    active_user,
                    now,
                    Jsonb({}),
                    now,
                    now,
                    ver_inactive,
                    report_inactive,
                    org_a,
                    inactive_user,
                    now,
                    Jsonb({}),
                    now,
                    now,
                ),
            )
            conn.commit()

        # 1. Monitoring catalog with 100 records in single SQL query (no N+1)
        monitoring = MonitoringRepository(url)
        executed_queries = 0
        original_connect = monitoring._connect

        class CountingConnection:
            def __init__(self, inner):
                self._inner = inner

            def __enter__(self):
                self._inner.__enter__()
                return self

            def __exit__(self, *args):
                return self._inner.__exit__(*args)

            def execute(self, *args, **kwargs):
                nonlocal executed_queries
                executed_queries += 1
                return self._inner.execute(*args, **kwargs)

        monitoring._connect = lambda: CountingConnection(original_connect())  # type: ignore[method-assign]
        items, total = monitoring.catalog(
            organization_scopes=frozenset({org_a}),
            organization_id=None,
            status=None,
            lifecycle=None,
            source=None,
            file_type=None,
            date_from=None,
            date_to=None,
            execution_id=None,
            page=1,
            page_size=100,
            sort="newest",
        )
        assert total == 102
        assert len(items) == 100
        # Snapshot setup + count + 1 page query = 3 statements total (no N+1!)
        assert executed_queries <= 4

        by_id = {item["execution_id"]: item for item in items}
        assert by_id["exec-a-000"]["display_context"].file_name == "lote_unico_204.csv"
        assert by_id["exec-a-000"]["display_context"].file_count == 1
        assert by_id["exec-a-001"]["display_context"].file_name is None
        assert by_id["exec-a-001"]["display_context"].file_count == 3
        assert by_id["exec-a-002"]["display_context"].file_name is None
        assert by_id["exec-a-002"]["display_context"].file_count == 0
        assert "exec-b-orig" not in by_id

        # 2. Execution detail includes display_context
        queries_repo = PostgresQueryRepository(url)
        detail = queries_repo.get_execution("exec-a-000")
        assert detail is not None
        assert detail["display_context"].file_name == "lote_unico_204.csv"

        # 3. Duplicate context respects organization scope and active user status
        with psycopg.connect(url) as conn:
            same_org_summary = read_import_result_summary(
                conn, "exec-a-dup-same", organization_scopes=frozenset({org_a})
            )
            cross_org_summary = read_import_result_summary(
                conn, "exec-a-dup-cross", organization_scopes=frozenset({org_a})
            )
        assert same_org_summary is not None
        assert same_org_summary.duplicate_of_execution_id == "exec-a-000"
        assert same_org_summary.duplicate_of is not None
        assert (
            same_org_summary.duplicate_of.submitted_by_display_name == "Maria Operadora"
        )
        assert same_org_summary.duplicate_of.outcome == "completed"

        assert cross_org_summary is not None
        assert cross_org_summary.duplicate_of_execution_id is None
        assert cross_org_summary.duplicate_of is None

        import_repo = PostgresImportRepository(url)
        origin = import_repo.get_duplicate_origin("exec-a-000")
        assert origin is not None
        assert origin["submitted_by_display_name"] == "Maria Operadora"

        # 4. Reports: batch execution_display_context, inactive user masked, safe filename
        report_repo = PostgresReportRepository(url)
        report_items, report_total = report_repo.list_reports(
            organization_ids=frozenset({org_a}),
            report_type=None,
            state=None,
            execution_id=None,
            page=1,
            page_size=25,
            sort="newest",
        )
        assert report_total == 2
        reports_by_id = {item["report_id"]: item for item in report_items}
        assert (
            reports_by_id[report_active]["requested_by_display_name"]
            == "Maria Operadora"
        )
        assert (
            reports_by_id[report_active]["execution_display_context"].file_name
            == "lote_unico_204.csv"
        )
        # Inactive user name is NOT exposed (UI renders "Usuário não disponível")
        assert reports_by_id[report_inactive]["requested_by_display_name"] is None
        assert (
            reports_by_id[report_inactive]["execution_display_context"].file_count == 3
        )
        assert (
            reports_by_id[report_inactive]["execution_display_context"].file_name
            is None
        )

        _, _, filename = _export_payload(
            {
                **reports_by_id[report_active],
                "data": {
                    "kind": "workorder_consolidated",
                    "count": 0,
                    "workorders": [],
                },
            },
            "csv",
        )
        assert filename.startswith("consolidado-workorders-20261129-150000-v1-")
        assert filename.endswith(".csv")
    finally:
        _drop_temp_db(base_url, db_name)
