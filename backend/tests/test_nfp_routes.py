from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.authorization import get_actor_context
from app.main import app
from tests.conftest import TEST_ORGANIZATION_ID


@pytest.fixture(autouse=True)
def configured_database(monkeypatch):
    # Validation and permission rejection must not open a connection.
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql://synthetic@localhost/nfp_route_tests"
    )


def test_nfp_disabled_does_not_break_application(monkeypatch):
    monkeypatch.delenv("NFP_ENABLED", raising=False)
    with TestClient(app) as client:
        response = client.get("/integrations/nfp/configuration")
    assert response.status_code == 200
    assert response.json()["available"] is False


@pytest.mark.parametrize(
    "changes",
    [
        {"from_date": "2026-06-31"},
        {"to_date": "2026-06-14"},
        {"to_date": "2026-06-22"},
        {"token": "must-not-accept"},
        {"base_url": "https://attacker.invalid"},
        {"organizations": ["SYN-A"]},
    ],
)
def test_request_rejects_invalid_period_and_untrusted_configuration(
    changes, monkeypatch
):
    monkeypatch.setenv("NFP_ENABLED", "true")
    monkeypatch.setenv("NFP_BASE_URL", "https://nfp.synthetic.invalid")
    monkeypatch.setenv("NFP_TOKEN", "synthetic-only")
    request = {
        "organization_id": str(TEST_ORGANIZATION_ID),
        "from_date": "2026-06-15",
        "to_date": "2026-06-15",
        "idempotency_key": str(uuid4()),
        **changes,
    }
    with TestClient(app) as client:
        response = client.post("/integrations/nfp/collections", json=request)
    assert response.status_code == 422


def test_direct_call_without_permission_is_rejected(monkeypatch):
    from app.authorization import ActorContext
    from tests.conftest import (
        TEST_CORRELATION_ID,
        TEST_SESSION_ID,
        TEST_TOKEN_ID,
        TEST_USER_ID,
    )

    previous = app.dependency_overrides[get_actor_context]
    app.dependency_overrides[get_actor_context] = lambda: ActorContext(
        TEST_USER_ID, TEST_SESSION_ID, TEST_TOKEN_ID, {}, TEST_CORRELATION_ID
    )
    try:
        with TestClient(app) as client:
            response = client.post(
                "/integrations/nfp/collections",
                json={
                    "organization_id": str(TEST_ORGANIZATION_ID),
                    "from_date": "2026-06-15",
                    "to_date": "2026-06-15",
                    "idempotency_key": str(uuid4()),
                },
            )
        assert response.status_code == 403
    finally:
        app.dependency_overrides[get_actor_context] = previous
