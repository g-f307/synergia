import pytest

pytest_plugins = ("tests.test_nfp_api_persistence",)
pytestmark = [
    pytest.mark.integration,
    pytest.mark.security,
    pytest.mark.real_authorization,
]


def test_manager_configures_scoped_schedule_and_operator_cannot(api):
    client, headers, ds = api
    path = "/integrations/nfp/synchronizations/" + str(ds[2])
    body = dict(enabled=True, timezone="America/Manaus", daily_time="03:30")
    operator = headers({"import.create": [ds[2]], "import.read": [ds[2]]})
    manager = headers(
        {"import.create": [ds[2]], "import.read": [ds[2]], "nfp.manage": [ds[2]]}
    )
    assert client.put(path, json=body, headers=operator).status_code == 403
    response = client.put(path, json=body, headers=manager)
    assert response.status_code == 200
    assert response.json()["daily_time"] == "03:30"
    assert response.json()["expected_days"] in (29, 30, 31, 32)
    other = headers(
        {"import.read": [ds[3]], "nfp.manage": [ds[3]], "import.create": [ds[3]]}
    )
    assert client.get(path, headers=other).status_code == 403
    assert client.put(path, json=body, headers=other).status_code == 403
    assert client.get(path, headers=operator).json()["can_manage"] is False


def test_cross_scope_configuration_denial_is_audited(api):
    client, headers, ds = api
    auth = headers(
        {"import.create": [ds[2]], "import.read": [ds[2]], "nfp.manage": [ds[2]]}
    )
    response = client.put(
        "/integrations/nfp/synchronizations/" + str(ds[3]),
        json={"enabled": True},
        headers=auth,
    )
    assert response.status_code == 403
    with ds[0].connect() as c:
        event = c.execute(
            """SELECT payload FROM synergia.identity_access_events
            WHERE event_key='authorization.denied' AND organization_id=%s""",
            (ds[3],),
        ).fetchone()
    assert event is not None
    assert event["payload"]["permission"] == "nfp.manage"


def test_schedule_api_rejects_credentials_dates_and_arbitrary_urls(api):
    client, headers, ds = api
    auth = headers(
        {"import.create": [ds[2]], "import.read": [ds[2]], "nfp.manage": [ds[2]]}
    )
    path = "/integrations/nfp/synchronizations/" + str(ds[2])
    for field, value in [
        ("token", "synthetic"),
        ("base_url", "https://attacker.invalid"),
        ("from_date", "2026-01-01"),
    ]:
        assert (
            client.put(
                path, json=dict(enabled=True, **{field: value}), headers=auth
            ).status_code
            == 422
        )


def test_source_discovery_requires_live_import_permission(api, monkeypatch):
    from app import nfp_routes

    client, headers, ds = api

    def forbidden_network(*args, **kwargs):
        pytest.fail("Unauthorized users must not trigger external discovery")

    monkeypatch.setattr(nfp_routes, "NfpClient", forbidden_network)
    path = "/integrations/nfp/source-organizations"
    assert client.get(path).status_code == 401
    assert (
        client.get(path, headers=headers({"access.admin": [None]})).status_code == 403
    )
