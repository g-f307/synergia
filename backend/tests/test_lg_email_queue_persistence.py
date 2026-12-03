from dataclasses import replace
from uuid import uuid4

import psycopg
import pytest
import test_smtp_queue_persistence

from app.email_delivery import EmailDeliveryService
from app.lg_email_provider import LgEmailApiConfig, LgEmailApiProvider

pytestmark = pytest.mark.integration


scene = test_smtp_queue_persistence.scene


def service(scene, status=200):
    class Transport:
        calls = 0

        def post(self, endpoint, content_type, payload, timeout):
            self.calls += 1
            assert b'name="CC"' in payload
            return status

    transport = Transport()
    lg = LgEmailApiConfig(
        endpoint="https://mail.example.invalid/SMTP",
        allowed_endpoints=frozenset({"https://mail.example.invalid/SMTP"}),
        allowed_recipients=frozenset(scene.addresses + ["manager@example.invalid"]),
        default_cc=("manager@example.invalid",),
    )
    config = replace(scene.config(), provider="lg_email_api", smtp=None, lg_api=lg)
    return EmailDeliveryService(
        config, scene.repository, LgEmailApiProvider(lg, transport)
    ), transport


def test_lg_worker_claims_notification_once_and_records_acceptance(scene):
    worker, transport = service(scene)
    assert worker.run_once()["sent"] == 1
    assert worker.run_once()["processed"] == 0
    assert transport.calls == 1
    assert scene.delivery()["provider"] == "lg_email_api"
    assert scene.delivery()["state"] == "sent"


def test_uncertain_lg_result_requires_explicit_reconciliation(scene):
    worker, transport = service(scene, 500)
    assert worker.run_once()["failed"] == 1
    row = scene.delivery()
    assert row["failure_code"] == "lg_email_confirmation_unknown"
    assert worker.run_once()["processed"] == 0
    assert transport.calls == 1
    result = scene.reconciler.reconcile(
        row["id"],
        resolution="accepted",
        evidence="recipient_confirmation",
        request_id=uuid4(),
        actor_id=uuid4(),
        workers_stopped=True,
    )
    assert result["resulting_state"] == "sent"
    assert scene.delivery()["provider_reference"] == f"lg-email-{row['id']}"


def test_expired_lg_lease_is_quarantined_without_resend(scene):
    worker, transport = service(scene)
    deliveries = scene.repository.claim(
        limit=5, provider="lg_email_api", max_attempts=3, consolidation_seconds=0
    )
    assert len(deliveries) == 1
    with psycopg.connect(scene.database) as conn:
        conn.execute(
            "UPDATE synergia.email_deliveries "
            "SET claimed_at=now()-interval '6 minutes' WHERE id=%s",
            (deliveries[0]["id"],),
        )
    assert worker.run_once()["processed"] == 0
    assert transport.calls == 0
    assert scene.delivery()["failure_code"] == "lg_email_confirmation_unknown"
    with pytest.raises(ValueError):
        scene.repository.fail(
            deliveries[0]["id"],
            1,
            code="lg_email_confirmation_unknown",
            retry=True,
            retry_after=None,
        )


def test_reconcile_nonacceptance_requires_provider_log_and_does_not_send(scene):
    worker, transport = service(scene, 500)
    worker.run_once()
    row = scene.delivery()
    result = scene.reconciler.reconcile(
        row["id"],
        resolution="not_accepted",
        evidence="provider_log",
        request_id=uuid4(),
        actor_id=uuid4(),
        workers_stopped=True,
    )
    assert result["resulting_state"] == "retry"
    assert transport.calls == 1
