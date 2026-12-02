"""HTTP route tests for /integrations/gerp endpoints and RBAC enforcement."""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from app.authorization import (
    ActorContext,
    get_actor_context,
    get_authorization_repository,
)
from app.errors import ApiError
from app.gerp_routes import get_gerp_repository
from app.main import create_app


class _NoopAuthRepo:
    def audit_denial(self, *_args, **_kwargs):
        return None


class StubGerpRepo:
    def __init__(self, org_id: UUID):
        self.org_id = org_id
        self.active = False
        self.schedule = {
            "enabled": False,
            "timezone": "America/Manaus",
            "daily_time": "08:00",
            "lookback_days": 1,
            "responsibilities": ["NW1", "NW4", "NW7", "NW8"],
            "next_run_at": None,
            "updated_at": None,
        }
        self.run_id = uuid4()
        self.now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)

    def _run_summary(
        self, state: str = "completed", stage: str = "completed", percent: int = 100
    ):
        return {
            "id": self.run_id,
            "organization_id": self.org_id,
            "trigger_type": "manual",
            "scheduled_day": date(2026, 12, 1),
            "from_date": date(2026, 12, 1),
            "to_date": date(2026, 12, 1),
            "responsibilities": ["NW1", "NW4"],
            "state": state,
            "stage": stage,
            "progress_percent": percent,
            "current_organization": "NW4" if state == "collecting" else None,
            "completed_organizations": 1 if state == "collecting" else 2,
            "total_organizations": 2,
            "attempts": 1,
            "error_code": None,
            "created_at": self.now,
            "started_at": self.now,
            "finished_at": self.now if state == "completed" else None,
            "updated_at": self.now,
            "result_status": "com_holds" if state == "completed" else None,
            "total_records": 2 if state == "completed" else None,
        }

    def list_organizations(self, _actor):
        return [
            {
                "id": self.org_id,
                "organization_code": "NW4",
                "display_name": "Manaus OQC",
            }
        ]

    def get_sync_status(self, organization_id: UUID, actor: ActorContext):
        active_run = (
            self._run_summary("collecting", "collecting_org", 65)
            if self.active
            else None
        )
        latest_run = active_run or self._run_summary()
        return {
            "organization_id": organization_id,
            **self.schedule,
            "can_manage": actor.allows("import.create", organization_id),
            "can_read_holds": actor.allows("business.read", organization_id),
            "active_run": active_run,
            "latest_run": latest_run,
            "recent_runs": [latest_run],
        }

    def upsert_schedule(self, organization_id: UUID, actor: ActorContext, **kwargs):
        self.schedule.update(kwargs)
        self.schedule["next_run_at"] = self.now if kwargs["enabled"] else None
        self.schedule["updated_at"] = self.now
        return self.get_sync_status(organization_id, actor)

    def enqueue_manual_run(self, organization_id: UUID, actor: ActorContext, **_kwargs):
        if self.active:
            raise ApiError(
                409,
                "gerp_run_already_active",
                "Já existe uma coleta GERP em andamento para esta organização",
            )
        self.active = True
        return self.get_sync_status(organization_id, actor)

    def get_wip_check(
        self,
        organization_id: UUID,
        *,
        run_id=None,
        scheduled_day=None,
        page=1,
        page_size=50,
        include_holds=False,
    ):
        holds = [
            {
                "organizacao": "NW4",
                "dados": {"HOLDGROUPCODE": "NW4H0000001", "STATUS": "Hold"},
            },
            {
                "organizacao": "NW4",
                "dados": {"HOLDGROUPCODE": "NW4H0000002", "STATUS": "Hold"},
            },
        ]
        result = None
        if include_holds:
            start = (page - 1) * page_size
            result = {
                "schema_version": "gerp-wip-rpa@1.0.0",
                "status": "com_holds",
                "filtros": {
                    "receipt_date_inicio": "2026-12-01",
                    "receipt_date_fim": "2026-12-01",
                    "outgoing_status": "Hold",
                },
                "organizacoes": [],
                "total_registros": 2,
                "holds": holds[start : start + page_size],
            }
        return self._run_summary() | {
            "result": result,
            "page": page,
            "page_size": page_size,
        }


def _client(actor: ActorContext, repo: StubGerpRepo) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_actor_context] = lambda: actor
    app.dependency_overrides[get_authorization_repository] = lambda: _NoopAuthRepo()
    app.dependency_overrides[get_gerp_repository] = lambda: repo
    return TestClient(app)


def test_gerp_routes_schedule_manual_trigger_and_paginated_holds(monkeypatch):
    monkeypatch.setenv("GERP_RPA_ENABLED", "true")
    org_id = uuid4()
    repo = StubGerpRepo(org_id)
    actor = ActorContext(
        uuid4(),
        uuid4(),
        uuid4(),
        {
            "import.read": frozenset({org_id}),
            "import.create": frozenset({org_id}),
            "business.read": frozenset({org_id}),
        },
        uuid4(),
    )
    client = _client(actor, repo)

    orgs = client.get("/integrations/gerp/organizations")
    assert orgs.status_code == 200
    assert orgs.json()[0]["organization_code"] == "NW4"

    saved = client.put(
        "/integrations/gerp/sync",
        json={
            "organization_id": str(org_id),
            "enabled": True,
            "timezone": "America/Manaus",
            "daily_time": "09:30",
            "lookback_days": 7,
            "responsibilities": ["NW4", "NW1"],
        },
    )
    assert saved.status_code == 200
    assert saved.json()["enabled"] is True
    assert saved.json()["daily_time"] == "09:30"
    assert saved.json()["responsibilities"] == ["NW1", "NW4"]

    queued = client.post(
        "/integrations/gerp/sync/run", json={"organization_id": str(org_id)}
    )
    assert queued.status_code == 202
    assert queued.json()["active_run"]["progress_percent"] == 65

    conflict = client.post(
        "/integrations/gerp/sync/run", json={"organization_id": str(org_id)}
    )
    assert conflict.status_code == 409

    wip = client.get(
        f"/integrations/gerp/wip-check?organization_id={org_id}&page=1&page_size=1"
    )
    assert wip.status_code == 200
    assert wip.json()["result"]["total_registros"] == 2
    assert len(wip.json()["result"]["holds"]) == 1

    monkeypatch.setenv("GERP_RPA_ENABLED", "false")
    repo.active = False
    disabled = client.post(
        "/integrations/gerp/sync/run", json={"organization_id": str(org_id)}
    )
    assert disabled.status_code == 503
    assert not repo.active
    pause = client.put(
        "/integrations/gerp/sync",
        json={"organization_id": str(org_id), "enabled": False},
    )
    assert pause.status_code == 200


def test_gerp_routes_enforce_permissions_and_hide_holds_without_business_read():
    org_id = uuid4()
    other_org = uuid4()
    repo = StubGerpRepo(org_id)
    reader_only = ActorContext(
        uuid4(),
        uuid4(),
        uuid4(),
        {"import.read": frozenset({org_id})},
        uuid4(),
    )
    client = _client(reader_only, repo)

    assert (
        client.post(
            "/integrations/gerp/sync/run", json={"organization_id": str(org_id)}
        ).status_code
        == 403
    )
    assert (
        client.get(f"/integrations/gerp/sync?organization_id={other_org}").status_code
        == 404
    )

    wip = client.get(f"/integrations/gerp/wip-check?organization_id={org_id}")
    assert wip.status_code == 200
    assert wip.json()["result"] is None
