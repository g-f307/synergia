from __future__ import annotations

import re
from collections.abc import Iterable

import psycopg
from psycopg import sql

ROLE_NAME_PATTERN = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

# Immutable audit and history tables: runtime may only SELECT and INSERT.
APPEND_ONLY_TABLES: frozenset[str] = frozenset(
    {
        "ai_assistance_events",
        "approval_events",
        "approval_policy_activation_events",
        "audit_events",
        "audit_export_events",
        "data_operation_events",
        "email_delivery_attempts",
        "email_delivery_reconciliations",
        "execution_state_transitions",
        "feedback_events",
        "gmes_production_facts",
        "gmes_publications",
        "graylog_delivery_history",
        "identity_access_events",
        "nfp_plan_buckets",
        "nfp_publications",
        "notification_events",
        "notification_occurrences",
        "notification_template_events",
        "observability_events",
        "report_artifacts",
        "report_email_revisions",
        "report_email_events",
        "report_email_packages",
        "report_email_attachments",
        "report_events",
        "reports",
    }
)

# Narrow column-level UPDATE exceptions on append-only tables where a PostgreSQL
# immutability trigger restricts the transition (e.g. NULL -> NOT NULL link).
APPEND_ONLY_COLUMN_UPDATES: dict[str, tuple[str, ...]] = {
    "notification_occurrences": ("notification_id",),
}

# Operational tables where runtime legitimately executes DELETE (retention,
# rate-limiting, login attempts, idempotency rollback, and rejected uploads).
RUNTIME_DELETE_TABLES: frozenset[str] = frozenset(
    {
        "ai_assistance_rate_attempts",
        "ai_assistances",
        "execution_idempotency",
        "identity_login_attempts",
        "rate_limit_buckets",
        "rate_limit_events",
        "report_email_preview_attachments",
        "report_email_previews",
        "source_files",
    }
)


def _validate_role_name(name: str, label: str) -> str:
    cleaned = name.strip()
    if not ROLE_NAME_PATTERN.fullmatch(cleaned):
        raise ValueError(f"{label} must be a valid lowercase PostgreSQL identifier")
    return cleaned


def _role_exists(connection: psycopg.Connection, role: str) -> bool:
    row = connection.execute(
        "SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)
    ).fetchone()
    return row is not None


def _ensure_role(connection: psycopg.Connection, role: str, password: str) -> None:
    if not password or not password.strip():
        raise ValueError(f"Password for role {role!r} must not be empty")
    if _role_exists(connection, role):
        connection.execute(
            sql.SQL(
                "ALTER ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                "NOREPLICATION NOBYPASSRLS PASSWORD {}"
            ).format(sql.Identifier(role), sql.Literal(password))
        )
    else:
        connection.execute(
            sql.SQL(
                "CREATE ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                "NOREPLICATION NOBYPASSRLS PASSWORD {}"
            ).format(sql.Identifier(role), sql.Literal(password))
        )


def _revoke_all_role_memberships(connection: psycopg.Connection, member: str) -> None:
    """Revoke every direct role membership held by member."""
    parents = [
        row[0]
        for row in connection.execute(
            """
            SELECT r.rolname
            FROM pg_auth_members m
            JOIN pg_roles r ON r.oid = m.roleid
            JOIN pg_roles u ON u.oid = m.member
            WHERE u.rolname = %s
            ORDER BY r.rolname
            """,
            (member,),
        ).fetchall()
    ]
    for parent in parents:
        connection.execute(
            sql.SQL("REVOKE {} FROM {}").format(
                sql.Identifier(parent), sql.Identifier(member)
            )
        )


def _assert_no_inherited_memberships(
    connection: psycopg.Connection,
    *,
    runtime: str,
    migrator: str,
    reserved: Iterable[str],
) -> None:
    """Fail closed if any direct or indirect role inheritance path remains."""
    runtime_inherited = [
        row[0]
        for row in connection.execute(
            """
            SELECT r.rolname
            FROM pg_roles r
            WHERE r.rolname <> %s
              AND pg_has_role(%s, r.oid, 'MEMBER')
            ORDER BY r.rolname
            """,
            (runtime, runtime),
        ).fetchall()
    ]
    if runtime_inherited:
        raise ValueError(
            f"DB_RUNTIME_USER still inherits role memberships: {runtime_inherited}"
        )

    reserved_list = sorted(set(reserved))
    migrator_privileged = [
        row[0]
        for row in connection.execute(
            """
            SELECT r.rolname
            FROM pg_roles r
            WHERE r.rolname <> %s
              AND (
                  r.rolsuper
                  OR r.rolcreatedb
                  OR r.rolcreaterole
                  OR r.rolreplication
                  OR r.rolbypassrls
                  OR r.rolname = ANY(%s)
              )
              AND pg_has_role(%s, r.oid, 'MEMBER')
            ORDER BY r.rolname
            """,
            (migrator, reserved_list, migrator),
        ).fetchall()
    ]
    if migrator_privileged:
        raise ValueError(
            "DB_MIGRATOR_USER still inherits privileged role memberships: "
            f"{migrator_privileged}"
        )


def table_privileges_for_runtime(table_name: str) -> tuple[str, ...]:
    """Return the exact least-privilege DML grants for a synergia table."""
    if table_name in APPEND_ONLY_TABLES:
        return ("SELECT", "INSERT")
    if table_name in RUNTIME_DELETE_TABLES:
        return ("SELECT", "INSERT", "UPDATE", "DELETE")
    return ("SELECT", "INSERT", "UPDATE")


def column_update_privileges_for_runtime(table_name: str) -> tuple[str, ...]:
    """Return narrowly scoped column-level UPDATE grants for a synergia table."""
    return APPEND_ONLY_COLUMN_UPDATES.get(table_name, ())


def apply_runtime_grants(
    connection: psycopg.Connection,
    *,
    dbname: str,
    migrator_role: str,
    runtime_role: str,
) -> dict[str, int]:
    """Transfer synergia object ownership to migrator and grant runtime DML only."""
    migrator = _validate_role_name(migrator_role, "DB_MIGRATOR_USER")
    runtime = _validate_role_name(runtime_role, "DB_RUNTIME_USER")
    if migrator == runtime:
        raise ValueError("DB_MIGRATOR_USER and DB_RUNTIME_USER must be distinct")

    connection.execute(sql.SQL("REVOKE CREATE ON SCHEMA public FROM PUBLIC"))
    connection.execute(
        sql.SQL("GRANT CONNECT ON DATABASE {} TO {}, {}").format(
            sql.Identifier(dbname),
            sql.Identifier(migrator),
            sql.Identifier(runtime),
        )
    )
    connection.execute(
        sql.SQL("GRANT USAGE, CREATE ON SCHEMA public TO {}").format(
            sql.Identifier(migrator)
        )
    )
    connection.execute(
        sql.SQL("REVOKE CREATE ON SCHEMA public FROM {}").format(
            sql.Identifier(runtime)
        )
    )
    connection.execute(
        sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(runtime))
    )

    # Ensure migrator owns public.synergia_schema_migrations if already created.
    has_ledger = connection.execute(
        "SELECT 1 FROM pg_tables "
        "WHERE schemaname = 'public' AND tablename = 'synergia_schema_migrations'"
    ).fetchone()
    if has_ledger is not None:
        connection.execute(
            sql.SQL("ALTER TABLE public.synergia_schema_migrations OWNER TO {}").format(
                sql.Identifier(migrator)
            )
        )
        connection.execute(
            sql.SQL(
                "REVOKE ALL ON TABLE public.synergia_schema_migrations FROM PUBLIC, {}"
            ).format(sql.Identifier(runtime))
        )

    has_schema = connection.execute(
        "SELECT 1 FROM information_schema.schemata WHERE schema_name = 'synergia'"
    ).fetchone()
    if has_schema is None:
        # Allow migrator to create the synergia schema on an empty database.
        connection.execute(
            sql.SQL("GRANT CREATE ON DATABASE {} TO {}").format(
                sql.Identifier(dbname), sql.Identifier(migrator)
            )
        )
        return {
            "append_only_tables": 0,
            "mutable_tables": 0,
            "delete_allowed_tables": 0,
            "views": 0,
            "sequences": 0,
            "functions": 0,
        }

    connection.execute(
        sql.SQL("GRANT CREATE ON DATABASE {} TO {}").format(
            sql.Identifier(dbname), sql.Identifier(migrator)
        )
    )
    connection.execute(
        sql.SQL("ALTER SCHEMA synergia OWNER TO {}").format(sql.Identifier(migrator))
    )
    connection.execute(sql.SQL("REVOKE ALL ON SCHEMA synergia FROM PUBLIC"))
    connection.execute(
        sql.SQL("REVOKE ALL ON SCHEMA synergia FROM {}").format(sql.Identifier(runtime))
    )
    connection.execute(
        sql.SQL("GRANT USAGE, CREATE ON SCHEMA synergia TO {}").format(
            sql.Identifier(migrator)
        )
    )
    connection.execute(
        sql.SQL("GRANT USAGE ON SCHEMA synergia TO {}").format(sql.Identifier(runtime))
    )

    tables = [
        row[0]
        for row in connection.execute(
            """
            SELECT tablename
            FROM pg_tables
            WHERE schemaname = 'synergia'
            ORDER BY tablename
            """
        ).fetchall()
    ]
    counts = {
        "append_only_tables": 0,
        "mutable_tables": 0,
        "delete_allowed_tables": 0,
        "views": 0,
        "sequences": 0,
        "functions": 0,
    }
    for table_name in tables:
        ident = sql.Identifier("synergia", table_name)
        connection.execute(
            sql.SQL("ALTER TABLE {} OWNER TO {}").format(
                ident, sql.Identifier(migrator)
            )
        )
        connection.execute(
            sql.SQL("REVOKE ALL ON TABLE {} FROM PUBLIC, {}").format(
                ident, sql.Identifier(runtime)
            )
        )
        privs = table_privileges_for_runtime(table_name)
        connection.execute(
            sql.SQL("GRANT {} ON TABLE {} TO {}").format(
                sql.SQL(", ").join(sql.SQL(p) for p in privs),
                ident,
                sql.Identifier(runtime),
            )
        )
        update_columns = column_update_privileges_for_runtime(table_name)
        if update_columns:
            connection.execute(
                sql.SQL("GRANT UPDATE ({}) ON TABLE {} TO {}").format(
                    sql.SQL(", ").join(sql.Identifier(col) for col in update_columns),
                    ident,
                    sql.Identifier(runtime),
                )
            )
        if table_name in APPEND_ONLY_TABLES:
            counts["append_only_tables"] += 1
        elif table_name in RUNTIME_DELETE_TABLES:
            counts["delete_allowed_tables"] += 1
        else:
            counts["mutable_tables"] += 1

    views = [
        row[0]
        for row in connection.execute(
            """
            SELECT viewname
            FROM pg_views
            WHERE schemaname = 'synergia'
            ORDER BY viewname
            """
        ).fetchall()
    ]
    for view_name in views:
        ident = sql.Identifier("synergia", view_name)
        connection.execute(
            sql.SQL("ALTER VIEW {} OWNER TO {}").format(ident, sql.Identifier(migrator))
        )
        connection.execute(
            sql.SQL("REVOKE ALL ON TABLE {} FROM PUBLIC, {}").format(
                ident, sql.Identifier(runtime)
            )
        )
        connection.execute(
            sql.SQL("GRANT SELECT ON TABLE {} TO {}").format(
                ident, sql.Identifier(runtime)
            )
        )
        counts["views"] += 1

    matviews = [
        row[0]
        for row in connection.execute(
            """
            SELECT matviewname
            FROM pg_matviews
            WHERE schemaname = 'synergia'
            ORDER BY matviewname
            """
        ).fetchall()
    ]
    for matview_name in matviews:
        ident = sql.Identifier("synergia", matview_name)
        connection.execute(
            sql.SQL("ALTER MATERIALIZED VIEW {} OWNER TO {}").format(
                ident, sql.Identifier(migrator)
            )
        )
        connection.execute(
            sql.SQL("REVOKE ALL ON TABLE {} FROM PUBLIC, {}").format(
                ident, sql.Identifier(runtime)
            )
        )
        connection.execute(
            sql.SQL("GRANT SELECT ON TABLE {} TO {}").format(
                ident, sql.Identifier(runtime)
            )
        )
        counts["views"] += 1

    sequences = [
        row[0]
        for row in connection.execute(
            """
            SELECT sequencename
            FROM pg_sequences
            WHERE schemaname = 'synergia'
            ORDER BY sequencename
            """
        ).fetchall()
    ]
    for seq_name in sequences:
        ident = sql.Identifier("synergia", seq_name)
        connection.execute(
            sql.SQL("ALTER SEQUENCE {} OWNER TO {}").format(
                ident, sql.Identifier(migrator)
            )
        )
        connection.execute(
            sql.SQL("REVOKE ALL ON SEQUENCE {} FROM PUBLIC, {}").format(
                ident, sql.Identifier(runtime)
            )
        )
        connection.execute(
            sql.SQL("GRANT USAGE, SELECT ON SEQUENCE {} TO {}").format(
                ident, sql.Identifier(runtime)
            )
        )
        counts["sequences"] += 1

    functions = connection.execute(
        """
        SELECT p.proname, pg_get_function_identity_arguments(p.oid)
        FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname = 'synergia'
        ORDER BY p.proname
        """
    ).fetchall()
    for func_name, arg_sig in functions:
        sig = sql.SQL("{}.{}({})").format(
            sql.Identifier("synergia"),
            sql.Identifier(func_name),
            sql.SQL(arg_sig),
        )
        connection.execute(
            sql.SQL("ALTER FUNCTION {} OWNER TO {}").format(
                sig, sql.Identifier(migrator)
            )
        )
        connection.execute(
            sql.SQL("REVOKE ALL ON FUNCTION {} FROM PUBLIC, {}").format(
                sig, sql.Identifier(runtime)
            )
        )
        connection.execute(
            sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(
                sig, sql.Identifier(runtime)
            )
        )
        counts["functions"] += 1

    # Default privileges for future sequences and functions created by migrator.
    # Tables created by new migrations receive explicit per-table grants via this
    # procedure so new append-only tables never inherit UPDATE/DELETE implicitly.
    connection.execute(
        sql.SQL(
            "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA synergia "
            "GRANT USAGE, SELECT ON SEQUENCES TO {}"
        ).format(sql.Identifier(migrator), sql.Identifier(runtime))
    )
    connection.execute(
        sql.SQL(
            "ALTER DEFAULT PRIVILEGES FOR ROLE {} IN SCHEMA synergia "
            "GRANT EXECUTE ON FUNCTIONS TO {}"
        ).format(sql.Identifier(migrator), sql.Identifier(runtime))
    )
    return counts


def provision_database_roles(
    connection: psycopg.Connection,
    *,
    dbname: str,
    migrator_role: str,
    migrator_password: str | None,
    runtime_role: str,
    runtime_password: str | None,
    admin_role: str | None = None,
    grant_only: bool = False,
) -> dict[str, object]:
    """Idempotently provision migrator/runtime roles and least-privilege grants."""
    migrator = _validate_role_name(migrator_role, "DB_MIGRATOR_USER")
    runtime = _validate_role_name(runtime_role, "DB_RUNTIME_USER")
    reserved = {"postgres"}
    if admin_role:
        reserved.add(admin_role.strip())
    if migrator == runtime:
        raise ValueError("DB_MIGRATOR_USER and DB_RUNTIME_USER must be distinct")
    if migrator in reserved or runtime in reserved:
        raise ValueError(
            "DB_MIGRATOR_USER and DB_RUNTIME_USER must not reuse admin roles"
        )

    if not grant_only:
        if not migrator_password or not runtime_password:
            raise ValueError(
                "DB_MIGRATOR_PASSWORD and DB_RUNTIME_PASSWORD are required "
                "unless --grant-only is set"
            )
        if migrator_password == runtime_password:
            raise ValueError(
                "DB_MIGRATOR_PASSWORD and DB_RUNTIME_PASSWORD must be distinct"
            )
        _ensure_role(connection, migrator, migrator_password)
        _ensure_role(connection, runtime, runtime_password)

    # Ensure neither role inherits superuser/admin/migrator privileges directly
    # or indirectly through any intermediate group role.
    _revoke_all_role_memberships(connection, runtime)
    _revoke_all_role_memberships(connection, migrator)
    _assert_no_inherited_memberships(
        connection,
        runtime=runtime,
        migrator=migrator,
        reserved=reserved,
    )

    counts = apply_runtime_grants(
        connection,
        dbname=dbname,
        migrator_role=migrator,
        runtime_role=runtime,
    )
    return {
        "database": dbname,
        "migrator_role": migrator,
        "runtime_role": runtime,
        "grant_only": grant_only,
        "grants": counts,
    }
