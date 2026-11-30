from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.authorization import get_actor_context
from app.main import app
from tests.conftest import TEST_ORGANIZATION_ID


@pytest.mark.parametrize(
    "document,expected_status,expected",
    [
        (
            [
                {"codeValue": "NW4", "private": "discard"},
                {"codeValue": "NW1"},
                {"codeValue": "NW4"},
            ],
            200,
            ["NW1", "NW4"],
        ),
        ([], 503, None),
        ([{"codeValue": "<invalid>"}], 503, None),
    ],
)
def test_source_organizations_are_discovered_and_minimized(
    monkeypatch, document, expected_status, expected
):
    import httpx

    from app import nfp_routes
    from app.nfp_client import NfpClient

    monkeypatch.setenv("NFP_ENABLED", "true")
    monkeypatch.setenv("NFP_BASE_URL", "https://nfp.synthetic.invalid")
    monkeypatch.setenv("NFP_TOKEN", "synthetic-only")

    def transport(request):
        assert request.url.path == "/api/v1/common/user-org"
        return httpx.Response(200, json=document)

    monkeypatch.setattr(
        nfp_routes,
        "NfpClient",
        lambda config: NfpClient(config, transport=httpx.MockTransport(transport)),
        raising=False,
    )
    with TestClient(app) as client:
        response = client.get("/integrations/nfp/source-organizations")
    assert response.status_code == expected_status
    if expected is not None:
        assert response.json() == expected
    assert "synthetic-only" not in response.text
    assert "discard" not in response.text


def test_source_organizations_never_query_lg_without_authorized_destination(
    monkeypatch,
):
    from app import nfp_routes
    from app.authorization import get_authorization_repository
    from tests.conftest import PermissiveAuthorizationRepository

    class NoDestinations(PermissiveAuthorizationRepository):
        def list_active_organizations(self, scopes):
            return []

    def forbidden_network(*args, **kwargs):
        pytest.fail("LG must not be contacted without an authorized destination")

    previous = app.dependency_overrides[get_authorization_repository]
    app.dependency_overrides[get_authorization_repository] = NoDestinations
    monkeypatch.setattr(nfp_routes, "NfpClient", forbidden_network, raising=False)
    try:
        with TestClient(app) as client:
            response = client.get("/integrations/nfp/source-organizations")
        assert response.status_code == 403
    finally:
        app.dependency_overrides[get_authorization_repository] = previous


def test_source_discovery_sanitizes_upstream_authentication_failure(monkeypatch):
    import httpx

    from app import nfp_routes
    from app.nfp_client import NfpClient

    monkeypatch.setenv("NFP_ENABLED", "true")
    monkeypatch.setenv("NFP_BASE_URL", "https://nfp.synthetic.invalid")
    monkeypatch.setenv("NFP_TOKEN", "synthetic-only")
    monkeypatch.setattr(
        nfp_routes,
        "NfpClient",
        lambda config: NfpClient(
            config,
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    401, json={"detail": "synthetic-private-upstream-detail"}
                )
            ),
        ),
    )
    with TestClient(app) as client:
        response = client.get("/integrations/nfp/source-organizations")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "nfp_credentials"
    assert "synthetic-private-upstream-detail" not in response.text
    assert "synthetic-only" not in response.text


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


def test_plan_bucket_serializes_decimal_without_scientific_notation():
    from datetime import date
    from decimal import Decimal

    from app.nfp_routes import PlanBucket

    cases = [
        (Decimal("0E-12"), "0.000000000000"),
        (Decimal("1E-12"), "0.000000000001"),
        (Decimal("4.125000000000"), "4.125000000000"),
        (
            Decimal("1234567890123456789012345.123456789012"),
            "1234567890123456789012345.123456789012",
        ),
        (None, None),
    ]
    for raw, expected in cases:
        bucket = PlanBucket(
            plant="SYN-PLANT",
            target_id="000012",
            demand_id="000034",
            workorder_number="000056",
            production_line="SYN-LINE",
            day=date(2026, 6, 15),
            quantity=raw,
            origins=[],
        )
        payload = bucket.model_dump(mode="json")
        assert payload["quantity"] == expected
        if expected is not None:
            assert "E" not in payload["quantity"] and "e" not in payload["quantity"]
