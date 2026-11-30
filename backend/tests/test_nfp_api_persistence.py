from uuid import uuid4

# Complete synthetic fixture SQL improves reviewability.
# ruff: noqa: E501
import psycopg
import pytest
from fastapi.testclient import TestClient

from app.auth.config import AuthConfig
from app.auth.security import TokenCodec
from app.main import create_app
from tests.test_nfp_persistence import create, handler, run

pytest_plugins = ("tests.test_nfp_persistence",)
pytestmark = [
    pytest.mark.integration,
    pytest.mark.security,
    pytest.mark.real_authorization,
]


@pytest.fixture
def api(nfp_dataset, monkeypatch):
    repo, actor, org, other, root = nfp_dataset
    monkeypatch.setenv("DATABASE_URL", repo.database_url)
    monkeypatch.setenv("SYNERGIA_ENV", "test")
    monkeypatch.setenv(
        "AUTH_JWT_SIGNING_KEY", "synthetic-234-signing-key-at-least-32-bytes"
    )
    monkeypatch.setenv("AUTH_JWT_ISSUER", "synthetic-234")
    monkeypatch.setenv("AUTH_JWT_AUDIENCE", "synthetic-234-api")
    monkeypatch.setenv("NFP_ENABLED", "true")
    monkeypatch.setenv("NFP_BASE_URL", "https://nfp.synthetic.invalid")
    monkeypatch.setenv("NFP_TOKEN", "synthetic-only-not-real")
    codec = TokenCodec(AuthConfig.from_env())

    def headers(grants):
        user, session = uuid4(), uuid4()
        with psycopg.connect(repo.database_url) as c:
            c.execute(
                "INSERT INTO synergia.identity_users (id,status,display_name) VALUES (%s,'active','Synthetic NFP API')",
                (user,),
            )
            c.execute(
                "INSERT INTO synergia.identity_sessions (id,user_id,status,idle_expires_at,absolute_expires_at,authentication_method) VALUES (%s,%s,'active',now()+interval '1 hour',now()+interval '2 hours','synthetic')",
                (session, user),
            )
            for permission, scopes in grants.items():
                for scope in scopes:
                    c.execute(
                        "INSERT INTO synergia.user_permission_assignments (user_id,permission_id,organization_id) SELECT %s,id,%s FROM synergia.permissions WHERE normalized_key=%s",
                        (user, scope, permission),
                    )
        return {"Authorization": "Bearer " + codec.issue_access(user, session)[0]}

    with TestClient(create_app()) as client:
        yield client, headers, nfp_dataset


def test_accepted_request_is_durable_before_any_network_or_pipeline(api):
    client, headers, ds = api
    auth = headers({"import.create": [ds[2]], "import.read": [ds[2]]})
    body = {
        "organization_id": str(ds[2]),
        "from_date": "2026-06-15",
        "to_date": "2026-06-15",
        "idempotency_key": str(uuid4()),
    }
    response = client.post("/integrations/nfp/collections", json=body, headers=auth)
    assert response.status_code == 202
    assert response.json()["state"] == "queued"
    with psycopg.connect(ds[0].database_url) as c:
        assert c.execute("SELECT count(*) FROM synergia.executions").fetchone()[0] == 0
    run(ds, handler)
    result = client.get(
        "/integrations/nfp/collections/" + response.json()["id"], headers=auth
    )
    assert result.status_code == 200
    assert result.json()["units_done"] == 2
    assert result.json()["state"] == "completed"
    assert "artifact_key" not in result.text
    assert "synthetic-only-not-real" not in result.text


def test_metadata_and_bucket_access_do_not_cross_iam_scope(api):
    client, headers, ds = api
    collection = create(ds)
    run(ds, handler)
    other = headers({"import.read": [ds[3]], "business.read": [ds[3]]})
    base = "/integrations/nfp/collections/" + str(collection["id"])
    assert client.get(base, headers=other).status_code == 404
    assert client.get(base + "/buckets", headers=other).status_code == 404
    assert client.get("/integrations/nfp/collections", headers=other).json() == []


def test_bucket_read_requires_business_permission_and_exposes_no_storage_key(api):
    client, headers, ds = api
    collection = create(ds)
    run(ds, handler)
    url = "/integrations/nfp/collections/" + str(collection["id"]) + "/buckets"
    assert client.get(url, headers=headers({"import.read": [ds[2]]})).status_code == 403
    response = client.get(url, headers=headers({"business.read": [ds[2]]}))
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["workorder_number"] == "000056"
    assert body["items"][0]["quantity"] == "4.125000000000"
    assert body["items"][0]["plant"] == "SYN-PLANT"
    assert len(body["items"][0]["origins"]) == 2
    assert "artifact" not in response.text


def test_admin_permission_alone_never_authorizes_collection(api):
    client, headers, ds = api
    auth = headers({"access.admin": [None]})
    assert (
        client.get("/integrations/nfp/configuration", headers=auth).status_code == 403
    )


def test_global_import_permission_does_not_choose_first_iam_destination(api):
    client, headers, ds = api
    response = client.post(
        "/integrations/nfp/collections",
        headers=headers({"import.create": [None]}),
        json={
            "from_date": "2026-06-15",
            "to_date": "2026-06-15",
            "idempotency_key": str(uuid4()),
        },
    )
    assert response.status_code == 422
