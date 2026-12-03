import base64

# SQL fixtures intentionally keep complete clauses, as in the reporting repository.
# ruff: noqa: E501
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from uuid import uuid4

import psycopg
import pytest
import test_migration_runner
import test_report_email_persistence
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from test_report_email_persistence import setup_routine

from app.email_config import EmailConfig
from app.email_delivery import (
    EmailDeliveryRepository,
    EmailDeliveryService,
    LocalCaptureEmailProvider,
)
from app.report_email_repository import ReportEmailRepository

DB = os.getenv("DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DB, reason="disposable DB required"),
]
REFERENCE = datetime(2026, 12, 2, 12, tzinfo=UTC)
migration_database = test_migration_runner.migration_database


@pytest.fixture(autouse=True)
def isolated_database(migration_database, monkeypatch):
    test_migration_runner.apply_legacy_schema(
        migration_database, len(test_migration_runner.MIGRATIONS)
    )
    dsn = make_conninfo(DB, dbname=migration_database)
    monkeypatch.setattr(test_report_email_persistence, "DB", dsn)
    monkeypatch.setitem(globals(), "DB", dsn)


def scene(*, seed=True, **changes):
    actor, definition = setup_routine()
    definition = type(definition).model_validate(
        definition.model_dump()
        | {
            "enabled": True,
            "incomplete_policy": "send_with_warning",
            "export_format": "json",
            "reports": [
                {"report_type": "workorder_consolidated"},
                {"report_type": "oqc_summary"},
            ],
            **changes,
        }
    )
    repository = ReportEmailRepository(DB)
    routine = repository.save(actor, definition)
    occurrence = repository.reserve(
        actor, routine["id"], request_id=uuid4(), reference=REFERENCE
    )
    if seed:
        with psycopg.connect(DB) as connection:
            for index, planned in enumerate((9, None)):
                execution = f"periodic-synthetic-{uuid4()}"
                connection.execute(
                    "INSERT INTO synergia.executions(id,status,organization_id,source,started_at,finished_at) "
                    "VALUES(%s,'completed',%s,'N-FP','2026-11-27T00:00:00Z','2026-11-29T13:00:00Z')",
                    (execution, definition.organization_id),
                )
                source = connection.execute(
                    "INSERT INTO synergia.source_files(execution_id,file_name,content_hash) "
                    "VALUES(%s,'synthetic.json',%s) RETURNING id",
                    (execution, str(index + 1) * 64),
                ).fetchone()[0]
                wo = connection.execute(
                    "INSERT INTO synergia.workorders(workorder_number,execution_id,source_file_id,"
                    "planned_quantity,produced_quantity,processing_status,updated_at) "
                    "VALUES('SYNTHETIC-WO',%s,%s,%s,0,'consolidated',%s) RETURNING id",
                    (
                        execution,
                        source,
                        planned,
                        datetime(2026, 11, 28 + index, 12, tzinfo=UTC),
                    ),
                ).fetchone()[0]
                lot = connection.execute(
                    "INSERT INTO synergia.lots(lot_number,workorder_id,execution_id,source_file_id,updated_at) "
                    "VALUES('SYNTHETIC-LOT',%s,%s,%s,'2026-11-29T12:00:00Z') RETURNING id",
                    (wo, execution, source),
                ).fetchone()[0]
                connection.execute(
                    "INSERT INTO synergia.oqc_decisions(workorder_id,lot_id,execution_id,source_file_id,"
                    "decision_state,reason,updated_at) VALUES(%s,%s,%s,%s,'pending','Synthetic',"
                    "'2026-11-29T12:00:00Z')",
                    (wo, lot, execution, source),
                )
    return actor, definition, routine, occurrence


def prepare(actor, occurrence, provider="local_capture"):
    from app.report_email_pipeline import ReportEmailPipeline

    return ReportEmailPipeline(
        DB, public_base_url="https://app.example.invalid"
    ).prepare(actor, occurrence["id"], provider=provider)


def test_periodic_pipeline_deduplicates_snapshots_and_sends_frozen_pair_once(tmp_path):
    actor, definition, _, occurrence = scene()
    result = prepare(actor, occurrence)
    assert result["state"] == "enqueued"
    assert prepare(actor, occurrence)["delivery_id"] == result["delivery_id"]
    with psycopg.connect(DB, row_factory=dict_row) as connection:
        artifacts = connection.execute(
            "SELECT a.* FROM synergia.report_email_attachments a WHERE occurrence_id=%s ORDER BY report_type",
            (occurrence["id"],),
        ).fetchall()
        assert len(artifacts) == 2
        workorder = json.loads(bytes(artifacts[1]["content"]))
        assert workorder["data"]["count"] == 1
        assert workorder["execution_id"] is None
        assert workorder["data"]["workorders"][0]["planned_quantity"] is None
        assert workorder["data"]["workorders"][0]["produced_quantity"] == 0
        assert workorder["data"]["workorders"][0]["serial_count"] == 0
        assert json.loads(bytes(artifacts[0]["content"]))["data"]["count"] == 1
        assert (
            "planned_quantity"
            not in json.loads(bytes(artifacts[0]["content"]))["data"]["items"][0]
        )
        ids = [row["report_version_id"] for row in artifacts]
        assert (
            connection.execute(
                "SELECT count(*) FROM synergia.report_versions WHERE id=ANY(%s) AND execution_id IS NULL",
                (ids,),
            ).fetchone()["count"]
            == 2
        )
    path = tmp_path / "capture.jsonl"
    config = EmailConfig(
        enabled=True,
        provider="local_capture",
        sender="sender@example.invalid",
        capture_path=path,
        consolidation_seconds=0,
    )
    worker = EmailDeliveryService(
        config, EmailDeliveryRepository(DB), LocalCaptureEmailProvider(path)
    )
    assert worker.run_once()["sent"] == 1
    assert worker.run_once()["processed"] == 0
    captured = json.loads(path.read_text().splitlines()[0])
    assert captured["cc"] == list(definition.cc)
    assert len(captured["attachments"]) == 2
    assert {base64.b64decode(a["content_base64"]) for a in captured["attachments"]} == {
        bytes(a["content"]) for a in artifacts
    }
    with psycopg.connect(DB) as connection:
        assert (
            connection.execute(
                "SELECT state FROM synergia.report_email_occurrences WHERE id=%s",
                (occurrence["id"],),
            ).fetchone()[0]
            == "accepted"
        )


@pytest.mark.parametrize(
    "changes,expected", [({}, "skipped"), ({"empty_policy": "send_empty"}, "enqueued")]
)
def test_empty_policy_is_recorded_without_inventing_data(changes, expected):
    actor, _, _, occurrence = scene(seed=False, **changes)
    assert prepare(actor, occurrence)["state"] == expected


def test_unknown_coverage_blocks_by_default_without_partial_artifacts():
    actor, _, _, occurrence = scene(incomplete_policy="block")
    assert prepare(actor, occurrence)["state"] == "blocked"
    with psycopg.connect(DB) as connection:
        assert (
            connection.execute(
                "SELECT count(*) FROM synergia.report_email_attachments WHERE occurrence_id=%s",
                (occurrence["id"],),
            ).fetchone()[0]
            == 0
        )


def test_two_preparers_produce_one_immutable_package():
    actor, _, _, occurrence = scene()
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: prepare(actor, occurrence), range(2)))
    assert results[0]["delivery_id"] == results[1]["delivery_id"]


def test_recipient_revocation_before_post_blocks_delivery(tmp_path):
    actor, definition, _, occurrence = scene()
    prepare(actor, occurrence)
    with psycopg.connect(DB) as connection:
        connection.execute(
            "UPDATE synergia.report_email_recipients SET disabled_at=now() WHERE organization_id=%s",
            (definition.organization_id,),
        )
    path = tmp_path / "capture.jsonl"
    config = EmailConfig(
        enabled=True,
        provider="local_capture",
        sender="sender@example.invalid",
        capture_path=path,
    )
    worker = EmailDeliveryService(
        config, EmailDeliveryRepository(DB), LocalCaptureEmailProvider(path)
    )
    assert worker.run_once()["sent"] == 0
    assert not path.exists()
    with psycopg.connect(DB) as connection:
        assert (
            connection.execute(
                "SELECT state FROM synergia.report_email_occurrences WHERE id=%s",
                (occurrence["id"],),
            ).fetchone()[0]
            == "blocked"
        )


def test_pause_after_claim_is_revalidated_before_transmission(tmp_path):
    actor, definition, routine, occurrence = scene(name="Synthetic {not_a_placeholder}")
    prepare(actor, occurrence)
    repository = EmailDeliveryRepository(DB)
    delivery = repository.claim(
        limit=1, provider="local_capture", max_attempts=3, consolidation_seconds=0
    )[0]
    ReportEmailRepository(DB).save(
        actor,
        definition.model_copy(update={"enabled": False}),
        routine_id=routine["id"],
        expected_revision=1,
    )
    path = tmp_path / "capture.jsonl"
    config = EmailConfig(
        enabled=True,
        provider="local_capture",
        sender="sender@example.invalid",
        capture_path=path,
    )
    worker = EmailDeliveryService(config, repository, LocalCaptureEmailProvider(path))
    assert worker._process(delivery)[0] == 0
    assert not path.exists()
    with psycopg.connect(DB) as connection:
        assert (
            connection.execute(
                "SELECT state FROM synergia.report_email_occurrences WHERE id=%s",
                (occurrence["id"],),
            ).fetchone()[0]
            == "blocked"
        )


@pytest.mark.parametrize("resolution", ["accepted", "not_accepted"])
def test_ambiguous_http_result_quarantines_occurrence_and_reconciliation_preserves_bytes(
    resolution,
):
    from app.email_reconciliation import EmailReconciliationRepository
    from app.errors import ApiError
    from app.lg_email_provider import LgEmailApiConfig, LgEmailApiProvider

    actor, definition, routine, occurrence = scene()
    prepared = prepare(actor, occurrence, "lg_email_api")

    class Transport:
        calls = 0

        def post(self, endpoint, content_type, payload, timeout):
            self.calls += 1
            return 500 if self.calls == 1 else 200

    transport = Transport()
    lg = LgEmailApiConfig(
        endpoint="https://mail.example.invalid/SMTP",
        allowed_endpoints=frozenset({"https://mail.example.invalid/SMTP"}),
        allowed_recipients=frozenset(definition.to + definition.cc),
        default_cc=definition.cc,
    )
    config = EmailConfig(
        enabled=True,
        provider="lg_email_api",
        sender="sender@example.invalid",
        lg_api=lg,
    )
    worker = EmailDeliveryService(
        config, EmailDeliveryRepository(DB), LgEmailApiProvider(lg, transport)
    )
    assert worker.run_once()["failed"] == 1
    assert worker.run_once()["processed"] == 0
    assert transport.calls == 1
    with psycopg.connect(DB) as connection:
        before = connection.execute(
            "SELECT content_hash FROM synergia.report_email_attachments WHERE occurrence_id=%s ORDER BY report_type",
            (occurrence["id"],),
        ).fetchall()
        assert (
            connection.execute(
                "SELECT state FROM synergia.report_email_occurrences WHERE id=%s",
                (occurrence["id"],),
            ).fetchone()[0]
            == "uncertain"
        )
    with pytest.raises(ApiError):
        ReportEmailRepository(DB).reserve(
            actor, routine["id"], request_id=uuid4(), reference=REFERENCE
        )
    EmailReconciliationRepository(DB).reconcile(
        prepared["delivery_id"],
        resolution=resolution,
        evidence="provider_log",
        request_id=uuid4(),
        actor_id=actor.user_id,
        workers_stopped=True,
    )
    result = worker.run_once()
    assert result["sent"] == (1 if resolution == "not_accepted" else 0)
    assert transport.calls == (2 if resolution == "not_accepted" else 1)
    with psycopg.connect(DB) as connection:
        assert (
            connection.execute(
                "SELECT state FROM synergia.report_email_occurrences WHERE id=%s",
                (occurrence["id"],),
            ).fetchone()[0]
            == "accepted"
        )
        assert (
            connection.execute(
                "SELECT content_hash FROM synergia.report_email_attachments WHERE occurrence_id=%s ORDER BY report_type",
                (occurrence["id"],),
            ).fetchall()
            == before
        )


def test_failure_of_second_report_rolls_back_first_artifact_and_all_deliveries(
    monkeypatch,
):
    import app.report_email_pipeline as pipeline
    from app.errors import ApiError

    actor, definition, _, occurrence = scene()
    export = pipeline._export_payload

    def fail_second(item, export_format):
        if item["report_type"] == "oqc_summary":
            raise ApiError(422, "report_email_attachment_limit", "Synthetic failure")
        return export(item, export_format)

    monkeypatch.setattr(pipeline, "_export_payload", fail_second)
    assert prepare(actor, occurrence)["state"] == "blocked"
    with psycopg.connect(DB) as connection:
        assert (
            connection.execute(
                "SELECT count(*) FROM synergia.report_versions WHERE organization_id=%s",
                (definition.organization_id,),
            ).fetchone()[0]
            == 0
        )
        assert (
            connection.execute(
                "SELECT count(*) FROM synergia.email_deliveries"
            ).fetchone()[0]
            == 0
        )


def test_window_does_not_resurrect_an_old_snapshot_when_current_row_is_outside_period():
    actor, _, _, occurrence = scene(reports=[{"report_type": "workorder_consolidated"}])
    with psycopg.connect(DB) as connection:
        connection.execute(
            "UPDATE synergia.workorders SET updated_at=%s WHERE id=(SELECT max(id) FROM synergia.workorders)",
            (occurrence["period_end"],),
        )
    assert prepare(actor, occurrence)["state"] == "skipped"


def test_cut_does_not_include_a_current_execution_published_after_reservation():
    actor, _, _, occurrence = scene(reports=[{"report_type": "workorder_consolidated"}])
    with psycopg.connect(DB) as connection:
        connection.execute(
            "UPDATE synergia.executions SET started_at='2026-12-03T00:00:00Z',finished_at='2026-12-03T01:00:00Z' WHERE id=(SELECT execution_id FROM synergia.workorders ORDER BY updated_at DESC,id DESC LIMIT 1)"
        )
    assert prepare(actor, occurrence)["state"] == "skipped"


@pytest.mark.parametrize(
    "imported_at,expected",
    [("2026-12-01T12:00:00Z", "enqueued"), ("2026-11-26T12:00:00Z", "blocked")],
)
def test_complete_source_provenance_distinguishes_fresh_from_stale(
    imported_at, expected
):
    actor, _, _, occurrence = scene(
        reports=[{"report_type": "workorder_consolidated"}], incomplete_policy="block"
    )
    with psycopg.connect(DB) as connection:
        wo, execution = connection.execute(
            "SELECT id,execution_id FROM synergia.workorders ORDER BY updated_at DESC,id DESC LIMIT 1"
        ).fetchone()
        fields = (
            "planned_quantity",
            "produced_quantity",
            "received_quantity",
            "released_quantity",
            "pending_quantity",
            "retained_quantity",
        )
        connection.execute(
            "UPDATE synergia.workorders SET planned_quantity=0,produced_quantity=0,received_quantity=0,released_quantity=0,pending_quantity=0,retained_quantity=0 WHERE id=%s",
            (wo,),
        )
        for source in ("N-FP", "GMES/OQC", "OWM", "TMS"):
            file_id = connection.execute(
                "INSERT INTO synergia.source_files(execution_id,file_name,content_hash,imported_at) VALUES(%s,%s,%s,%s) RETURNING id",
                (execution, f"synthetic-{uuid4()}.json", uuid4().hex * 2, imported_at),
            ).fetchone()[0]
            for field in ("workorder_number", *fields):
                connection.execute(
                    "INSERT INTO synergia.consolidated_field_provenance(execution_id,workorder_id,source_file_id,field_name,source,observed_value) VALUES(%s,%s,%s,%s,%s,'0'::jsonb)",
                    (execution, wo, file_id, field, source),
                )
    assert prepare(actor, occurrence)["state"] == expected


@pytest.mark.parametrize(
    "policy,exit_code,state",
    [
        ("send_with_warning", 0, "accepted"),
        ("block", 1, "blocked"),
    ],
)
def test_existing_worker_cli_prepares_reserved_report_only_with_explicit_opt_in(
    tmp_path,
    policy,
    exit_code,
    state,
):
    import subprocess
    import sys
    from pathlib import Path

    _, _, _, occurrence = scene(incomplete_policy=policy)
    capture = tmp_path / "capture.jsonl"
    root = Path(__file__).resolve().parents[2]
    environment = os.environ | {
        "DATABASE_URL": DB,
        "EMAIL_DELIVERY_ENABLED": "true",
        "EMAIL_PROVIDER": "local_capture",
        "EMAIL_FROM_ADDRESS": "sender@example.invalid",
        "EMAIL_CAPTURE_PATH": str(capture),
        "EMAIL_CONSOLIDATION_SECONDS": "0",
        "EMAIL_REPORT_PREPARATION_ENABLED": "true",
        "EMAIL_REPORT_PUBLIC_BASE_URL": "https://app.example.invalid",
    }
    result = subprocess.run(
        [sys.executable, str(root / "scripts/process_email_notifications.py")],
        cwd=root,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == exit_code, result.stderr
    assert capture.exists() == (state == "accepted")
    with psycopg.connect(DB) as connection:
        assert (
            connection.execute(
                "SELECT state FROM synergia.report_email_occurrences WHERE id=%s",
                (occurrence["id"],),
            ).fetchone()[0]
            == state
        )
