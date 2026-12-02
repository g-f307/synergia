"""HTTP route and authorization contract tests for /integrations/gmes-oqc/*."""

from __future__ import annotations

from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from app.authorization import (
    ActorContext,
    get_actor_context,
    get_authorization_repository,
)
from app.main import create_app

ORG_A = UUID("11111111-1111-4111-8111-111111111111")
ORG_B = UUID("22222222-2222-4222-8222-222222222222")


class _StubAuthRepo:
    def list_active_organizations(self, scopes):
        allowed = {
            ORG_A: {
                "id": ORG_A,
                "organization_code": "ORG-A",
                "display_name": "Org A",
            }
        }
        if None in scopes:
            return list(allowed.values())
        return [allowed[oid] for oid in scopes if oid in allowed]

    def audit_denial(self, *args, **kwargs):
        return None


def _actor(permissions: dict[str, set[UUID | None]]) -> ActorContext:
    return ActorContext(
        user_id=uuid4(),
        session_id=uuid4(),
        token_id=None,
        permissions=permissions,
        correlation_id=uuid4(),
    )


def _client_with_actor(actor: ActorContext, env_overrides: dict[str, str]):
    with patch.dict("os.environ", {"SYNERGIA_ENV": "test", **env_overrides}):
        app = create_app()
    app.dependency_overrides[get_actor_context] = lambda: actor
    app.dependency_overrides[get_authorization_repository] = lambda: _StubAuthRepo()
    return TestClient(app)


def test_gmes_configuration_reports_fail_closed_by_default() -> None:
    actor = _actor({"import.read": {ORG_A}})
    client = _client_with_actor(
        actor, {"GMES_RPA_ENABLED": "false", "GMES_API_ENABLED": "false"}
    )
    res = client.get("/integrations/gmes-oqc/configuration")
    assert res.status_code == 200
    body = res.json()
    assert body["rpa_enabled"] is False
    assert body["api_enabled"] is False
    assert body["available"] is False
    assert body["primary_channel"] == "rpa"
    assert body["complementary_channel"] == "api"
    assert body["reason"] == "gmes_rpa_disabled"


def test_gmes_trigger_and_run_return_503_when_disabled() -> None:
    actor = _actor(
        {
            "gmes.manage": {ORG_A},
            "import.create": {ORG_A},
            "import.read": {ORG_A},
        }
    )
    client = _client_with_actor(actor, {"GMES_RPA_ENABLED": "false"})
    res_trig = client.post(
        "/integrations/gmes-oqc/rpa/trigger",
        json={"organization_id": str(ORG_A)},
    )
    assert res_trig.status_code == 503
    assert res_trig.json()["error"]["code"] == "gmes_rpa_disabled"

    res_run = client.post(f"/integrations/gmes-oqc/synchronizations/{ORG_A}/run")
    assert res_run.status_code == 503
    assert res_run.json()["error"]["code"] == "gmes_rpa_disabled"


def test_gmes_put_sync_rejects_extra_fields_and_unauthorized_org() -> None:
    actor = _actor(
        {
            "gmes.manage": {ORG_A},
            "import.create": {ORG_A},
            "import.read": {ORG_A},
        }
    )
    client = _client_with_actor(actor, {"GMES_RPA_ENABLED": "true"})

    # Extra secret/token field must be rejected by strict schema (422)
    res_extra = client.put(
        f"/integrations/gmes-oqc/synchronizations/{ORG_A}",
        json={
            "enabled": True,
            "timezone": "America/Manaus",
            "daily_time": "06:00",
            "token": "not-allowed",
        },
    )
    assert res_extra.status_code == 422

    # Unauthorized org B must return 403
    res_org_b = client.put(
        f"/integrations/gmes-oqc/synchronizations/{ORG_B}",
        json={"enabled": True, "timezone": "America/Manaus", "daily_time": "06:00"},
    )
    assert res_org_b.status_code == 403


def test_gmes_routes_require_gmes_manage_for_sync_configuration() -> None:
    operator = _actor({"import.create": {ORG_A}, "import.read": {ORG_A}})
    client = _client_with_actor(operator, {"GMES_RPA_ENABLED": "true"})
    res = client.put(
        f"/integrations/gmes-oqc/synchronizations/{ORG_A}",
        json={"enabled": True, "timezone": "America/Manaus", "daily_time": "06:00"},
    )
    assert res.status_code == 403
