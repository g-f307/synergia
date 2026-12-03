from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from app.db_roles import provision_database_roles

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]


def _run_migrations(database_url: str) -> None:
    completed = subprocess.run(
        [sys.executable, str(ROOT / "scripts/apply_migrations.py")],
        env={**os.environ, "DATABASE_URL": database_url},
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout


def _admin_url() -> str:
    url = os.environ.get("SYNERGIA_PG_TEST_ADMIN_URL") or os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip(
            "PostgreSQL 16 integration requires DATABASE_URL or "
            "SYNERGIA_PG_TEST_ADMIN_URL"
        )
    return url


def _role_url(admin_url: str, *, dbname: str, user: str, password: str) -> str:
    parts = conninfo_to_dict(admin_url)
    return make_conninfo(
        host=parts.get("host", "127.0.0.1"),
        port=parts.get("port", "5432"),
        dbname=dbname,
        user=user,
        password=password,
    )


def _create_temp_db(admin_url: str, dbname: str) -> None:
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))


def _drop_temp_db_and_roles(admin_url: str, dbname: str, roles: list[str]) -> None:
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = %s AND pid <> pg_backend_pid()",
            (dbname,),
        )
        conn.execute(
            sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(dbname))
        )
        for role in roles:
            conn.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))


def test_real_postgres_least_privilege_empty_db_migrator_and_runtime() -> None:
    admin_url = _admin_url()
    suffix = uuid4().hex[:8]
    dbname = f"syn_201_empty_{suffix}"
    migrator = f"syn_mig_{suffix}"
    runtime = f"syn_run_{suffix}"
    mig_pw = f"mig-pw-{suffix}-secret"
    run_pw = f"run-pw-{suffix}-secret"
    admin_user = conninfo_to_dict(admin_url).get("user", "synergia")

    _create_temp_db(admin_url, dbname)
    try:
        db_admin_url = _role_url(
            admin_url,
            dbname=dbname,
            user=admin_user,
            password=conninfo_to_dict(admin_url).get("password", ""),
        )
        # 1. DBA provisions migrator and runtime roles on empty DB
        with psycopg.connect(db_admin_url, autocommit=False) as conn:
            summary = provision_database_roles(
                conn,
                dbname=dbname,
                migrator_role=migrator,
                migrator_password=mig_pw,
                runtime_role=runtime,
                runtime_password=run_pw,
                admin_role=admin_user,
            )
            conn.commit()
        assert summary["migrator_role"] == migrator
        assert mig_pw not in str(summary)
        assert run_pw not in str(summary)

        # 2. Migrator (non-superuser) applies ALL 42 migrations cleanly
        migrator_url = _role_url(
            admin_url, dbname=dbname, user=migrator, password=mig_pw
        )
        _run_migrations(migrator_url)
        with psycopg.connect(db_admin_url) as conn:
            applied_count = conn.execute(
                "SELECT count(*) FROM public.synergia_schema_migrations"
            ).fetchone()[0]
        assert applied_count >= 42

        # 3. DBA applies least-privilege grants (idempotent, --grant-only)
        with psycopg.connect(db_admin_url, autocommit=False) as conn:
            grants = provision_database_roles(
                conn,
                dbname=dbname,
                migrator_role=migrator,
                migrator_password=None,
                runtime_role=runtime,
                runtime_password=None,
                admin_role=admin_user,
                grant_only=True,
            )
            conn.commit()
        assert grants["grants"]["append_only_tables"] == 27
        assert grants["grants"]["delete_allowed_tables"] == 7
        assert grants["grants"]["mutable_tables"] >= 45
        assert grants["grants"]["views"] >= 1
        assert grants["grants"]["sequences"] > 0
        assert grants["grants"]["functions"] > 0

        # 4. Verify role attributes, zero ownership, and zero indirect membership
        with psycopg.connect(db_admin_url) as conn:
            attrs = conn.execute(
                """
                SELECT rolsuper, rolcreatedb, rolcreaterole,
                       rolreplication, rolbypassrls
                FROM pg_roles
                WHERE rolname = %s
                """,
                (runtime,),
            ).fetchone()
            assert attrs == (False, False, False, False, False)

            indirect_mig = conn.execute(
                "SELECT pg_has_role(%s, %s, 'MEMBER')", (runtime, migrator)
            ).fetchone()[0]
            indirect_admin = conn.execute(
                "SELECT pg_has_role(%s, %s, 'MEMBER')", (runtime, admin_user)
            ).fetchone()[0]
            assert indirect_mig is False
            assert indirect_admin is False

            owned_tables = conn.execute(
                "SELECT count(*) FROM pg_tables WHERE tableowner = %s", (runtime,)
            ).fetchone()[0]
            assert owned_tables == 0

            view_owners = conn.execute(
                "SELECT viewname, viewowner FROM pg_views "
                "WHERE schemaname = 'synergia' ORDER BY viewname"
            ).fetchall()
            assert len(view_owners) >= 1
            assert all(owner == migrator for _, owner in view_owners)

        # 5. Negative SQL denials as runtime role
        runtime_url = _role_url(admin_url, dbname=dbname, user=runtime, password=run_pw)
        with psycopg.connect(runtime_url, autocommit=True) as conn:
            for forbidden_sql in (
                "CREATE TABLE synergia.evil_ddl (id int)",
                "CREATE TABLE public.evil_public (id int)",
                "ALTER TABLE synergia.executions ADD COLUMN evil_col text",
                "DROP TABLE synergia.executions",
                "TRUNCATE TABLE synergia.rate_limit_buckets",
                "UPDATE synergia.audit_events SET event_type = 'tampered'",
                "DELETE FROM synergia.audit_events",
                "DELETE FROM synergia.identity_access_events",
                "UPDATE synergia.report_email_revisions SET revision=2",
                "DELETE FROM synergia.report_email_revisions",
                "UPDATE synergia.report_email_events SET revision=2",
                "DELETE FROM synergia.report_email_events",
                "DELETE FROM synergia.report_email_packages",
                "UPDATE synergia.report_email_attachments SET content='tampered'",
                "SELECT * FROM public.synergia_schema_migrations",
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(forbidden_sql)

        # 6. Positive operational DML journeys as runtime role
        org_id = str(uuid4())
        user_id = str(uuid4())
        exec_id = f"exec-201-{suffix}"
        with psycopg.connect(runtime_url, autocommit=False) as conn:
            conn.execute(
                "INSERT INTO synergia.iam_organizations "
                "(id, organization_code, display_name) VALUES (%s, %s, %s)",
                (org_id, f"syn201_{suffix}", "Org 201"),
            )
            conn.execute(
                "INSERT INTO synergia.identity_users (id, display_name, status) "
                "VALUES (%s, %s, 'active')",
                (user_id, "Runtime User 201"),
            )
            conn.execute(
                "INSERT INTO synergia.user_emails "
                "(user_id, email, is_primary, is_verified, verification_status) "
                "VALUES (%s, 'rt201@example.invalid', true, false, 'unverified')",
                (user_id,),
            )
            conn.execute(
                "INSERT INTO synergia.executions (id, organization_id, status, source) "
                "VALUES (%s, %s, 'pending', 'N-FP')",
                (exec_id, org_id),
            )
            key_hash = "0" * 64
            conn.execute(
                "INSERT INTO synergia.rate_limit_buckets "
                "(operation, dimension, key_hash, window_started_at, "
                "window_expires_at, request_count) "
                "VALUES ('login', 'ip', %s, now(), now() + interval '1 minute', 1)",
                (key_hash,),
            )
            conn.execute(
                "DELETE FROM synergia.rate_limit_buckets "
                "WHERE operation = 'login' AND dimension = 'ip' AND key_hash = %s",
                (key_hash,),
            )
            conn.commit()

        # 6b. Indirect role inheritance regression: runtime -> group -> migrator
        group_role = f"syn_grp_{suffix}"
        with psycopg.connect(db_admin_url, autocommit=False) as conn:
            conn.execute(
                sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(group_role))
            )
            conn.execute(
                sql.SQL("GRANT {} TO {}").format(
                    sql.Identifier(migrator), sql.Identifier(group_role)
                )
            )
            conn.execute(
                sql.SQL("GRANT {} TO {}").format(
                    sql.Identifier(group_role), sql.Identifier(runtime)
                )
            )
            # Re-running provisioner must revoke the indirect inheritance chain
            provision_database_roles(
                conn,
                dbname=dbname,
                migrator_role=migrator,
                migrator_password=None,
                runtime_role=runtime,
                runtime_password=None,
                admin_role=admin_user,
                grant_only=True,
            )
            conn.commit()
            assert (
                conn.execute(
                    "SELECT pg_has_role(%s, %s, 'MEMBER')", (runtime, migrator)
                ).fetchone()[0]
                is False
            )
            assert (
                conn.execute(
                    "SELECT pg_has_role(%s, %s, 'MEMBER')", (runtime, group_role)
                ).fetchone()[0]
                is False
            )
            conn.execute(
                sql.SQL("DROP ROLE {}").format(sql.Identifier(group_role))
            )
            conn.commit()

        with psycopg.connect(runtime_url, autocommit=True) as conn:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("CREATE TABLE synergia.indirect_ddl (id int)")

        # 6c. Report v1 -> v2 generation under restricted runtime (no UPDATE on reports)
        from datetime import UTC, datetime
        from uuid import UUID

        from app.authorization import ActorContext
        from app.reports import CreateReportRequest, PostgresReportRepository

        session_id = uuid4()
        org_uuid = UUID(org_id)
        user_uuid = UUID(user_id)
        # Create active session and mark execution completed so report generation runs
        completed_exec_id = f"exec-201-done-{suffix}"
        with psycopg.connect(runtime_url, autocommit=False) as conn:
            conn.execute(
                "INSERT INTO synergia.identity_sessions "
                "(id, user_id, authentication_method, idle_expires_at, "
                "absolute_expires_at) "
                "VALUES (%s, %s, 'local_password', "
                "now() + interval '1 hour', now() + interval '4 hours')",
                (session_id, user_uuid),
            )
            conn.execute(
                "INSERT INTO synergia.executions "
                "(id, organization_id, status, source, finished_at) "
                "VALUES (%s, %s, 'completed', 'N-FP', now())",
                (completed_exec_id, org_id),
            )
            conn.commit()

        actor = ActorContext(
            user_id=user_uuid,
            session_id=session_id,
            token_id=uuid4(),
            permissions={
                "report.generate": frozenset({org_uuid}),
                "report.read": frozenset({org_uuid}),
            },
            correlation_id=uuid4(),
        )
        report_repo = PostgresReportRepository(runtime_url)
        ref_time = datetime.now(UTC)
        v1 = report_repo.generate(
            CreateReportRequest(
                report_type="workorder_consolidated",
                organization_id=org_uuid,
                execution_id=completed_exec_id,
                reference_at=ref_time,
            ),
            actor,
        )
        assert v1["version"] == 1
        v2 = report_repo.generate(
            CreateReportRequest(
                report_type="workorder_consolidated",
                organization_id=org_uuid,
                execution_id=completed_exec_id,
                reference_at=ref_time,
            ),
            actor,
            report_id=UUID(str(v1["report_id"])),
        )
        assert v2["version"] == 2
        with psycopg.connect(runtime_url, autocommit=True) as conn:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(
                    "UPDATE synergia.reports SET report_type = 'tampered' "
                    "WHERE id = %s",
                    (v1["report_id"],),
                )

            # 6d. Notification projection journey under restricted runtime:
            # report_events trigger projects internal notification and links
            # notification_occurrences.notification_id (NULL -> NOT NULL only).
            notif_rows = conn.execute(
                """
                SELECT id, notification_type, state, occurrence_count
                FROM synergia.notifications
                WHERE recipient_user_id = %s
                ORDER BY created_at
                """,
                (user_uuid,),
            ).fetchall()
            assert len(notif_rows) == 2
            for _, notif_type, notif_state, occurrence_count in notif_rows:
                assert notif_type == "report.succeeded"
                assert notif_state == "unread"
                assert occurrence_count == 1
            notif_id = notif_rows[0][0]

            linked_occurrences = conn.execute(
                """
                SELECT count(*)
                FROM synergia.notification_occurrences
                WHERE recipient_user_id = %s AND notification_id IS NOT NULL
                """,
                (user_uuid,),
            ).fetchone()[0]
            assert linked_occurrences == 2

            # Other columns remain protected by PostgreSQL column-level privilege
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(
                    "UPDATE synergia.notification_occurrences "
                    "SET projection_key = 'tampered' WHERE notification_id = %s",
                    (notif_id,),
                )
            # Re-updating a linked notification_id is blocked by immutability trigger
            with pytest.raises(
                psycopg.errors.CheckViolation,
                match="notification_occurrence_is_immutable",
            ):
                conn.execute(
                    "UPDATE synergia.notification_occurrences "
                    "SET notification_id = %s WHERE notification_id = %s",
                    (uuid4(), notif_id),
                )
            # DELETE remains forbidden by table privilege
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(
                    "DELETE FROM synergia.notification_occurrences "
                    "WHERE notification_id = %s",
                    (notif_id,),
                )

        # 6e. Full operational journeys under restricted runtime:
        # login, import, approval decision, audit query/export, Graylog backfill
        from datetime import timedelta

        from psycopg.rows import dict_row

        from app.approvals import ApprovalRepository
        from app.audit import AuditQuery, AuditRepository
        from app.auth.config import AuthConfig
        from app.auth.repository import PostgresAuthRepository
        from app.auth.security import PasswordVerifier
        from app.auth.service import AuthService
        from app.graylog_delivery import GraylogRepository
        from app.imports import PostgresImportRepository

        # 6e.1 Login journey under restricted runtime
        verifier = PasswordVerifier()
        login_email = "rt201@example.invalid"
        login_pw = f"Syn201!Pass-{suffix}"
        approver_id = uuid4()
        approver_session_id = uuid4()
        with psycopg.connect(runtime_url, autocommit=False) as conn:
            conn.execute(
                "UPDATE synergia.identity_users "
                "SET local_password_hash = %s WHERE id = %s",
                (verifier.hasher.hash(login_pw), user_uuid),
            )
            conn.execute(
                "INSERT INTO synergia.identity_users (id, display_name, status) "
                "VALUES (%s, %s, 'active')",
                (approver_id, "Approver 201"),
            )
            conn.execute(
                "INSERT INTO synergia.user_emails "
                "(user_id, email, is_primary, is_verified, verification_status) "
                "VALUES (%s, %s, true, false, 'unverified')",
                (approver_id, f"approver201-{suffix}@example.invalid"),
            )
            conn.execute(
                "INSERT INTO synergia.identity_sessions "
                "(id, user_id, authentication_method, idle_expires_at, "
                "absolute_expires_at) "
                "VALUES (%s, %s, 'local_password', "
                "now() + interval '1 hour', now() + interval '4 hours')",
                (approver_session_id, approver_id),
            )
            gestor_role_id = conn.execute(
                "SELECT id FROM synergia.roles "
                "WHERE normalized_key = 'gestor' AND is_active LIMIT 1"
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO synergia.user_role_assignments "
                "(user_id, role_id, organization_id) VALUES (%s, %s, %s)",
                (approver_id, gestor_role_id, org_uuid),
            )
            conn.commit()

        auth_service = AuthService(
            PostgresAuthRepository(runtime_url),
            AuthConfig(
                environment="test",
                local_auth_enabled=True,
                signing_key=f"syn201-test-signing-key-{suffix}-0123456789",
                issuer="synergia-test",
                audience="synergia-api",
                cookie_secure=False,
            ),
            passwords=verifier,
        )
        login_session, refresh_token, _ = auth_service.login(
            login_email, login_pw, "127.0.0.1", "pytest-201"
        )
        assert login_session.user_id == user_uuid
        assert refresh_token

        # 6e.2 Import journey under restricted runtime
        import_repo = PostgresImportRepository(runtime_url)
        import_exec_id = f"exec-201-imp-{suffix}"
        file_digest = (f"{suffix}" * 8)[:64]
        import_repo.start(
            import_exec_id,
            source="N-FP",
            actor_type="user",
            actor=str(user_uuid),
            organization_id=org_uuid,
            user_id=user_uuid,
            session_id=login_session.session_id,
        )
        source_file_id, dup_exec = import_repo.claim_file(
            import_exec_id,
            file_name="planilha_201.xlsx",
            extension="xlsx",
            size_bytes=128,
            digest=file_digest,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            storage_key=f"imports/{import_exec_id}/planilha_201.xlsx",
            source="N-FP",
        )
        assert source_file_id is not None
        assert dup_exec is None
        assert import_repo.claim_processing(import_exec_id, [file_digest]) is None
        import_repo.transition_execution(
            import_exec_id, "validating", "restricted_runtime_check"
        )
        import_repo.transition_execution(
            import_exec_id, "normalizing", "restricted_runtime_check"
        )
        import_repo.transition_execution(
            import_exec_id, "consolidating", "restricted_runtime_check"
        )
        import_repo.transition_execution(
            import_exec_id, "applying_rules", "restricted_runtime_check"
        )
        import_repo.mark_completed(import_exec_id)
        assert import_repo.get(import_exec_id)["status"] == "completed"

        # 6e.3 Approval decision journey under restricted runtime
        with psycopg.connect(runtime_url, autocommit=False) as conn:
            workorder_id = conn.execute(
                """
                INSERT INTO synergia.workorders (
                    workorder_number, execution_id, source_file_id
                ) VALUES ('WO-201-1', %s, %s)
                RETURNING id
                """,
                (import_exec_id, source_file_id),
            ).fetchone()[0]
            pending_id = conn.execute(
                """
                INSERT INTO synergia.pending_items (
                    workorder_id, execution_id, source_file_id,
                    category, reason, status
                ) VALUES (
                    %s, %s, %s, 'divergence', 'Divergencia sintetica 201', 'open'
                ) RETURNING id
                """,
                (workorder_id, import_exec_id, source_file_id),
            ).fetchone()[0]
            conn.commit()

        requester_actor = ActorContext(
            user_id=user_uuid,
            session_id=login_session.session_id,
            token_id=uuid4(),
            permissions={
                "approval.read": frozenset({org_uuid}),
                "approval.submit": frozenset({org_uuid}),
                "approval.assign": frozenset({org_uuid}),
            },
            correlation_id=uuid4(),
        )
        approver_actor = ActorContext(
            user_id=approver_id,
            session_id=approver_session_id,
            token_id=uuid4(),
            permissions={
                "approval.read": frozenset({org_uuid}),
                "approval.decide": frozenset({org_uuid}),
            },
            correlation_id=uuid4(),
        )
        approval_repo = ApprovalRepository(runtime_url)
        created_req = approval_repo.create(
            pending_id, "Submissao para decisao 201", requester_actor
        )
        assert created_req is not None
        assigned_req = approval_repo.assign(
            created_req["id"],
            approver_id,
            created_req["version"],
            "Atribuicao para aprovador 201",
            requester_actor,
        )
        decided_req = approval_repo.decide(
            assigned_req["id"],
            "approved",
            assigned_req["version"],
            "Aprovado em runtime restrito",
            True,
            approver_actor,
        )
        assert decided_req["state"] == "approved"

        # 6e.4 Audit catalog query, export, and Graylog backfill (restricted runtime)
        audit_repo = AuditRepository(runtime_url)
        now_utc = datetime.now(UTC)
        audit_query = AuditQuery(
            organization_id=org_uuid,
            occurred_from=now_utc - timedelta(hours=1),
            occurred_to=now_utc + timedelta(minutes=5),
        )
        audit_rows, audit_total = audit_repo.read(audit_query, limit=50)
        assert audit_total >= 1
        assert len(audit_rows) >= 1
        export_id = uuid4()
        audit_repo.record_export(
            export_id,
            "succeeded",
            requester_actor,
            audit_query,
            count=audit_total,
        )
        graylog_repo = GraylogRepository(runtime_url)
        with psycopg.connect(runtime_url, row_factory=dict_row) as conn:
            queued, completed_window = graylog_repo.backfill(
                conn,
                "audit_events",
                now_utc - timedelta(hours=1),
                now_utc + timedelta(minutes=5),
                100,
                user_uuid,
                uuid4(),
            )
            assert completed_window is True
            assert queued >= 0

        with psycopg.connect(runtime_url, autocommit=True) as conn:
            for forbidden_audit_sql in (
                "UPDATE synergia.audit_export_events SET action = 'tampered'",
                "DELETE FROM synergia.audit_export_events",
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(forbidden_audit_sql)

        # 7. Candidate new migration by migrator + explicit grant-only update
        with psycopg.connect(migrator_url, autocommit=False) as conn:
            conn.execute(
                "CREATE TABLE synergia.candidate_201_check "
                "(id bigserial PRIMARY KEY, note text NOT NULL)"
            )
            conn.commit()
        with psycopg.connect(db_admin_url, autocommit=False) as conn:
            provision_database_roles(
                conn,
                dbname=dbname,
                migrator_role=migrator,
                migrator_password=None,
                runtime_role=runtime,
                runtime_password=None,
                admin_role=admin_user,
                grant_only=True,
            )
            conn.commit()
        with psycopg.connect(runtime_url, autocommit=False) as conn:
            conn.execute(
                "INSERT INTO synergia.candidate_201_check (note) VALUES ('ok')"
            )
            row = conn.execute(
                "SELECT note FROM synergia.candidate_201_check"
            ).fetchone()
            assert row == ("ok",)
            conn.commit()
    finally:
        _drop_temp_db_and_roles(admin_url, dbname, [runtime, migrator])


def test_real_postgres_existing_database_transition_preserves_data() -> None:
    admin_url = _admin_url()
    suffix = uuid4().hex[:8]
    dbname = f"syn_201_exist_{suffix}"
    migrator = f"syn_emig_{suffix}"
    runtime = f"syn_erun_{suffix}"
    mig_pw = f"emig-pw-{suffix}-secret"
    run_pw = f"erun-pw-{suffix}-secret"
    admin_user = conninfo_to_dict(admin_url).get("user", "synergia")

    _create_temp_db(admin_url, dbname)
    try:
        db_admin_url = _role_url(
            admin_url,
            dbname=dbname,
            user=admin_user,
            password=conninfo_to_dict(admin_url).get("password", ""),
        )
        # Simulate legacy database created and populated by admin role
        _run_migrations(db_admin_url)
        org_id = str(uuid4())
        with psycopg.connect(db_admin_url, autocommit=False) as conn:
            conn.execute(
                "INSERT INTO synergia.iam_organizations "
                "(id, organization_code, display_name) VALUES (%s, %s, %s)",
                (org_id, f"leg201_{suffix}", "Legacy Org"),
            )
            conn.commit()

        # Run DBA transition script twice (idempotency check)
        with psycopg.connect(db_admin_url, autocommit=False) as conn:
            provision_database_roles(
                conn,
                dbname=dbname,
                migrator_role=migrator,
                migrator_password=mig_pw,
                runtime_role=runtime,
                runtime_password=run_pw,
                admin_role=admin_user,
            )
            provision_database_roles(
                conn,
                dbname=dbname,
                migrator_role=migrator,
                migrator_password=mig_pw,
                runtime_role=runtime,
                runtime_password=run_pw,
                admin_role=admin_user,
            )
            conn.commit()

        # Verify existing data is intact, view ownership moved to migrator,
        # and audit catalog + Graylog backfill work under restricted runtime.
        with psycopg.connect(db_admin_url) as conn:
            view_owners = conn.execute(
                "SELECT viewname, viewowner FROM pg_views "
                "WHERE schemaname = 'synergia' ORDER BY viewname"
            ).fetchall()
            assert len(view_owners) >= 1
            assert all(owner == migrator for _, owner in view_owners)

        from datetime import UTC, datetime, timedelta
        from uuid import UUID

        from psycopg.rows import dict_row

        from app.audit import AuditQuery, AuditRepository
        from app.authorization import ActorContext
        from app.graylog_delivery import GraylogRepository

        runtime_url = _role_url(admin_url, dbname=dbname, user=runtime, password=run_pw)
        with psycopg.connect(runtime_url, autocommit=True) as conn:
            row = conn.execute(
                "SELECT organization_code, display_name "
                "FROM synergia.iam_organizations WHERE id = %s",
                (org_id,),
            ).fetchone()
            assert row == (f"leg201_{suffix}", "Legacy Org")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("TRUNCATE TABLE synergia.iam_organizations")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("UPDATE synergia.audit_events SET event_type = 'tampered'")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("DELETE FROM synergia.audit_export_events")

        # Insert an audit event as runtime, then read via audit_event_catalog
        # view, record export, and run Graylog backfill.
        leg_user_id = uuid4()
        leg_session_id = uuid4()
        with psycopg.connect(runtime_url, autocommit=False) as conn:
            conn.execute(
                "INSERT INTO synergia.identity_users (id, display_name, status) "
                "VALUES (%s, 'Legacy Runtime User', 'active')",
                (leg_user_id,),
            )
            conn.execute(
                "INSERT INTO synergia.identity_sessions "
                "(id, user_id, authentication_method, idle_expires_at, "
                "absolute_expires_at) "
                "VALUES (%s, %s, 'local_password', "
                "now() + interval '1 hour', now() + interval '4 hours')",
                (leg_session_id, leg_user_id),
            )
            leg_exec_id = f"exec-leg-201-{suffix}"
            conn.execute(
                "INSERT INTO synergia.executions "
                "(id, organization_id, status, source) "
                "VALUES (%s, %s, 'completed', 'N-FP')",
                (leg_exec_id, org_id),
            )
            conn.execute(
                "INSERT INTO synergia.audit_events "
                "(execution_id, entity_type, entity_id, event_type, payload) "
                "VALUES (%s, 'execution', %s, 'legacy.transition.check', "
                "'{}'::jsonb)",
                (leg_exec_id, leg_exec_id),
            )
            conn.commit()

        now_utc = datetime.now(UTC)
        leg_query = AuditQuery(
            organization_id=UUID(org_id),
            occurred_from=now_utc - timedelta(hours=1),
            occurred_to=now_utc + timedelta(minutes=5),
        )
        audit_repo = AuditRepository(runtime_url)
        rows, total = audit_repo.read(leg_query, limit=20)
        assert total >= 1
        assert len(rows) >= 1
        leg_actor = ActorContext(
            user_id=leg_user_id,
            session_id=leg_session_id,
            token_id=uuid4(),
            permissions={"audit.read": frozenset({UUID(org_id)})},
            correlation_id=uuid4(),
        )
        audit_repo.record_export(
            uuid4(), "succeeded", leg_actor, leg_query, count=total
        )
        with psycopg.connect(runtime_url, row_factory=dict_row) as conn:
            queued, completed_window = GraylogRepository(runtime_url).backfill(
                conn,
                "audit_events",
                now_utc - timedelta(hours=1),
                now_utc + timedelta(minutes=5),
                100,
                leg_user_id,
                uuid4(),
            )
            assert completed_window is True
            assert queued >= 1
    finally:
        _drop_temp_db_and_roles(admin_url, dbname, [runtime, migrator])
