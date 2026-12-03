from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.authorization import ActorContext
from app.errors import ApiError


def test_routine_contract_normalizes_recipients_and_validates_applicable_filters():
    from app.report_email_contracts import ReportEmailRoutine

    config = ReportEmailRoutine(
        name="Resumo semanal",
        organization_id=uuid4(),
        to=[" TEAM@example.invalid ", "team@example.invalid"],
        cc=["team@example.invalid", "manager@example.invalid"],
        reports=[{"report_type": "workorder_consolidated", "filters": {}}],
        frequency="weekly",
        weekdays=[4, 0, 4],
    )
    assert config.to == ("team@example.invalid",)
    assert config.cc == ("manager@example.invalid",)
    assert config.weekdays == (0, 4)
    assert config.lookback_days == 7
    assert config.enabled is False
    with pytest.raises(ValidationError):
        ReportEmailRoutine.model_validate(config.model_dump() | {"cc": list(config.to)})
    invalid = config.model_dump() | {
        "reports": [
            {"report_type": "workorder_consolidated", "filters": {"priority": "high"}}
        ]
    }
    with pytest.raises(ValidationError):
        ReportEmailRoutine.model_validate(invalid)


@pytest.mark.parametrize(
    "change",
    [
        {"lookback_days": 0},
        {"lookback_days": 367},
        {"timezone": "../invalid"},
        {"daily_time": "24:00"},
        {"frequency": "weekly", "weekdays": []},
        {"frequency": "daily", "weekdays": [0]},
        {"export_format": "pdf"},
        {"to": ["other@example.invalid\r\nBcc: injected@example.invalid"]},
        {"reports": []},
        {"reports": [{"report_type": "unknown"}]},
        {"unexpected": "value"},
    ],
)
def test_routine_rejects_ambiguous_or_unsupported_configuration(change):
    from app.report_email_contracts import ReportEmailRoutine

    with pytest.raises(ValidationError):
        ReportEmailRoutine.model_validate(
            {
                "name": "Resumo",
                "organization_id": str(uuid4()),
                "to": ["team@example.invalid"],
                "cc": ["manager@example.invalid"],
                "reports": [{"report_type": "oqc_summary"}],
                **change,
            }
        )


def test_period_is_frozen_as_complete_local_days_in_utc():
    from app.report_email_contracts import report_window

    start, end = report_window(
        datetime(2026, 12, 2, 12, tzinfo=UTC), 7, "America/Manaus"
    )
    assert start == datetime(2026, 11, 25, 4, tzinfo=UTC)
    assert end == datetime(2026, 12, 2, 4, tzinfo=UTC)


def test_routine_requires_all_scoped_permissions_and_accepts_global_grants():
    from app.report_email_contracts import require_report_email_access

    organization_id = uuid4()
    permissions = {
        key: frozenset({None})
        for key in (
            "report.schedule.manage",
            "report.read",
            "report.generate",
            "report.export",
        )
    }
    actor = ActorContext(uuid4(), uuid4(), uuid4(), permissions, uuid4())
    require_report_email_access(actor, organization_id)
    actor.permissions["report.export"] = frozenset({uuid4()})
    with pytest.raises(ApiError):
        require_report_email_access(actor, organization_id)
