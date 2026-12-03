"""Integrated persistence & API E2E tests for scheduled report email routines."""

from __future__ import annotations

import hashlib
import os
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.auth.config import AuthConfig
from app.auth.security import TokenCodec
from app.email_delivery import (
    EmailConfig,
    EmailDeliveryRepository,
    EmailDeliveryService,
    build_provider,
)
from app.main import app
from app.report_email_contracts import (
    ReportEmailRoutine,
    ReportEmailSelection,
)
from app.report_email_pipeline import ReportEmailPipeline
from app.report_email_repository import ReportEmailRepository
from app.report_email_scheduler import ReportEmailScheduler

pytestmark = [pytest.mark.integration, pytest.mark.real_authorization]


@pytest.fixture
def report_email_env(monkeypatch, tmp_path):
    database_url = os.environ["DATABASE_URL"]
    monkeypatch.setenv("SYNERGIA_ENV", "test")
    monkeypatch.setenv(
        "AUTH_JWT_SIGNING_KEY", "report-email-e2e-signing-key-at-least-32-bytes"
    )
    monkeypatch.setenv("AUTH_JWT_ISSUER", "report-email-e2e")
    monkeypatch.setenv("AUTH_JWT_AUDIENCE", "report-email-api")
    monkeypatch.setenv("EMAIL_REPORT_PUBLIC_BASE_URL", "https://synergia.example.com")

    org_a, org_b = uuid4(), uuid4()
    manager_a, manager_b, analyst_a = uuid4(), uuid4(), uuid4()
    sess_a, sess_b, sess_analyst = uuid4(), uuid4(), uuid4()

    with psycopg.connect(database_url) as conn:
        for org, code in (
            (org_a, f"re-{org_a.hex[:6]}"),
            (org_b, f"re-{org_b.hex[:6]}"),
        ):
            conn.execute(
                "INSERT INTO synergia.iam_organizations "
                "(id, organization_code, display_name) VALUES (%s, %s, %s)",
                (org, code, f"Org {code}"),
            )
        for uid, sid, org, role in (
            (manager_a, sess_a, org_a, "gestor"),
            (manager_b, sess_b, org_b, "gestor"),
            (analyst_a, sess_analyst, org_a, "analista"),
        ):
            conn.execute(
                "INSERT INTO synergia.identity_users (id, status, display_name) "
                "VALUES (%s, 'active', %s)",
                (uid, f"Actor {role}"),
            )
            conn.execute(
                """
                INSERT INTO synergia.identity_sessions
                    (id, user_id, status, authenticated_at, last_seen_at,
                     idle_expires_at, absolute_expires_at, authentication_method)
                VALUES (
                    %s, %s, 'active', now(), now(),
                    now() + interval '8 hours', now() + interval '24 hours', 'synthetic'
                )
                """,
                (sid, uid),
            )
            conn.execute(
                """
                INSERT INTO synergia.user_role_assignments
                    (user_id, role_id, organization_id)
                SELECT %s, id, %s FROM synergia.roles WHERE normalized_key = %s
                """,
                (uid, org, role),
            )

    codec = TokenCodec(AuthConfig.from_env())
    headers = {
        "manager_a": {
            "Authorization": f"Bearer {codec.issue_access(manager_a, sess_a)[0]}"
        },
        "manager_b": {
            "Authorization": f"Bearer {codec.issue_access(manager_b, sess_b)[0]}"
        },
        "analyst_a": {
            "Authorization": f"Bearer {codec.issue_access(analyst_a, sess_analyst)[0]}"
        },
    }
    return {
        "database_url": database_url,
        "org_a": org_a,
        "org_b": org_b,
        "manager_a": manager_a,
        "headers": headers,
        "capture_dir": tmp_path / "capture",
    }


def test_full_api_preview_run_prepare_deliver_download_and_isolation(
    report_email_env,
) -> None:
    db = report_email_env["database_url"]
    org_a = report_email_env["org_a"]
    headers = report_email_env["headers"]
    capture_dir = report_email_env["capture_dir"]

    with TestClient(app) as client:
        # Analyst lacks report.schedule.manage -> 403
        assert (
            client.get("/reports/schedules", headers=headers["analyst_a"]).status_code
            == 403
        )

        # Authorize recipients for org_a
        for email in ("gestor.a@example.com", "cc.a@example.com"):
            res = client.post(
                "/reports/schedules/recipients",
                json={"organization_id": str(org_a), "email": email},
                headers=headers["manager_a"],
            )
            assert res.status_code == 201, res.text

        # Create routine
        payload = {
            "name": "Rotina Integrada OQC",
            "organization_id": str(org_a),
            "enabled": True,
            "timezone": "America/Manaus",
            "daily_time": "08:00",
            "frequency": "daily",
            "weekdays": [],
            "lookback_days": 7,
            "stale_after_hours": 48,
            "reports": [{"report_type": "oqc_summary", "filters": {}}],
            "export_format": "csv",
            "to": ["gestor.a@example.com"],
            "cc": ["cc.a@example.com"],
            "empty_policy": "send_empty",
            "incomplete_policy": "send_with_warning",
        }
        created = client.post(
            "/reports/schedules", json=payload, headers=headers["manager_a"]
        )
        assert created.status_code == 201, created.text
        routine_id = created.json()["id"]
        assert created.json()["next_run_at"] is not None

        # Cross-org isolation: manager_b gets 404
        assert (
            client.get(
                f"/reports/schedules/{routine_id}", headers=headers["manager_b"]
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/reports/schedules/{routine_id}/preview",
                json={},
                headers=headers["manager_b"],
            ).status_code
            == 404
        )

        # Preview (no delivery created)
        preview = client.post(
            f"/reports/schedules/{routine_id}/preview",
            json={},
            headers=headers["manager_a"],
        )
        assert preview.status_code == 200, preview.text
        assert preview.json()["template_version"] == "report-email-v16@1.0.0"
        assert len(preview.json()["attachments"]) == 1

        # Idempotent manual run
        req_id = str(uuid4())
        run1 = client.post(
            f"/reports/schedules/{routine_id}/run",
            json={"request_id": req_id, "test_send": True},
            headers=headers["manager_a"],
        )
        run2 = client.post(
            f"/reports/schedules/{routine_id}/run",
            json={"request_id": req_id, "test_send": True},
            headers=headers["manager_a"],
        )
        assert run1.status_code == 202 and run2.status_code == 202
        assert run1.json()["id"] == run2.json()["id"]
        occ_id = run1.json()["id"]

        # Pipeline prepares package & enqueues delivery
        pipeline = ReportEmailPipeline(
            db, public_base_url="https://synergia.example.com"
        )
        prepared = pipeline.prepare_pending(provider="local_capture", limit=10)
        assert any(
            str(item["id"]) == occ_id and item["state"] == "enqueued"
            for item in prepared
        )

        # Delivery worker transmits via local_capture
        config = EmailConfig(
            enabled=True,
            provider="local_capture",
            capture_path=capture_dir / "capture.jsonl",
        )
        delivery_result = EmailDeliveryService(
            config, EmailDeliveryRepository(db), build_provider(config)
        ).run_once()
        assert delivery_result["sent"] >= 1

        # History reflects accepted state and immutable attachment
        history = client.get(
            f"/reports/schedules/{routine_id}/occurrences",
            headers=headers["manager_a"],
        )
        assert history.status_code == 200
        occ = next(item for item in history.json()["items"] if item["id"] == occ_id)
        assert occ["state"] == "accepted"
        assert len(occ["attachments"]) == 1
        expected_sha = occ["attachments"][0]["sha256"]

        # Download immutable attachment and verify SHA-256
        dl = client.get(
            f"/reports/schedules/{routine_id}/occurrences/{occ_id}/attachments/oqc_summary",
            headers=headers["manager_a"],
        )
        assert dl.status_code == 200
        assert hashlib.sha256(dl.content).hexdigest() == expected_sha


def test_scheduler_idempotency_and_uncertain_blocking(report_email_env) -> None:
    db = report_email_env["database_url"]
    org_a = report_email_env["org_a"]
    manager_a = report_email_env["manager_a"]
    headers = report_email_env["headers"]

    with TestClient(app) as client:
        for email in ("sched.to@example.com", "sched.cc@example.com"):
            assert (
                client.post(
                    "/reports/schedules/recipients",
                    json={"organization_id": str(org_a), "email": email},
                    headers=headers["manager_a"],
                ).status_code
                == 201
            )

    repo = ReportEmailRepository(db)
    from psycopg.rows import dict_row

    from app.report_email_pipeline import delegated_actor

    with psycopg.connect(db, row_factory=dict_row) as conn:
        actor = delegated_actor(conn, manager_a, uuid4())

    saved = repo.save(
        actor,
        ReportEmailRoutine(
            name="Agendamento Durável",
            organization_id=org_a,
            enabled=True,
            timezone="UTC",
            daily_time="08:00",
            frequency="daily",
            reports=(ReportEmailSelection(report_type="oqc_summary"),),
            to=("sched.to@example.com",),
            cc=("sched.cc@example.com",),
            empty_policy="send_empty",
            incomplete_policy="send_with_warning",
        ),
    )
    routine_id: UUID = saved["id"]
    due_time = datetime.now(UTC) - timedelta(minutes=5)
    with psycopg.connect(db) as conn:
        conn.execute(
            "UPDATE synergia.report_email_routines SET next_run_at = %s WHERE id = %s",
            (due_time, routine_id),
        )

    scheduler = ReportEmailScheduler(db)
    first = scheduler.enqueue_due_routines(now=datetime.now(UTC))
    assert any(
        item["routine_id"] == routine_id and item["outcome"] == "reserved"
        for item in first
    )

    # Second tick does not duplicate
    second = scheduler.enqueue_due_routines(now=datetime.now(UTC))
    assert not any(
        item["routine_id"] == routine_id and item["outcome"] == "reserved"
        for item in second
    )

    # Mark occurrence uncertain and force next_run_at due again -> must block!
    with psycopg.connect(db) as conn:
        conn.execute(
            "UPDATE synergia.report_email_occurrences SET state = 'uncertain', "
            "failure_code = 'lg_email_confirmation_unknown' WHERE routine_id = %s",
            (routine_id,),
        )
        conn.execute(
            "UPDATE synergia.report_email_routines SET next_run_at = %s WHERE id = %s",
            (due_time, routine_id),
        )

    blocked = scheduler.enqueue_due_routines(now=datetime.now(UTC))
    assert any(
        item["routine_id"] == routine_id and item["outcome"] == "blocked_uncertain"
        for item in blocked
    )
