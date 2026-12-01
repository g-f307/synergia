"""HTTP route contract tests for POST /integrations/nfp/rpa/ingest."""

from __future__ import annotations

from uuid import uuid4

from fastapi.testclient import TestClient

from app.authorization import ActorContext, get_actor_context
from app.main import app
from app.nfp_routes import get_nfp_rpa_repository
from app.nfp_rpa_contract import RPA_ADAPTER
from tests.conftest import (
    TEST_CORRELATION_ID,
    TEST_ORGANIZATION_ID,
    TEST_SESSION_ID,
    TEST_TOKEN_ID,
    TEST_USER_ID,
)


def _sample_batch() -> dict:
    return {
        "schema_version": RPA_ADAPTER,
        "report": "Production Plan [R+F]",
        "day_format": "MM/DD",
        "date_columns": ["11/30"],
        "validation": {"status": "structural_checks_passed", "warnings": []},
        "sources": [
            {
                "id": 1,
                "file": "Production_Plan_NW1.xlsx",
                "sha256": "b" * 64,
                "requested_plant": "NW1",
            }
        ],
        "record_count": 1,
        "records": [
            {
                "source_id": 1,
                "source_row": 2,
                "plant": "NW1",
                "target_id": "000101",
                "quantities_by_day": {"11/30": 4},
            }
        ],
    }


def test_rpa_ingest_is_fail_closed_by_default(monkeypatch) -> None:
    monkeypatch.delenv("NFP_RPA_FALLBACK_ENABLED", raising=False)
    app.dependency_overrides[get_nfp_rpa_repository] = lambda: object()
    try:
        with TestClient(app) as client:
            response = client.post(
                "/integrations/nfp/rpa/ingest",
                json={
                    "organization_id": str(TEST_ORGANIZATION_ID),
                    "idempotency_key": str(uuid4()),
                    "reference_date": "2026-11-30",
                    "batch": _sample_batch(),
                },
            )
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "nfp_rpa_disabled"
    finally:
        app.dependency_overrides.pop(get_nfp_rpa_repository, None)


def test_rpa_ingest_requires_import_create_permission(monkeypatch) -> None:
    monkeypatch.setenv("NFP_RPA_FALLBACK_ENABLED", "true")
    previous = app.dependency_overrides[get_actor_context]
    app.dependency_overrides[get_actor_context] = lambda: ActorContext(
        TEST_USER_ID, TEST_SESSION_ID, TEST_TOKEN_ID, {}, TEST_CORRELATION_ID
    )
    app.dependency_overrides[get_nfp_rpa_repository] = lambda: object()
    try:
        with TestClient(app) as client:
            response = client.post(
                "/integrations/nfp/rpa/ingest",
                json={
                    "organization_id": str(TEST_ORGANIZATION_ID),
                    "idempotency_key": str(uuid4()),
                    "reference_date": "2026-11-30",
                    "batch": _sample_batch(),
                },
            )
        assert response.status_code == 403
    finally:
        app.dependency_overrides[get_actor_context] = previous
        app.dependency_overrides.pop(get_nfp_rpa_repository, None)


def test_rpa_ingest_rejects_extra_fields_and_accepts_valid_payload(monkeypatch) -> None:
    monkeypatch.setenv("NFP_RPA_FALLBACK_ENABLED", "true")
    cid = uuid4()

    class StubRepo:
        def ingest(self, **kwargs):
            return {
                "collection_id": cid,
                "execution_id": "exec-rpa-1",
                "state": "completed",
                "reused_execution": False,
                "accepted": 1,
                "rejected": 0,
                "duplicates": 0,
                "warnings": [],
                "requested_plants": ["NW1"],
            }

    app.dependency_overrides[get_nfp_rpa_repository] = lambda: StubRepo()
    try:
        with TestClient(app) as client:
            bad = client.post(
                "/integrations/nfp/rpa/ingest",
                json={
                    "organization_id": str(TEST_ORGANIZATION_ID),
                    "idempotency_key": str(uuid4()),
                    "reference_date": "2026-11-30",
                    "batch": _sample_batch(),
                    "token": "must-never-be-accepted",
                },
            )
            assert bad.status_code == 422

            ok = client.post(
                "/integrations/nfp/rpa/ingest",
                json={
                    "organization_id": str(TEST_ORGANIZATION_ID),
                    "idempotency_key": str(uuid4()),
                    "reference_date": "2026-11-30",
                    "batch": _sample_batch(),
                },
            )
            assert ok.status_code == 201
            body = ok.json()
            assert body["collection_id"] == str(cid)
            assert body["execution_id"] == "exec-rpa-1"
            assert body["accepted"] == 1
    finally:
        app.dependency_overrides.pop(get_nfp_rpa_repository, None)


def test_rpa_trigger_fail_closed_and_accepts_manual_trigger(monkeypatch) -> None:
    cid = uuid4()

    class StubRepo:
        def enqueue_manual(self, **kwargs):
            return {"collection_id": cid, "state": "queued"}

    app.dependency_overrides[get_nfp_rpa_repository] = lambda: StubRepo()
    try:
        monkeypatch.delenv("NFP_RPA_FALLBACK_ENABLED", raising=False)
        with TestClient(app) as client:
            disabled = client.post(
                "/integrations/nfp/rpa/trigger",
                json={
                    "organization_id": str(TEST_ORGANIZATION_ID),
                    "idempotency_key": str(uuid4()),
                    "reference_date": "2026-11-30",
                },
            )
            assert disabled.status_code == 503

        monkeypatch.setenv("NFP_RPA_FALLBACK_ENABLED", "true")
        with TestClient(app) as client:
            ok = client.post(
                "/integrations/nfp/rpa/trigger",
                json={
                    "organization_id": str(TEST_ORGANIZATION_ID),
                    "idempotency_key": str(uuid4()),
                    "reference_date": "2026-11-30",
                },
            )
            assert ok.status_code == 202
            assert ok.json() == {"collection_id": str(cid), "state": "queued"}
    finally:
        app.dependency_overrides.pop(get_nfp_rpa_repository, None)


def test_automatic_fallback_eligibility_respects_attempt_threshold_and_error_type() -> (
    None
):
    from app.nfp_rpa_fallback import NfpRpaFallbackConfig, is_fallback_eligible

    cfg = NfpRpaFallbackConfig.from_environment(
        {
            "NFP_RPA_FALLBACK_ENABLED": "true",
            "NFP_RPA_FALLBACK_AFTER_ATTEMPTS": "3",
            "NFP_RPA_COMMAND": "node integrations/nfp-rpa/src/export.cjs --all",
        }
    )
    assert is_fallback_eligible("nfp_network", 2, cfg) is False
    assert is_fallback_eligible("nfp_network", 3, cfg) is True
    assert is_fallback_eligible("nfp_timeout", 3, cfg) is True
    assert is_fallback_eligible("nfp_upstream", 3, cfg) is True
    assert is_fallback_eligible("nfp_rate_limited", 3, cfg) is True
    assert is_fallback_eligible("nfp_units_incomplete", 3, cfg) is False
    assert (
        is_fallback_eligible(
            "nfp_units_incomplete", 3, cfg, unit_error_codes=("nfp_timeout",)
        )
        is True
    )
    assert (
        is_fallback_eligible(
            "nfp_units_incomplete", 3, cfg, unit_error_codes=("nfp_response_contract",)
        )
        is False
    )
    assert is_fallback_eligible("nfp_credentials", 3, cfg) is True
    assert is_fallback_eligible("nfp_delegation_revoked", 5, cfg) is False
    assert is_fallback_eligible("nfp_contract_version", 5, cfg) is False

    disabled = NfpRpaFallbackConfig.from_environment(
        {"NFP_RPA_FALLBACK_ENABLED": "false"}
    )
    assert is_fallback_eligible("nfp_network", 10, disabled) is False
