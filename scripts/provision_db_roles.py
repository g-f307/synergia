"""DBA-only idempotent provisioner for PostgreSQL migrator and runtime roles.

Reads credentials strictly from environment variables (never CLI arguments)
and prints only sanitized metadata without passwords.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import psycopg
from psycopg.conninfo import make_conninfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.db_roles import provision_database_roles  # noqa: E402


def _admin_conninfo(env: dict[str, str]) -> tuple[str, str, str]:
    dbname = env.get("PGDATABASE") or env.get("POSTGRES_DB") or "synergia"
    admin_user = (
        env.get("DB_ADMIN_USER")
        or env.get("PGUSER")
        or env.get("POSTGRES_USER")
        or "synergia"
    )
    admin_password = (
        env.get("DB_ADMIN_PASSWORD")
        or env.get("PGPASSWORD")
        or env.get("POSTGRES_PASSWORD")
        or ""
    )
    if not admin_password:
        raise ValueError(
            "Admin PostgreSQL password is required via "
            "DB_ADMIN_PASSWORD, PGPASSWORD, or POSTGRES_PASSWORD"
        )
    conninfo = make_conninfo(
        host=env.get("PGHOST", "127.0.0.1"),
        port=env.get("PGPORT", "5432"),
        dbname=dbname,
        user=admin_user,
        password=admin_password,
    )
    return conninfo, dbname, admin_user


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Provision distinct PostgreSQL migrator and runtime roles and apply "
            "least-privilege grants idempotently. Credentials are read only from "
            "environment variables."
        )
    )
    parser.add_argument(
        "--grant-only",
        action="store_true",
        help=(
            "Reapply ownership and least-privilege grants without altering "
            "role passwords."
        ),
    )
    parser.add_argument(
        "--stdin-json",
        action="store_true",
        help="Read credential environment map as private JSON from stdin.",
    )
    args = parser.parse_args()

    env = dict(os.environ)
    if args.stdin_json:
        raw_stdin = sys.stdin.read()
        if raw_stdin.strip():
            stdin_data = json.loads(raw_stdin)
            if not isinstance(stdin_data, dict):
                raise SystemExit(
                    "database role provisioning failed: invalid stdin JSON"
                )
            for key, value in stdin_data.items():
                if isinstance(key, str) and isinstance(value, str):
                    env[key] = value
    try:
        conninfo, dbname, admin_user = _admin_conninfo(env)
        migrator_role = env.get("DB_MIGRATOR_USER", "synergia_migrator").strip()
        runtime_role = env.get("DB_RUNTIME_USER", "synergia_runtime").strip()
        migrator_password = env.get("DB_MIGRATOR_PASSWORD", "").strip() or None
        runtime_password = env.get("DB_RUNTIME_PASSWORD", "").strip() or None
        with psycopg.connect(conninfo, autocommit=False) as connection:
            summary = provision_database_roles(
                connection,
                dbname=dbname,
                migrator_role=migrator_role,
                migrator_password=migrator_password,
                runtime_role=runtime_role,
                runtime_password=runtime_password,
                admin_role=admin_user,
                grant_only=args.grant_only,
            )
            connection.commit()
    except (ValueError, psycopg.Error) as exc:
        raise SystemExit(f"database role provisioning failed: {exc}") from exc

    print(json.dumps(summary, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
