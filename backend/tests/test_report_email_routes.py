"""Contract, RBAC, and scheduler unit tests for /reports/schedules API."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.authorization import ActorContext, get_actor_context
from app.main import app
from app.report_email_contracts import (
    REQUIRED_PERMISSIONS,
    ReportEmailRoutine,
    ReportEmailSelection,
    compute_next_routine_run_at,
)
from app.report_email_routes import (
    get_report_email_pipeline,
    get_report_email_repository,
    require_report_schedule_manager,
)

ORG_ID = UUID("00000000-0000-4000-8000-000000000101")
ROUTINE_ID = UUID("00000000-0000-4000-8000-000000000202")
OCCURRENCE_ID = UUID("00000000-0000-4000-8000-000000000303")
USER_ID = UUID("00000000-0000-4000-8000-000000000404")


def _manager_actor() -> ActorContext:
    perms = {key: frozenset({ORG_ID}) for key in REQUIRED_PERMISSIONS}
    perms["access.admin"] = frozenset({None})
    return ActorContext(
        USER_ID,
        uuid4(),
        None,
        perms,
        uuid4(),
    )


def _sample_payload() -> dict:
    return {
        "name": "Resumo OQC Diário",
        "organization_id": str(ORG_ID),
        "enabled": True,
        "timezone": "America/Manaus",
        "daily_time": "08:00",
        "frequency": "daily",
        "weekdays": [],
        "lookback_days": 7,
        "stale_after_hours": 48,
        "reports": [{"report_type": "oqc_summary", "filters": {}}],
        "export_format": "csv",
        "to": ["gestor@lge.com"],
        "cc": ["qualidade@lge.com"],
        "empty_policy": "skip",
        "incomplete_policy": "block",
    }


class _FakeRepo:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)

    def list_authorized_organizations(self, actor: ActorContext) -> list[dict]:
        return [
            {
                "id": ORG_ID,
                "organization_code": "NW4",
                "display_name": "Manaus OQC",
            }
        ]

    def list_recipients(self, actor: ActorContext, organization_id: UUID) -> list[dict]:
        return [{"normalized_email": "gestor@lge.com", "authorized_at": self.now}]

    def authorize_recipient(
        self, actor: ActorContext, organization_id: UUID, email: str
    ) -> dict:
        return {"normalized_email": email.strip().lower(), "authorized_at": self.now}

    def revoke_recipient(
        self, actor: ActorContext, organization_id: UUID, email: str
    ) -> dict:
        return {"normalized_email": email.strip().lower(), "disabled_at": self.now}

    def _routine(self, revision: int = 1, enabled: bool = True) -> dict:
        payload = _sample_payload()
        payload["enabled"] = enabled
        return {
            "id": ROUTINE_ID,
            "organization_id": ORG_ID,
            "organization_name": "Manaus OQC",
            "organization_code": "NW4",
            "current_revision": revision,
            "next_run_at": self.now if enabled else None,
            "created_at": self.now,
            "updated_at": self.now,
            "definition": payload,
            "latest_occurrence": None,
        }

    def list_routines(self, actor, *, organization_id=None, page=1, page_size=25):
        return {
            "items": [self._routine()],
            "total": 1,
            "page": page,
            "page_size": page_size,
        }

    def save(self, actor, definition, *, routine_id=None, expected_revision=None):
        return {
            "id": routine_id or ROUTINE_ID,
            "revision": (expected_revision or 0) + 1,
            "organization_id": definition.organization_id,
            "next_run_at": self.now if definition.enabled else None,
        }

    def get_routine(self, actor, routine_id):
        return self._routine()

    def toggle_routine(self, actor, routine_id, *, enabled, expected_revision):
        return {
            "id": routine_id,
            "revision": expected_revision + 1,
            "organization_id": ORG_ID,
            "next_run_at": self.now if enabled else None,
        }

    def reserve(
        self,
        actor,
        routine_id,
        *,
        request_id,
        reference,
        test_send=False,
        preview_id=None,
    ):
        return {
            "id": OCCURRENCE_ID,
            "routine_id": routine_id,
            "organization_id": ORG_ID,
            "revision": 1,
            "trigger_type": "manual",
            "scheduled_at": reference,
            "period_start": datetime(2026, 11, 26, 4, 0, tzinfo=UTC),
            "period_end": datetime(2026, 12, 3, 4, 0, tzinfo=UTC),
            "state": "queued",
            "failure_code": None,
            "delivery_id": None,
            "created_at": self.now,
            "updated_at": self.now,
            "is_test": test_send,
        }

    def list_occurrences(self, actor, routine_id, *, page=1, page_size=25):
        return {
            "items": [
                {
                    **self.reserve(
                        actor,
                        routine_id,
                        request_id=uuid4(),
                        reference=self.now,
                    ),
                    "attachments": [
                        {
                            "report_version_id": uuid4(),
                            "report_type": "oqc_summary",
                            "filename": "oqc_summary_v1.csv",
                            "media_type": "text/csv",
                            "size_bytes": 18,
                            "sha256": "a" * 64,
                        }
                    ],
                }
            ],
            "total": 1,
            "page": page,
            "page_size": page_size,
        }

    def get_attachment(self, actor, routine_id, occurrence_id, report_type):
        return {
            "filename": "oqc_summary_v1.csv",
            "media_type": "text/csv",
            "content": b"col1,col2\n1,2\n",
            "sha256": "b" * 64,
        }


class _FakePipeline:
    def preview(self, actor, routine_id, *, reference=None):
        now = reference or datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
        return {
            "preview_id": uuid4(),
            "routine_id": routine_id,
            "revision": 1,
            "period_start": datetime(2026, 11, 26, 4, 0, tzinfo=UTC),
            "period_end": datetime(2026, 12, 3, 4, 0, tzinfo=UTC),
            "reference_at": now,
            "subject": "SYNERGIA — Resumo OQC Diário",
            "body": "Resumo OQC Diário",
            "html": "<html><body>Resumo</body></html>",
            "template_version": "report-email-v16@1.0.0",
            "warnings": [],
            "to": ["gestor@lge.com"],
            "cc": ["qualidade@lge.com"],
            "export_format": "csv",
            "attachments": [
                {
                    "report_type": "oqc_summary",
                    "filename": "oqc_summary_v1.csv",
                    "media_type": "text/csv",
                    "size_bytes": 14,
                    "sha256": "c" * 64,
                    "content_base64": "Y29sMSxjb2wyCjEsMgo=",
                }
            ],
        }


def test_compute_next_routine_run_at_handles_daily_weekly_paused_and_dst() -> None:
    paused = ReportEmailRoutine(
        name="Pausada",
        organization_id=ORG_ID,
        enabled=False,
        reports=(ReportEmailSelection(report_type="oqc_summary"),),
        to=("a@lge.com",),
        cc=("b@lge.com",),
    )
    assert compute_next_routine_run_at(paused) is None

    # 2026-11-01 01:15 fold=1 in America/New_York is 06:15 UTC;
    # 01:30 fold=0 is 05:30 UTC (past), so next run must be 2026-11-02 06:30 UTC.
    dst_routine = ReportEmailRoutine(
        name="DST",
        organization_id=ORG_ID,
        enabled=True,
        timezone="America/New_York",
        daily_time="01:30",
        frequency="daily",
        reports=(ReportEmailSelection(report_type="oqc_summary"),),
        to=("a@lge.com",),
        cc=("b@lge.com",),
    )
    now_dst = datetime(2026, 11, 1, 6, 15, tzinfo=UTC)
    assert compute_next_routine_run_at(dst_routine, now_dst) == datetime(
        2026, 11, 2, 6, 30, tzinfo=UTC
    )

    # Weekly on Wednesday (weekday=2)
    weekly = ReportEmailRoutine(
        name="Semanal",
        organization_id=ORG_ID,
        enabled=True,
        timezone="UTC",
        daily_time="09:00",
        frequency="weekly",
        weekdays=(2,),
        reports=(ReportEmailSelection(report_type="oqc_summary"),),
        to=("a@lge.com",),
        cc=("b@lge.com",),
    )
    # 2026-12-03 is Thursday (weekday=3); next Wednesday is 2026-12-09 09:00 UTC.
    assert compute_next_routine_run_at(
        weekly, datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
    ) == datetime(2026, 12, 9, 9, 0, tzinfo=UTC)

    # Spring-forward DST gap: 2026-03-08 02:30 in America/New_York does not exist;
    # contract requires first valid instant: 03:00 EDT = 07:00 UTC (not 03:30).
    gap_routine = ReportEmailRoutine(
        name="Gap",
        organization_id=ORG_ID,
        enabled=True,
        timezone="America/New_York",
        daily_time="02:30",
        frequency="daily",
        reports=(ReportEmailSelection(report_type="oqc_summary"),),
        to=("a@lge.com",),
        cc=("b@lge.com",),
    )
    assert compute_next_routine_run_at(
        gap_routine, datetime(2026, 3, 8, 5, 0, tzinfo=UTC)
    ) == datetime(2026, 3, 8, 7, 0, tzinfo=UTC)


def test_report_schedule_routes_full_contract() -> None:
    app.dependency_overrides[get_actor_context] = _manager_actor
    app.dependency_overrides[require_report_schedule_manager] = _manager_actor
    app.dependency_overrides[get_report_email_repository] = _FakeRepo
    app.dependency_overrides[get_report_email_pipeline] = _FakePipeline
    try:
        client = TestClient(app)
        assert client.get("/reports/schedules/options").status_code == 200
        assert (
            client.get(
                f"/reports/schedules/recipients?organization_id={ORG_ID}"
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/reports/schedules/recipients",
                json={"organization_id": str(ORG_ID), "email": "novo@lge.com"},
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/reports/schedules/recipients/revoke",
                json={"organization_id": str(ORG_ID), "email": "novo@lge.com"},
            ).status_code
            == 200
        )

        created = client.post("/reports/schedules", json=_sample_payload())
        assert created.status_code == 201
        assert created.json()["revision"] == 1

        listed = client.get("/reports/schedules")
        assert listed.status_code == 200
        assert listed.json()["total"] == 1

        detail = client.get(f"/reports/schedules/{ROUTINE_ID}")
        assert detail.status_code == 200
        assert detail.json()["id"] == str(ROUTINE_ID)

        updated = client.put(
            f"/reports/schedules/{ROUTINE_ID}",
            json={**_sample_payload(), "expected_revision": 1},
        )
        assert updated.status_code == 200
        assert updated.json()["revision"] == 2

        toggled = client.post(
            f"/reports/schedules/{ROUTINE_ID}/toggle",
            json={"enabled": False, "expected_revision": 2},
        )
        assert toggled.status_code == 200
        assert toggled.json()["next_run_at"] is None

        preview = client.post(f"/reports/schedules/{ROUTINE_ID}/preview", json={})
        assert preview.status_code == 200
        assert preview.json()["template_version"] == "report-email-v16@1.0.0"
        assert len(preview.json()["attachments"]) == 1

        run = client.post(
            f"/reports/schedules/{ROUTINE_ID}/run",
            json={"request_id": str(uuid4()), "test_send": True},
        )
        assert run.status_code == 202
        assert run.json()["state"] == "queued"

        history = client.get(f"/reports/schedules/{ROUTINE_ID}/occurrences")
        assert history.status_code == 200
        assert history.json()["total"] == 1

        download = client.get(
            f"/reports/schedules/{ROUTINE_ID}/occurrences/{OCCURRENCE_ID}"
            "/attachments/oqc_summary"
        )
        assert download.status_code == 200
        assert download.headers["x-content-type-options"] == "nosniff"
        assert "oqc_summary_v1.csv" in download.headers["content-disposition"]
    finally:
        app.dependency_overrides.clear()


def test_report_schedule_routes_reject_unauthenticated() -> None:
    client = TestClient(app)
    assert client.get("/reports/schedules").status_code in {401, 403}
    assert client.get("/reports/schedules/options").status_code in {401, 403}


def test_invalid_routine_payloads_return_422_not_500() -> None:
    app.dependency_overrides[get_actor_context] = _manager_actor
    app.dependency_overrides[require_report_schedule_manager] = _manager_actor
    app.dependency_overrides[get_report_email_repository] = _FakeRepo
    try:
        client = TestClient(app)
        invalid_cases = [
            {**_sample_payload(), "timezone": "Invalid/Timezone"},
            {**_sample_payload(), "daily_time": "25:99"},
            {**_sample_payload(), "frequency": "weekly", "weekdays": []},
            {
                **_sample_payload(),
                "to": ["same@lge.com"],
                "cc": ["same@lge.com"],
            },
        ]
        for body in invalid_cases:
            res = client.post("/reports/schedules", json=body)
            assert res.status_code == 422, res.text
    finally:
        app.dependency_overrides.clear()


def test_preview_fails_closed_without_public_base_url(monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://fake/db")
    monkeypatch.delenv("EMAIL_REPORT_PUBLIC_BASE_URL", raising=False)
    app.dependency_overrides[get_actor_context] = _manager_actor
    app.dependency_overrides[require_report_schedule_manager] = _manager_actor
    try:
        client = TestClient(app)
        res = client.post(f"/reports/schedules/{ROUTINE_ID}/preview", json={})
        assert res.status_code == 503
        assert res.json()["error"]["code"] == "report_email_configuration_invalid"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "client_reference",
    [
        "2099-01-01T12:00:00Z",  # future
        "2020-01-01T12:00:00Z",  # past
        "2026-12-03T12:00:00",  # naive (no timezone)
    ],
)
def test_preview_and_manual_run_reject_client_supplied_reference_at(
    client_reference: str,
) -> None:
    app.dependency_overrides[get_actor_context] = _manager_actor
    app.dependency_overrides[require_report_schedule_manager] = _manager_actor
    app.dependency_overrides[get_report_email_repository] = _FakeRepo
    app.dependency_overrides[get_report_email_pipeline] = _FakePipeline
    try:
        client = TestClient(app)
        preview_res = client.post(
            f"/reports/schedules/{ROUTINE_ID}/preview",
            json={"reference_at": client_reference},
        )
        assert preview_res.status_code == 422, preview_res.text

        run_res = client.post(
            f"/reports/schedules/{ROUTINE_ID}/run",
            json={
                "request_id": str(uuid4()),
                "test_send": False,
                "reference_at": client_reference,
            },
        )
        assert run_res.status_code == 422, run_res.text
    finally:
        app.dependency_overrides.clear()
