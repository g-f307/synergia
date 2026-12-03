"""Integrated persistence & API E2E tests for scheduled report email routines."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from datetime import UTC, datetime
from uuid import UUID, uuid4

import psycopg
import pytest
import test_migration_runner
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row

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
from app.report_email_pipeline import ReportEmailPipeline, delegated_actor
from app.report_email_repository import ReportEmailRepository
from app.report_email_scheduler import ReportEmailScheduler

pytestmark = [pytest.mark.integration, pytest.mark.real_authorization]
migration_database = test_migration_runner.migration_database


@pytest.fixture
def report_email_env(migration_database, monkeypatch, tmp_path):
    test_migration_runner.apply_legacy_schema(
        migration_database, len(test_migration_runner.MIGRATIONS)
    )
    database_url = make_conninfo(os.environ["DATABASE_URL"], dbname=migration_database)
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("SYNERGIA_ENV", "test")
    monkeypatch.setenv(
        "AUTH_JWT_SIGNING_KEY", "report-email-e2e-signing-key-at-least-32-bytes"
    )
    monkeypatch.setenv("AUTH_JWT_ISSUER", "report-email-e2e")
    monkeypatch.setenv("AUTH_JWT_AUDIENCE", "report-email-api")
    monkeypatch.setenv("EMAIL_REPORT_PUBLIC_BASE_URL", "https://synergia.example.com")

    org_a, org_b = uuid4(), uuid4()
    admin_u, manager_a, manager_b, analyst_a = uuid4(), uuid4(), uuid4(), uuid4()
    sess_admin, sess_a, sess_b, sess_analyst = uuid4(), uuid4(), uuid4(), uuid4()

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
            (admin_u, sess_admin, None, "admin"),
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
        "admin": {
            "Authorization": f"Bearer {codec.issue_access(admin_u, sess_admin)[0]}"
        },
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


def test_full_api_rbac_preview_test_send_pause_after_revoke_and_history_read(
    report_email_env,
) -> None:
    db = report_email_env["database_url"]
    org_a = report_email_env["org_a"]
    headers = report_email_env["headers"]
    capture_dir = report_email_env["capture_dir"]

    with TestClient(app) as client:
        # #1: Manager cannot authorize arbitrary recipients -> 403; Admin can -> 201
        forbidden_rec = client.post(
            "/reports/schedules/recipients",
            json={"organization_id": str(org_a), "email": "external@evil.example"},
            headers=headers["manager_a"],
        )
        assert forbidden_rec.status_code == 403

        for email in ("gestor.a@example.com", "cc.a@example.com"):
            res = client.post(
                "/reports/schedules/recipients",
                json={"organization_id": str(org_a), "email": email},
                headers=headers["admin"],
            )
            assert res.status_code == 201, res.text

        # #6: Verify audit event uses opaque recipient_ref (no plaintext email)
        with psycopg.connect(db) as conn:
            audit_rows = conn.execute(
                "SELECT entity_id, payload::text FROM synergia.identity_access_events "
                "WHERE event_key = 'report_email.recipient_authorized' "
                "AND organization_id = %s",
                (org_a,),
            ).fetchall()
            assert len(audit_rows) == 2
            for entity_id, payload_text in audit_rows:
                assert "@" not in entity_id
                assert "@" not in payload_text

        # Analyst lacks report.schedule.manage for routine listing -> 403
        assert (
            client.get("/reports/schedules", headers=headers["analyst_a"]).status_code
            == 403
        )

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

        # #9: Preview HTML has no fictitious /reports/<uuid> link
        preview = client.post(
            f"/reports/schedules/{routine_id}/preview",
            json={},
            headers=headers["manager_a"],
        )
        assert preview.status_code == 200, preview.text
        assert preview.json()["template_version"] == "report-email-v16@1.0.0"
        assert "/reports/" not in preview.json()["html"]
        assert len(preview.json()["attachments"]) == 1
        preview_id = preview.json()["preview_id"]
        preview_ref = preview.json()["reference_at"]
        preview_sha = preview.json()["attachments"][0]["sha256"]
        preview_filename = preview.json()["attachments"][0]["filename"]

        # #7 & #10: Explicit test_send is persisted, rejects mode mismatch on retry
        req_id = str(uuid4())
        run1 = client.post(
            f"/reports/schedules/{routine_id}/run",
            json={
                "request_id": req_id,
                "test_send": True,
                "reference_at": preview_ref,
                "preview_id": preview_id,
            },
            headers=headers["manager_a"],
        )
        run2 = client.post(
            f"/reports/schedules/{routine_id}/run",
            json={
                "request_id": req_id,
                "test_send": True,
                "reference_at": preview_ref,
                "preview_id": preview_id,
            },
            headers=headers["manager_a"],
        )
        assert run1.status_code == 202 and run2.status_code == 202
        assert run1.json()["id"] == run2.json()["id"]
        assert run1.json()["is_test"] is True

        mismatch = client.post(
            f"/reports/schedules/{routine_id}/run",
            json={
                "request_id": req_id,
                "test_send": False,
                "reference_at": preview_ref,
                "preview_id": preview_id,
            },
            headers=headers["manager_a"],
        )
        assert mismatch.status_code == 409
        occ_id = run1.json()["id"]

        pipeline = ReportEmailPipeline(
            db, public_base_url="https://synergia.example.com"
        )
        prepared = pipeline.prepare_pending(provider="local_capture", limit=10)
        assert any(
            str(item["id"]) == occ_id and item["state"] == "enqueued"
            for item in prepared
        )
        with psycopg.connect(db) as conn:
            subj = conn.execute(
                "SELECT subject FROM synergia.report_email_packages "
                "WHERE occurrence_id = %s",
                (occ_id,),
            ).fetchone()[0]
            assert subj.startswith("[TESTE] ")

        config = EmailConfig(
            enabled=True,
            provider="local_capture",
            capture_path=capture_dir / "capture.jsonl",
        )
        delivery_result = EmailDeliveryService(
            config, EmailDeliveryRepository(db), build_provider(config)
        ).run_once()
        assert delivery_result["sent"] >= 1

        # #13: Analyst with report.read CAN inspect occurrence history (200)
        analyst_history = client.get(
            f"/reports/schedules/{routine_id}/occurrences",
            headers=headers["analyst_a"],
        )
        assert analyst_history.status_code == 200, analyst_history.text
        occ = next(
            item for item in analyst_history.json()["items"] if item["id"] == occ_id
        )
        assert occ["state"] == "accepted"
        assert occ["is_test"] is True
        expected_sha = occ["attachments"][0]["sha256"]
        # #4: Preview and sent attachment share exact filename and SHA-256
        assert occ["attachments"][0]["filename"] == preview_filename
        assert expected_sha == preview_sha

        # Download immutable attachment and verify SHA-256
        dl = client.get(
            f"/reports/schedules/{routine_id}/occurrences/{occ_id}/attachments/oqc_summary",
            headers=headers["manager_a"],
        )
        assert dl.status_code == 200
        assert hashlib.sha256(dl.content).hexdigest() == expected_sha

        # #8: Admin revokes a recipient -> Manager can STILL pause the routine (200)
        revoked = client.post(
            "/reports/schedules/recipients/revoke",
            json={"organization_id": str(org_a), "email": "cc.a@example.com"},
            headers=headers["admin"],
        )
        assert revoked.status_code == 200

        paused = client.post(
            f"/reports/schedules/{routine_id}/toggle",
            json={"enabled": False, "expected_revision": 1},
            headers=headers["manager_a"],
        )
        assert paused.status_code == 200, paused.text
        assert paused.json()["next_run_at"] is None

        # Re-enabling while recipient is revoked still fails with 422
        reenable = client.post(
            f"/reports/schedules/{routine_id}/toggle",
            json={"enabled": True, "expected_revision": 2},
            headers=headers["manager_a"],
        )
        assert reenable.status_code == 422


def test_scheduler_uncertain_does_not_starve_and_downtime_reserves_latest_slot(
    report_email_env,
) -> None:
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
                    headers=headers["admin"],
                ).status_code
                == 201
            )

    repo = ReportEmailRepository(db)
    with psycopg.connect(db, row_factory=dict_row) as conn:
        actor = delegated_actor(conn, manager_a, uuid4())

    routine_blocked = repo.save(
        actor,
        ReportEmailRoutine(
            name="Rotina Bloqueada",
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
    routine_healthy = repo.save(
        actor,
        ReportEmailRoutine(
            name="Rotina Saudável",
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
    blocked_id: UUID = routine_blocked["id"]
    healthy_id: UUID = routine_healthy["id"]

    # Put routine_blocked in uncertain state with an EARLIER next_run_at
    ref_now = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
    with psycopg.connect(db) as conn:
        conn.execute(
            """
            INSERT INTO synergia.report_email_occurrences (
                id, routine_id, organization_id, revision, requested_by,
                request_id, trigger_type, scheduled_at, period_start, period_end,
                state, failure_code
            ) VALUES (
                %s, %s, %s, 1, %s, %s, 'scheduled', %s, %s, %s,
                'uncertain', 'lg_email_confirmation_unknown'
            )
            """,
            (
                uuid4(),
                blocked_id,
                org_a,
                manager_a,
                uuid4(),
                datetime(2026, 11, 25, 8, 0, tzinfo=UTC),
                datetime(2026, 11, 18, 0, 0, tzinfo=UTC),
                datetime(2026, 11, 25, 0, 0, tzinfo=UTC),
            ),
        )
        conn.execute(
            "UPDATE synergia.report_email_routines SET next_run_at = %s WHERE id = %s",
            (datetime(2026, 11, 26, 8, 0, tzinfo=UTC), blocked_id),
        )
        # #5: Put routine_healthy overdue since 2026-11-30 08:00 UTC (4 slots overdue)
        conn.execute(
            "UPDATE synergia.report_email_routines SET next_run_at = %s WHERE id = %s",
            (datetime(2026, 11, 30, 8, 0, tzinfo=UTC), healthy_id),
        )

    # #3: Even with limit=1, blocked routine does NOT starve healthy routine!
    scheduler = ReportEmailScheduler(db)
    batch = scheduler.enqueue_due_routines(now=ref_now, limit=1)
    assert len(batch) == 1
    assert batch[0]["routine_id"] == healthy_id
    assert batch[0]["outcome"] == "reserved"
    # #5: Must reserve the MOST RECENT overdue slot (2026-12-03 08:00 UTC)
    assert batch[0]["scheduled_at"] == datetime(2026, 12, 3, 8, 0, tzinfo=UTC)
    assert batch[0]["skipped_overdue"] == 3

    with psycopg.connect(db) as conn:
        skipped_rows = conn.execute(
            "SELECT count(*) FROM synergia.report_email_occurrences "
            "WHERE routine_id = %s AND state = 'skipped' "
            "AND failure_code = 'missed_due_to_downtime'",
            (healthy_id,),
        ).fetchone()[0]
        assert skipped_rows == 3


@pytest.mark.parametrize("export_format", ["csv", "json"])
def test_preview_bound_send_preserves_bytes_and_hashes_under_concurrent_update(
    report_email_env, export_format: str
) -> None:
    db = report_email_env["database_url"]
    org_a = report_email_env["org_a"]
    headers = report_email_env["headers"]
    capture_dir = report_email_env["capture_dir"]

    # Seed a Workorder inside the lookback window
    ref_time = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
    exec_id = f"preview-immutable-{uuid4()}"
    with psycopg.connect(db) as conn:
        conn.execute(
            "INSERT INTO synergia.executions"
            "(id,status,organization_id,source,started_at,finished_at) "
            "VALUES(%s,'completed',%s,'N-FP',"
            "'2026-11-28T00:00:00Z','2026-12-02T12:00:00Z')",
            (exec_id, org_a),
        )
        source_id = conn.execute(
            "INSERT INTO synergia.source_files(execution_id,file_name,content_hash) "
            "VALUES(%s,'wo.json',%s) RETURNING id",
            (exec_id, "d" * 64),
        ).fetchone()[0]
        wo_id = conn.execute(
            "INSERT INTO synergia.workorders"
            "(workorder_number,execution_id,source_file_id,"
            "planned_quantity,produced_quantity,processing_status,updated_at) "
            "VALUES('WO-FROZEN-01',%s,%s,42,10,'consolidated',"
            "'2026-12-01T12:00:00Z') RETURNING id",
            (exec_id, source_id),
        ).fetchone()[0]

    with TestClient(app) as client:
        for email in ("immut.to@example.com", "immut.cc@example.com"):
            res = client.post(
                "/reports/schedules/recipients",
                json={"organization_id": str(org_a), "email": email},
                headers=headers["admin"],
            )
            assert res.status_code == 201, res.text

        payload = {
            "name": f"Rotina Imutável {export_format.upper()}",
            "organization_id": str(org_a),
            "enabled": True,
            "timezone": "UTC",
            "daily_time": "08:00",
            "frequency": "daily",
            "weekdays": [],
            "lookback_days": 7,
            "stale_after_hours": 168,
            "reports": [{"report_type": "workorder_consolidated", "filters": {}}],
            "export_format": export_format,
            "to": ["immut.to@example.com"],
            "cc": ["immut.cc@example.com"],
            "empty_policy": "send_empty",
            "incomplete_policy": "send_with_warning",
        }
        created = client.post(
            "/reports/schedules", json=payload, headers=headers["manager_a"]
        )
        assert created.status_code == 201, created.text
        routine_id = created.json()["id"]

        # 1. Materialize preview
        preview = client.post(
            f"/reports/schedules/{routine_id}/preview",
            json={"reference_at": ref_time.isoformat()},
            headers=headers["manager_a"],
        )
        assert preview.status_code == 200, preview.text
        preview_body = preview.json()
        preview_id = preview_body["preview_id"]
        preview_att = preview_body["attachments"][0]
        preview_bytes = base64.b64decode(preview_att["content_base64"])
        preview_sha = preview_att["sha256"]
        preview_filename = preview_att["filename"]
        assert b"WO-FROZEN-01" in preview_bytes
        assert hashlib.sha256(preview_bytes).hexdigest() == preview_sha

        # 2. Mutate Workorder after preview so live query would drop WO-FROZEN-01
        with psycopg.connect(db) as conn:
            conn.execute(
                "UPDATE synergia.workorders SET workorder_number = 'WO-MUTATED-99', "
                "updated_at = '2026-10-01T00:00:00Z' WHERE id = %s",
                (wo_id,),
            )

        # 3. Dispatch bound to preview_id -> must preserve exact preview bytes & hash
        run_res = client.post(
            f"/reports/schedules/{routine_id}/run",
            json={
                "request_id": str(uuid4()),
                "test_send": False,
                "reference_at": preview_body["reference_at"],
                "preview_id": preview_id,
            },
            headers=headers["manager_a"],
        )
        assert run_res.status_code == 202, run_res.text
        occ_id = run_res.json()["id"]
        assert occ_id == preview_id

        pipeline = ReportEmailPipeline(
            db, public_base_url="https://synergia.example.com"
        )
        prepared = pipeline.prepare_pending(provider="local_capture", limit=10)
        assert any(
            str(item["id"]) == occ_id and item["state"] == "enqueued"
            for item in prepared
        )

        config = EmailConfig(
            enabled=True,
            provider="local_capture",
            capture_path=capture_dir / f"capture-{export_format}.jsonl",
        )
        delivery_result = EmailDeliveryService(
            config, EmailDeliveryRepository(db), build_provider(config)
        ).run_once()
        assert delivery_result["sent"] >= 1

        dl = client.get(
            f"/reports/schedules/{routine_id}/occurrences/{occ_id}/attachments/workorder_consolidated",
            headers=headers["manager_a"],
        )
        assert dl.status_code == 200
        assert dl.content == preview_bytes
        assert hashlib.sha256(dl.content).hexdigest() == preview_sha
        assert f'filename="{preview_filename}"' in dl.headers["content-disposition"]
        assert b"WO-FROZEN-01" in dl.content
        assert b"WO-MUTATED-99" not in dl.content

        if export_format == "json":
            parsed_json = json.loads(dl.content)
            assert parsed_json["data"]["periodic"]["occurrence_id"] == occ_id

        # 3b. Official report version export matches preview & e-mail bytes 100%
        with psycopg.connect(db) as conn:
            report_id = conn.execute(
                "SELECT rv.report_id FROM synergia.report_email_attachments a "
                "JOIN synergia.report_versions rv ON rv.id = a.report_version_id "
                "WHERE a.occurrence_id = %s",
                (occ_id,),
            ).fetchone()[0]
        official_export = client.get(
            f"/reports/{report_id}/versions/1/export",
            params={"format": export_format},
            headers=headers["manager_a"],
        )
        assert official_export.status_code == 200, official_export.text
        assert official_export.content == preview_bytes
        assert hashlib.sha256(official_export.content).hexdigest() == preview_sha

        # 4. Consumed preview cannot be reused for a new dispatch
        reused = client.post(
            f"/reports/schedules/{routine_id}/run",
            json={
                "request_id": str(uuid4()),
                "test_send": False,
                "preview_id": preview_id,
            },
            headers=headers["manager_a"],
        )
        assert reused.status_code == 409
        assert reused.json()["error"]["code"] == "report_email_preview_already_used"

        # 5. Stale preview after revision change is rejected (no silent fallback)
        preview2 = client.post(
            f"/reports/schedules/{routine_id}/preview",
            json={"reference_at": ref_time.isoformat()},
            headers=headers["manager_a"],
        )
        assert preview2.status_code == 200
        preview2_id = preview2.json()["preview_id"]

        updated = client.put(
            f"/reports/schedules/{routine_id}",
            json={**payload, "name": "Rotina Alterada", "expected_revision": 1},
            headers=headers["manager_a"],
        )
        assert updated.status_code == 200

        stale_run = client.post(
            f"/reports/schedules/{routine_id}/run",
            json={
                "request_id": str(uuid4()),
                "test_send": False,
                "preview_id": preview2_id,
            },
            headers=headers["manager_a"],
        )
        assert stale_run.status_code == 409
        assert stale_run.json()["error"]["code"] == "report_email_preview_stale"

        # 6. Revoked recipient blocks preview-bound dispatch on revalidation
        preview3 = client.post(
            f"/reports/schedules/{routine_id}/preview",
            json={"reference_at": ref_time.isoformat()},
            headers=headers["manager_a"],
        )
        assert preview3.status_code == 200
        preview3_id = preview3.json()["preview_id"]

        revoke = client.post(
            "/reports/schedules/recipients/revoke",
            json={"organization_id": str(org_a), "email": "immut.cc@example.com"},
            headers=headers["admin"],
        )
        assert revoke.status_code == 200

        revoked_run = client.post(
            f"/reports/schedules/{routine_id}/run",
            json={
                "request_id": str(uuid4()),
                "test_send": False,
                "preview_id": preview3_id,
            },
            headers=headers["manager_a"],
        )
        assert revoked_run.status_code == 422
        assert (
            revoked_run.json()["error"]["code"]
            == "report_email_recipient_not_authorized"
        )

        # 7. Controlled retention: active & bound previews cannot be deleted;
        # expired unused previews are cleanly purged by purge_expired_previews().
        with psycopg.connect(db) as conn:
            # Active preview cannot be deleted
            with pytest.raises(psycopg.errors.CheckViolation):
                conn.execute(
                    "DELETE FROM synergia.report_email_previews WHERE id = %s",
                    (preview3_id,),
                )
            conn.rollback()

            # Insert an already-expired unused preview + attachment directly
            expired_unused_id = uuid4()
            conn.execute(
                """
                INSERT INTO synergia.report_email_previews
                (id, routine_id, organization_id, revision, requested_by, reference_at,
                 period_start, period_end, export_format, warnings, is_empty,
                 created_at, expires_at)
                SELECT %s, routine_id, organization_id, revision, requested_by,
                       reference_at, period_start, period_end, export_format,
                       warnings, is_empty,
                       now() - interval '48 hours', now() - interval '24 hours'
                FROM synergia.report_email_previews WHERE id = %s
                """,
                (expired_unused_id, preview3_id),
            )
            conn.execute(
                """
                INSERT INTO synergia.report_email_preview_attachments
                (preview_id, organization_id, report_type, report_id,
                 report_version_id, filters, completeness, report_data,
                 filename, media_type, content, content_hash)
                SELECT %s, organization_id, report_type, report_id,
                       report_version_id, filters, completeness, report_data,
                       filename, media_type, content, content_hash
                FROM synergia.report_email_preview_attachments
                WHERE preview_id = %s
                """,
                (expired_unused_id, preview3_id),
            )
            conn.commit()

            # UPDATE remains blocked even on expired unused preview
            with pytest.raises(psycopg.errors.CheckViolation):
                conn.execute(
                    "UPDATE synergia.report_email_previews "
                    "SET is_empty = true WHERE id = %s",
                    (expired_unused_id,),
                )
            conn.rollback()

        purged = pipeline.purge_expired_previews()
        assert purged >= 1

        with psycopg.connect(db) as conn:
            assert (
                conn.execute(
                    "SELECT 1 FROM synergia.report_email_previews WHERE id = %s",
                    (expired_unused_id,),
                ).fetchone()
                is None
            )
            assert (
                conn.execute(
                    "SELECT 1 FROM synergia.report_email_preview_attachments "
                    "WHERE preview_id = %s",
                    (expired_unused_id,),
                ).fetchone()
                is None
            )
            # Bound preview (preview_id) and active preview (preview3_id) are preserved
            assert (
                conn.execute(
                    "SELECT 1 FROM synergia.report_email_previews WHERE id = %s",
                    (preview_id,),
                ).fetchone()
                is not None
            )
            assert (
                conn.execute(
                    "SELECT 1 FROM synergia.report_email_previews WHERE id = %s",
                    (preview3_id,),
                ).fetchone()
                is not None
            )
