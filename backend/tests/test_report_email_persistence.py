import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest

from app.authorization import ActorContext
from app.errors import ApiError

DB = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DB, reason="requires disposable PostgreSQL"),
]


def setup_routine():
    from app.report_email_contracts import REQUIRED_PERMISSIONS, ReportEmailRoutine

    org, user = uuid4(), uuid4()
    with psycopg.connect(DB) as conn:
        conn.execute(
            "INSERT INTO synergia.iam_organizations "
            "(id,organization_code,display_name) VALUES(%s,%s,'Synthetic')",
            (org, org.hex),
        )
        conn.execute(
            "INSERT INTO synergia.identity_users(id,status,display_name) "
            "VALUES(%s,'active','Synthetic')",
            (user,),
        )
        conn.execute(
            "INSERT INTO synergia.user_role_assignments "
            "(user_id,role_id,organization_id) SELECT %s,id,%s "
            "FROM synergia.roles WHERE normalized_key='gestor'",
            (user, org),
        )
        for email in ("team@example.invalid", "manager@example.invalid"):
            conn.execute(
                "INSERT INTO synergia.report_email_recipients "
                "(organization_id,normalized_email,authorized_by) VALUES(%s,%s,%s)",
                (org, email, user),
            )
    actor = ActorContext(
        user,
        uuid4(),
        uuid4(),
        {key: frozenset({org}) for key in REQUIRED_PERMISSIONS},
        uuid4(),
    )
    config = ReportEmailRoutine(
        name="Synthetic",
        organization_id=org,
        to=["team@example.invalid"],
        cc=["manager@example.invalid"],
        reports=[{"report_type": "oqc_summary"}],
    )
    return actor, config


def test_revisions_are_immutable_and_optimistic_updates_do_not_overwrite():
    from app.report_email_repository import ReportEmailRepository

    actor, config = setup_routine()
    repo = ReportEmailRepository(DB)
    first = repo.save(actor, config)
    updated = repo.save(
        actor,
        config.model_copy(update={"name": "Changed"}),
        routine_id=first["id"],
        expected_revision=1,
    )
    assert updated["revision"] == 2
    with pytest.raises(ApiError):
        repo.save(actor, config, routine_id=first["id"], expected_revision=1)
    with psycopg.connect(DB) as conn:
        row = conn.execute(
            "SELECT definition->>'name' FROM synergia.report_email_revisions "
            "WHERE routine_id=%s AND revision=1",
            (first["id"],),
        ).fetchone()
        assert row[0] == "Synthetic"
        with pytest.raises(psycopg.errors.CheckViolation), conn.transaction():
            conn.execute(
                "UPDATE synergia.report_email_revisions SET definition='{}' "
                "WHERE routine_id=%s",
                (first["id"],),
            )


def test_cross_scope_and_revoked_recipient_cannot_be_saved():
    from app.report_email_repository import ReportEmailRepository

    actor, config = setup_routine()
    repo = ReportEmailRepository(DB)
    first = repo.save(actor, config)
    with pytest.raises(ApiError):
        repo.save(
            actor,
            config.model_copy(update={"organization_id": uuid4()}),
            routine_id=first["id"],
            expected_revision=1,
        )
    with psycopg.connect(DB) as conn:
        conn.execute(
            "UPDATE synergia.report_email_recipients SET disabled_at=now() "
            "WHERE organization_id=%s",
            (config.organization_id,),
        )
    with pytest.raises(ApiError):
        repo.save(actor, config)


def test_manual_reservation_freezes_period_and_rejects_duplicate_active_work():
    from app.report_email_repository import ReportEmailRepository

    actor, config = setup_routine()
    repo = ReportEmailRepository(DB)
    saved = repo.save(actor, config)
    request_id = uuid4()
    reference = datetime(2026, 12, 2, 12, tzinfo=UTC)
    a = repo.reserve(actor, saved["id"], request_id=request_id, reference=reference)
    b = repo.reserve(actor, saved["id"], request_id=request_id, reference=reference)
    assert a["id"] == b["id"]
    assert a["period_start"] == datetime(2026, 11, 25, 4, tzinfo=UTC)
    assert a["period_end"] == datetime(2026, 12, 2, 4, tzinfo=UTC)
    with pytest.raises(ApiError):
        repo.reserve(actor, saved["id"], request_id=uuid4(), reference=reference)
    changed = repo.save(
        actor,
        config.model_copy(update={"name": "New revision"}),
        routine_id=saved["id"],
        expected_revision=1,
    )
    assert changed["revision"] == 2
    with psycopg.connect(DB) as conn:
        assert (
            conn.execute(
                "SELECT state FROM synergia.report_email_occurrences WHERE id=%s",
                (a["id"],),
            ).fetchone()[0]
            == "cancelled"
        )


def test_concurrent_reservation_is_idempotent_and_permission_revocation_is_fresh():
    from app.report_email_repository import ReportEmailRepository

    actor, config = setup_routine()
    repo = ReportEmailRepository(DB)
    saved = repo.save(actor, config)
    request_id = uuid4()
    reference = datetime(2026, 12, 2, 12, tzinfo=UTC)

    def reserve(_):
        return repo.reserve(
            actor, saved["id"], request_id=request_id, reference=reference
        )["id"]

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert len(set(executor.map(reserve, range(2)))) == 1
    with psycopg.connect(DB) as connection:
        connection.execute(
            "UPDATE synergia.user_role_assignments SET revoked_at=now() "
            "WHERE user_id=%s",
            (actor.user_id,),
        )
    with pytest.raises(ApiError) as denied:
        repo.save(actor, config)
    assert denied.value.status_code == 404


def test_rollback_refuses_to_delete_existing_history():
    from app.report_email_repository import ReportEmailRepository

    actor, config = setup_routine()
    saved = ReportEmailRepository(DB).save(actor, config)
    rollback = (
        Path(__file__).resolve().parents[2]
        / "database/rollbacks/0048_report_email_foundation.down.sql"
    )
    with psycopg.connect(DB) as connection:
        with pytest.raises(psycopg.errors.RaiseException), connection.transaction():
            connection.execute(rollback.read_text(), prepare=False)
        assert (
            connection.execute(
                "SELECT current_revision FROM synergia.report_email_routines "
                "WHERE id=%s",
                (saved["id"],),
            ).fetchone()[0]
            == 1
        )
