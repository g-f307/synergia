"""PostgreSQL + real JWT + migration tests for issue #198 email verification origin."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.auth.config import AuthConfig
from app.auth.security import TokenCodec
from app.email_delivery import EmailDeliveryRepository
from app.main import create_app
from app.users import PostgresUserRepository

pytestmark = [
    pytest.mark.integration,
    pytest.mark.security,
    pytest.mark.real_authorization,
]

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "database" / "migrations"


def _base_database_url() -> str:
    return (
        os.environ.get("TEST_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or "postgresql://synergia:synergia@127.0.0.1:5432/synergia"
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


def _issue_headers(
    url: str,
    codec: TokenCodec,
    *,
    is_admin: bool,
) -> tuple[str, dict[str, str]]:
    user_id = uuid4()
    session_id = uuid4()
    with psycopg.connect(url) as conn:
        conn.execute(
            "INSERT INTO synergia.identity_users (id, status, display_name) "
            "VALUES (%s, 'active', %s)",
            (user_id, "Admin 198" if is_admin else "Operator 198"),
        )
        conn.execute(
            """INSERT INTO synergia.identity_sessions
            (id, user_id, status, idle_expires_at, absolute_expires_at,
             authentication_method)
            VALUES (%s, %s, 'active', now() + interval '1 hour',
                    now() + interval '2 hours', 'synthetic')""",
            (session_id, user_id),
        )
        if is_admin:
            conn.execute(
                """INSERT INTO synergia.user_permission_assignments
                (user_id, permission_id, organization_id)
                SELECT %s, id, NULL FROM synergia.permissions
                WHERE normalized_key = 'access.admin'""",
                (user_id,),
            )
    token, _ = codec.issue_access(user_id, session_id)
    return str(user_id), {"Authorization": f"Bearer {token}"}


def test_migration_0042_preserves_legacy_attestation_from_0041_and_empty_db() -> None:
    base_url = _base_database_url()
    db_upgrade = f"synergia_198_upg_{uuid4().hex[:10]}"
    db_empty = f"synergia_198_emp_{uuid4().hex[:10]}"
    try:
        # 1. Upgrade from 0041 with legacy is_verified=true/false rows
        upg_url = _create_temp_db(base_url, db_upgrade)
        _apply_migrations(
            upg_url, up_to="0041_expand_ai_assistance_triage_findings.sql"
        )

        user_legacy = uuid4()
        user_unverified = uuid4()
        created_at = datetime(2026, 10, 1, 10, 0, tzinfo=UTC)
        legacy_ts = datetime(2026, 10, 2, 14, 30, tzinfo=UTC)
        with psycopg.connect(upg_url) as conn:
            conn.execute(
                """INSERT INTO synergia.identity_users (id, status, display_name)
                VALUES (%s, 'active', 'Legacy User'),
                       (%s, 'active', 'Unverified User')""",
                (user_legacy, user_unverified),
            )
            conn.execute(
                """INSERT INTO synergia.user_emails
                (user_id, email, is_primary, is_verified, created_at, verified_at)
                VALUES (%s, 'legacy@example.invalid', true, true, %s, %s),
                       (%s, 'unverified@example.invalid', true, false, %s, NULL)""",
                (user_legacy, created_at, legacy_ts, user_unverified, created_at),
            )

        _apply_single_migration(upg_url, "0042_email_verification_origin.sql")

        with psycopg.connect(upg_url, row_factory=dict_row) as conn:
            rows = {
                row["normalized_email"]: row
                for row in conn.execute(
                    """SELECT normalized_email, is_verified, verified_at,
                              verification_status, legacy_attested_at,
                              verification_provider
                    FROM synergia.user_emails"""
                ).fetchall()
            }
        assert rows["legacy@example.invalid"]["verification_status"] == (
            "legacy_admin_attested"
        )
        assert rows["legacy@example.invalid"]["is_verified"] is False
        assert rows["legacy@example.invalid"]["verified_at"] is None
        assert rows["legacy@example.invalid"]["legacy_attested_at"] == legacy_ts
        assert rows["legacy@example.invalid"]["verification_provider"] is None

        assert rows["unverified@example.invalid"]["verification_status"] == "unverified"
        assert rows["unverified@example.invalid"]["is_verified"] is False
        assert rows["unverified@example.invalid"]["verified_at"] is None
        assert rows["unverified@example.invalid"]["legacy_attested_at"] is None

        # Constraints reject forged states
        with psycopg.connect(upg_url) as conn:
            with pytest.raises(psycopg.errors.CheckViolation):
                conn.execute(
                    """UPDATE synergia.user_emails
                    SET is_verified = true, verified_at = now()
                    WHERE normalized_email = 'legacy@example.invalid'"""
                )
            conn.rollback()
            with pytest.raises(psycopg.errors.CheckViolation):
                conn.execute(
                    """UPDATE synergia.user_emails
                    SET verification_status = 'verified_by_provider',
                        is_verified = true, verified_at = now(),
                        verification_provider = NULL
                    WHERE normalized_email = 'unverified@example.invalid'"""
                )
            conn.rollback()

        # 2. Clean migration from empty database
        empty_url = _create_temp_db(base_url, db_empty)
        _apply_migrations(empty_url)
    finally:
        _drop_temp_db(base_url, db_upgrade)
        _drop_temp_db(base_url, db_empty)


def test_email_verification_api_security_lifecycle_and_delivery(monkeypatch) -> None:
    base_url = _base_database_url()
    db_name = f"synergia_198_api_{uuid4().hex[:10]}"
    try:
        url = _create_temp_db(base_url, db_name)
        _apply_migrations(url)

        monkeypatch.setenv("DATABASE_URL", url)
        monkeypatch.setenv("SYNERGIA_ENV", "test")
        monkeypatch.setenv(
            "AUTH_JWT_SIGNING_KEY", "synthetic-198-signing-key-at-least-32-bytes"
        )
        monkeypatch.setenv("AUTH_JWT_ISSUER", "synergia-198-test")
        monkeypatch.setenv("AUTH_JWT_AUDIENCE", "synergia-198-api")
        codec = TokenCodec(AuthConfig.from_env())
        _, admin_headers = _issue_headers(url, codec, is_admin=True)
        _, non_admin_headers = _issue_headers(url, codec, is_admin=False)

        with TestClient(create_app()) as client:
            # 1. 401 and 403 preserved
            unauth = client.post(
                "/admin/users",
                json={
                    "display_name": "No Auth",
                    "emails": [{"email": "noauth@example.invalid", "is_primary": True}],
                    "reason": "unauthorized attempt",
                },
            )
            assert unauth.status_code == 401

            forbidden = client.post(
                "/admin/users",
                headers=non_admin_headers,
                json={
                    "display_name": "No Admin",
                    "emails": [
                        {"email": "noadmin@example.invalid", "is_primary": True}
                    ],
                    "reason": "forbidden attempt",
                },
            )
            assert forbidden.status_code == 403

            # 2. POST with is_verified=true -> 422 read-only, no DB write
            rejected_create = client.post(
                "/admin/users",
                headers=admin_headers,
                json={
                    "display_name": "Forged Verified",
                    "emails": [
                        {
                            "email": "forged@example.invalid",
                            "is_primary": True,
                            "is_verified": True,
                        }
                    ],
                    "reason": "attempt manual verify",
                },
            )
            assert rejected_create.status_code == 422
            assert (
                rejected_create.json()["error"]["code"]
                == "email_verification_read_only"
            )
            with psycopg.connect(url) as conn:
                count = conn.execute(
                    "SELECT count(*) FROM synergia.user_emails "
                    "WHERE normalized_email = 'forged@example.invalid'"
                ).fetchone()[0]
                assert count == 0

            # Mass assignment with verification_status also rejected (422)
            mass_assign = client.post(
                "/admin/users",
                headers=admin_headers,
                json={
                    "display_name": "Mass Assign",
                    "emails": [
                        {
                            "email": "mass@example.invalid",
                            "is_primary": True,
                            "verification_status": "verified_by_provider",
                        }
                    ],
                    "reason": "mass assignment attempt",
                },
            )
            assert mass_assign.status_code == 422

            # 3. Valid POST with is_verified=false (legacy compat) -> unverified
            created = client.post(
                "/admin/users",
                headers=admin_headers,
                json={
                    "display_name": "Subject 198",
                    "status": "active",
                    "emails": [
                        {
                            "email": "subject198@example.invalid",
                            "is_primary": True,
                            "is_verified": False,
                        }
                    ],
                    "reason": "initial onboarding",
                },
            )
            assert created.status_code == 201, created.text
            subject = created.json()
            subject_id = subject["id"]
            assert subject["emails"] == [
                {
                    "email": "subject198@example.invalid",
                    "is_primary": True,
                    "is_verified": False,
                    "verification_status": "unverified",
                    "verified_at": None,
                    "legacy_attested_at": None,
                }
            ]

            # 4. PATCH with is_verified=true -> 422 before mutating DB or version
            rejected_patch = client.patch(
                f"/admin/users/{subject_id}",
                headers=admin_headers,
                json={
                    "version": subject["version"],
                    "display_name": "Should Not Change",
                    "emails": [
                        {
                            "email": "subject198@example.invalid",
                            "is_primary": True,
                            "is_verified": True,
                        }
                    ],
                    "reason": "attempt manual verify patch",
                },
            )
            assert rejected_patch.status_code == 422
            assert (
                rejected_patch.json()["error"]["code"] == "email_verification_read_only"
            )
            reloaded = client.get(
                f"/admin/users/{subject_id}", headers=admin_headers
            ).json()
            assert reloaded["version"] == subject["version"]
            assert reloaded["display_name"] == "Subject 198"

            # 5. Simulate legacy_admin_attested; editing name preserves it
            legacy_ts = datetime.now(UTC) + timedelta(seconds=1)
            with psycopg.connect(url) as conn:
                conn.execute(
                    """UPDATE synergia.user_emails
                    SET verification_status = 'legacy_admin_attested',
                        legacy_attested_at = %s
                    WHERE user_id = %s
                      AND normalized_email = 'subject198@example.invalid'""",
                    (legacy_ts, subject_id),
                )
            edited_name = client.patch(
                f"/admin/users/{subject_id}",
                headers=admin_headers,
                json={
                    "version": reloaded["version"],
                    "display_name": "Subject 198 Renamed",
                    "emails": [
                        {"email": "subject198@example.invalid", "is_primary": True}
                    ],
                    "reason": "display name correction",
                },
            )
            assert edited_name.status_code == 200, edited_name.text
            renamed = edited_name.json()
            assert renamed["version"] == reloaded["version"] + 1
            assert renamed["emails"][0]["verification_status"] == (
                "legacy_admin_attested"
            )
            assert renamed["emails"][0]["is_verified"] is False
            assert renamed["emails"][0]["legacy_attested_at"] is not None

            # Concurrent update with stale version still returns 409
            stale = client.patch(
                f"/admin/users/{subject_id}",
                headers=admin_headers,
                json={
                    "version": reloaded["version"],
                    "display_name": "Stale",
                    "reason": "concurrent edit",
                },
            )
            assert stale.status_code == 409
            assert stale.json()["error"]["code"] == "user_version_conflict"

            # 6. Email delivery refuses legacy_admin_attested with controlled code
            org_id = uuid4()
            with psycopg.connect(url) as conn:
                conn.execute(
                    """INSERT INTO synergia.iam_organizations
                    (id, organization_code, display_name)
                    VALUES (%s, 'org198', 'Org 198')""",
                    (org_id,),
                )
                notif_legacy = conn.execute(
                    """SELECT synergia.enqueue_internal_notification(
                        %s, %s, 'pending.summary', 'exec-198-legacy',
                        %s, 'email.198.legacy', 'audit_event', 19801, now(), %s)""",
                    (
                        subject_id,
                        org_id,
                        Jsonb({"execution_id": "exec-198-legacy", "count": 1}),
                        uuid4(),
                    ),
                ).fetchone()[0]
            delivery_repo = EmailDeliveryRepository(url)
            claimed_legacy = delivery_repo.claim(
                consolidation_seconds=0,
                provider="local_capture",
                max_attempts=3,
                limit=10,
                notification_id=notif_legacy,
            )
            assert claimed_legacy == []
            with psycopg.connect(url, row_factory=dict_row) as conn:
                deliv = conn.execute(
                    "SELECT state, failure_code FROM synergia.email_deliveries "
                    "WHERE notification_id = %s",
                    (notif_legacy,),
                ).fetchone()
            assert deliv["state"] == "skipped"
            assert deliv["failure_code"] == "legacy_attestation_not_verified"

            # 7. Internal trusted provider verification -> verified_by_provider
            repo = PostgresUserRepository(url)
            verified_user = repo.record_provider_verification(
                user_id=subject["id"],
                email="subject198@example.invalid",
                provider="corporate_idp",
            )
            assert verified_user["emails"][0]["verification_status"] == (
                "verified_by_provider"
            )
            assert verified_user["emails"][0]["is_verified"] is True
            assert verified_user["emails"][0]["verified_at"] is not None
            assert verified_user["emails"][0]["legacy_attested_at"] is None
            with psycopg.connect(url, row_factory=dict_row) as conn:
                archived_upgrade = conn.execute(
                    """SELECT payload FROM synergia.identity_access_events
                    WHERE subject_user_id = %s
                      AND event_key = 'user.email_verification_archived'
                    ORDER BY id DESC LIMIT 1""",
                    (subject_id,),
                ).fetchone()
            assert archived_upgrade is not None
            assert archived_upgrade["payload"]["transition"] == "provider_verification"
            assert (
                archived_upgrade["payload"]["previous_verification_status"]
                == "legacy_admin_attested"
            )
            assert (
                datetime.fromisoformat(
                    archived_upgrade["payload"]["previous_legacy_attested_at"]
                )
                == legacy_ts
            )
            assert (
                archived_upgrade["payload"]["new_verification_status"]
                == "verified_by_provider"
            )
            assert "subject198@example.invalid" not in str(archived_upgrade["payload"])

            # Delivery now accepts verified_by_provider
            with psycopg.connect(url) as conn:
                notif_verified = conn.execute(
                    """SELECT synergia.enqueue_internal_notification(
                        %s, %s, 'pending.summary', 'exec-198-verified',
                        %s, 'email.198.verified', 'audit_event', 19802, now(), %s)""",
                    (
                        subject_id,
                        org_id,
                        Jsonb({"execution_id": "exec-198-verified", "count": 1}),
                        uuid4(),
                    ),
                ).fetchone()[0]
            claimed_ok = delivery_repo.claim(
                consolidation_seconds=0,
                provider="local_capture",
                max_attempts=3,
                limit=10,
                notification_id=notif_verified,
            )
            assert len(claimed_ok) == 1
            assert claimed_ok[0]["recipient"] == "subject198@example.invalid"
            with psycopg.connect(url, row_factory=dict_row) as conn:
                deliv_ok = conn.execute(
                    "SELECT state, failure_code FROM synergia.email_deliveries "
                    "WHERE notification_id = %s",
                    (notif_verified,),
                ).fetchone()
            assert deliv_ok["state"] == "processing"
            assert deliv_ok["failure_code"] is None

            # 8. Changing email removes proof; new address is unverified
            changed_email = client.patch(
                f"/admin/users/{subject_id}",
                headers=admin_headers,
                json={
                    "version": renamed["version"],
                    "emails": [
                        {"email": "new-address198@example.invalid", "is_primary": True}
                    ],
                    "reason": "mailbox migration",
                },
            )
            assert changed_email.status_code == 200, changed_email.text
            after_change = changed_email.json()
            assert after_change["emails"] == [
                {
                    "email": "new-address198@example.invalid",
                    "is_primary": True,
                    "is_verified": False,
                    "verification_status": "unverified",
                    "verified_at": None,
                    "legacy_attested_at": None,
                }
            ]

            # 9. Admin cycle: remove legacy email -> save -> re-add same email
            # Current state becomes unverified, while prior attestation is archived
            react_created = client.post(
                "/admin/users",
                headers=admin_headers,
                json={
                    "display_name": "Legacy Reactivate 198",
                    "status": "active",
                    "emails": [
                        {
                            "email": "reactivate198@example.invalid",
                            "is_primary": True,
                        }
                    ],
                    "reason": "setup reactivation test",
                },
            )
            assert react_created.status_code == 201, react_created.text
            react_user = react_created.json()
            react_id = react_user["id"]
            react_legacy_ts = datetime.now(UTC) + timedelta(seconds=2)
            with psycopg.connect(url) as conn:
                conn.execute(
                    """UPDATE synergia.user_emails
                    SET verification_status = 'legacy_admin_attested',
                        legacy_attested_at = %s
                    WHERE user_id = %s
                      AND normalized_email = 'reactivate198@example.invalid'""",
                    (react_legacy_ts, react_id),
                )

            removed_resp = client.patch(
                f"/admin/users/{react_id}",
                headers=admin_headers,
                json={
                    "version": react_user["version"],
                    "emails": [
                        {"email": "temp198@example.invalid", "is_primary": True}
                    ],
                    "reason": "temporarily remove legacy address",
                },
            )
            assert removed_resp.status_code == 200, removed_resp.text
            removed_user = removed_resp.json()

            readded_resp = client.patch(
                f"/admin/users/{react_id}",
                headers=admin_headers,
                json={
                    "version": removed_user["version"],
                    "emails": [
                        {
                            "email": "reactivate198@example.invalid",
                            "is_primary": True,
                        }
                    ],
                    "reason": "re-add previous address",
                },
            )
            assert readded_resp.status_code == 200, readded_resp.text
            readded_user = readded_resp.json()
            assert readded_user["emails"] == [
                {
                    "email": "reactivate198@example.invalid",
                    "is_primary": True,
                    "is_verified": False,
                    "verification_status": "unverified",
                    "verified_at": None,
                    "legacy_attested_at": None,
                }
            ]
            with psycopg.connect(url, row_factory=dict_row) as conn:
                archived_react = conn.execute(
                    """SELECT payload FROM synergia.identity_access_events
                    WHERE subject_user_id = %s
                      AND event_key = 'user.email_verification_archived'
                    ORDER BY id DESC LIMIT 1""",
                    (react_id,),
                ).fetchone()
            assert archived_react is not None
            assert archived_react["payload"]["transition"] == "admin_reactivation"
            assert (
                archived_react["payload"]["previous_verification_status"]
                == "legacy_admin_attested"
            )
            assert (
                datetime.fromisoformat(
                    archived_react["payload"]["previous_legacy_attested_at"]
                )
                == react_legacy_ts
            )
            assert archived_react["payload"]["new_verification_status"] == "unverified"
            assert "reactivate198@example.invalid" not in str(archived_react["payload"])
    finally:
        _drop_temp_db(base_url, db_name)
