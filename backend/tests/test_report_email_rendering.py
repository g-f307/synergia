from datetime import UTC, datetime
from uuid import UUID

import pytest


def report():
    return {
        "report_id": UUID("00000000-0000-4000-8000-000000000001"),
        "version_id": UUID("00000000-0000-4000-8000-000000000002"),
        "version": 1,
        "report_type": "workorder_consolidated",
        "state": "succeeded",
        "completeness": "partial",
        "generation_mode": "periodic",
        "execution_id": None,
        "organization_id": UUID("00000000-0000-4000-8000-000000000003"),
        "requested_by_user_id": UUID("00000000-0000-4000-8000-000000000004"),
        "reference_at": datetime(2026, 12, 2, 12, tzinfo=UTC),
        "filters": {},
        "schema_version": "periodic-report@1.0.0",
        "created_at": datetime(2026, 12, 2, 12, tzinfo=UTC),
        "data": {
            "kind": "workorder_consolidated",
            "count": 1,
            "workorders": [
                {
                    "workorder_number": " =1+1",
                    "planned_quantity": None,
                    "produced_quantity": 0,
                    "lots": [],
                }
            ],
            "periodic": {
                "period_start": "2026-11-25T04:00:00+00:00",
                "period_end": "2026-12-02T04:00:00+00:00",
                "timezone": "America/Manaus",
                "date_basis": "updated_at",
                "coverage": "unknown",
                "warnings": ["coverage_unknown"],
                "last_updated_at": None,
                "contributing_execution_ids": [],
            },
        },
    }


def test_periodic_export_preserves_nulls_window_and_csv_formula_protection():
    import json

    from app.reports import _export_payload

    content, _, _ = _export_payload(report(), "json")
    data = json.loads(content)
    assert data["execution_id"] is None
    assert data["data"]["workorders"][0]["planned_quantity"] is None
    assert data["data"]["workorders"][0]["produced_quantity"] == 0
    csv, _, _ = _export_payload(report(), "csv")
    assert b"period_start" in csv
    assert b"updated_at" in csv
    assert b"' =1+1" in csv


def test_versioned_template_escapes_values_and_links_to_exact_snapshot():
    from app.email_contracts import EmailAttachment
    from app.report_email_rendering import render_report_email

    result = render_report_email(
        routine_name='<script>alert("x")</script>',
        organization_name="A & B",
        reports=[report()],
        attachments=[EmailAttachment("report.json", "application/json", b"{}")],
        public_base_url="https://app.example.invalid",
    )
    assert result.template_version == "report-email-v16@1.0.0"
    assert "<script>" not in result.html
    assert "&lt;script&gt;" in result.html
    assert "A &amp; B" in result.html
    assert "max-width:800px" in result.html
    assert 'width="800"' in result.html
    assert "data:image/png;base64," in result.html
    assert "background-color:#A50034" in result.html
    assert "?version=1" in result.html
    assert "reports/00000000-0000-4000-8000-000000000001" in result.html
    assert "coverage_unknown" not in result.html
    assert "cobertura das fontes não foi determinada" in result.html
    assert "Fonte N-FP" not in result.html
    assert "report.json" in result.html
    assert "updated_at" in result.body
    assert "2026-11-25T04:00:00+00:00" in result.body


def test_two_reports_use_the_limiting_source_update_not_only_the_first():
    from app.report_email_rendering import render_report_email

    first, second = report(), report()
    second["report_type"] = "oqc_summary"
    first["data"]["periodic"]["last_updated_at"] = "2026-12-01T12:00:00+00:00"
    second["data"]["periodic"]["last_updated_at"] = "2026-11-26T12:00:00+00:00"
    result = render_report_email(
        routine_name="Synthetic",
        organization_name="Synthetic",
        reports=[first, second],
        attachments=[],
        public_base_url="https://app.example.invalid",
    )
    assert "Atualização limitante das fontes: 2026-11-26T12:00:00+00:00" in result.body


def test_renderer_rejects_mixed_organizations_or_periods():
    from uuid import uuid4

    from app.report_email_rendering import render_report_email

    first, second = report(), report()
    second["organization_id"] = uuid4()
    with pytest.raises(ValueError):
        render_report_email(
            routine_name="Synthetic",
            organization_name="Synthetic",
            reports=[first, second],
            attachments=[],
            public_base_url="https://app.example.invalid",
        )


@pytest.mark.parametrize(
    "base",
    [
        "javascript:alert(1)",
        "https://x.invalid/?token=bad",
        "https://user:pass@x.invalid",
    ],
)
def test_template_rejects_unapproved_public_url_shapes(base):
    from app.report_email_rendering import render_report_email

    with pytest.raises(ValueError):
        render_report_email(
            routine_name="Test",
            organization_name="Synthetic",
            reports=[report()],
            attachments=[],
            public_base_url=base,
        )
