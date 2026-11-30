"""PostgreSQL + real JWT integration tests for workorder data_coverage (#197)."""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from app.auth.config import AuthConfig
from app.auth.security import TokenCodec
from app.consolidation import QUANTITY_FIELDS, SOURCE_ORDER
from app.execution import PIPELINE_VERSION
from app.main import create_app
from app.persistence import PostgresProcessingRepository
from app.processing import process_normalized_records
from tests.test_workorder_snapshots_persistence import INSTANT

pytest_plugins = ("tests.test_workorder_snapshots_persistence",)
pytestmark = [
    pytest.mark.integration,
    pytest.mark.security,
    pytest.mark.real_authorization,
]


def _seed_workorder(
    url: str,
    *,
    organization_id,
    workorder_number: str,
    execution_id: str,
    started_at,
    quantities: dict[str, int | None],
    provenance_sources: tuple[str, ...] = (),
    provenance_entries: tuple[tuple[str, str], ...] | None = None,
    pipeline_version: str = PIPELINE_VERSION,
    partially_released: bool | None = None,
) -> int:
    with psycopg.connect(url) as connection:
        connection.execute(
            """INSERT INTO synergia.executions
            (id, organization_id, status, source, pipeline_version,
             started_at, finished_at)
            VALUES (%s, %s, 'completed', 'N-FP', %s, %s, %s)""",
            (
                execution_id,
                organization_id,
                pipeline_version,
                started_at,
                started_at + timedelta(minutes=1),
            ),
        )
        source_file_id = connection.execute(
            """INSERT INTO synergia.source_files
            (execution_id, file_name, content_hash, source, size_bytes, storage_key)
            VALUES (%s, %s, %s, 'N-FP', 10, %s) RETURNING id""",
            (
                execution_id,
                f"{execution_id}.csv",
                uuid4().hex * 2,
                f"synthetic/197/{execution_id}.csv",
            ),
        ).fetchone()[0]
        wo_id = connection.execute(
            """INSERT INTO synergia.workorders
            (workorder_number, execution_id, source_file_id, processing_status,
             planned_quantity, produced_quantity, received_quantity,
             released_quantity, pending_quantity, retained_quantity,
             partially_released, updated_at)
            VALUES (%s, %s, %s, 'consolidated', %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id""",
            (
                workorder_number,
                execution_id,
                source_file_id,
                quantities["planned_quantity"],
                quantities["produced_quantity"],
                quantities["received_quantity"],
                quantities["released_quantity"],
                quantities["pending_quantity"],
                quantities["retained_quantity"],
                partially_released,
                started_at + timedelta(minutes=1),
            ),
        ).fetchone()[0]
        if provenance_entries is None:
            entries: list[tuple[str, str]] = [
                ("workorder_number", source) for source in provenance_sources
            ]
            if provenance_sources:
                primary = provenance_sources[0]
                for field in QUANTITY_FIELDS:
                    if quantities.get(field) is not None:
                        entries.append((field, primary))
        else:
            entries = list(provenance_entries)
        for idx, (field_name, source) in enumerate(entries, 1):
            observed = (
                workorder_number
                if field_name == "workorder_number"
                else quantities.get(field_name)
            )
            connection.execute(
                """INSERT INTO synergia.consolidated_field_provenance
                (execution_id, workorder_id, source_file_id, field_name,
                 source, sheet_name, row_number, observed_value)
                VALUES (%s, %s, %s, %s, %s, 'sheet1', %s, %s)""",
                (
                    execution_id,
                    wo_id,
                    source_file_id,
                    field_name,
                    source,
                    idx,
                    Jsonb(observed),
                ),
            )
    return wo_id


@pytest.fixture
def api(dataset, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", dataset.url)
    monkeypatch.setenv("SYNERGIA_ENV", "test")
    monkeypatch.setenv(
        "AUTH_JWT_SIGNING_KEY", "synthetic-197-signing-key-at-least-32-bytes"
    )
    monkeypatch.setenv("AUTH_JWT_ISSUER", "synergia-197-test")
    monkeypatch.setenv("AUTH_JWT_AUDIENCE", "synergia-197-api")
    codec = TokenCodec(AuthConfig.from_env())

    def headers(organizations, permission="business.read"):
        user, session = uuid4(), uuid4()
        with psycopg.connect(dataset.url) as connection:
            connection.execute(
                "INSERT INTO synergia.identity_users (id,status,display_name) "
                "VALUES (%s,'active','Synthetic 197')",
                (user,),
            )
            connection.execute(
                """INSERT INTO synergia.identity_sessions
                (id,user_id,status,idle_expires_at,absolute_expires_at,authentication_method)
                VALUES (%s,%s,'active',now()+interval '1 hour',
                        now()+interval '2 hours','synthetic')""",
                (session, user),
            )
            for organization in organizations:
                connection.execute(
                    """INSERT INTO synergia.user_permission_assignments
                    (user_id,permission_id,organization_id)
                    SELECT %s,id,%s FROM synergia.permissions
                    WHERE normalized_key=%s""",
                    (user, organization, permission),
                )
        return {"Authorization": f"Bearer {codec.issue_access(user, session)[0]}"}

    with TestClient(create_app()) as client:
        yield client, headers


def test_workorder_data_coverage_scenarios_and_org_isolation(dataset, api):
    client, headers = api
    org_a = dataset.org_a
    org_b = dataset.org_b
    auth_a = headers([org_a])
    auth_b = headers([org_b])

    # 1. Complete with real zero values
    _seed_workorder(
        dataset.url,
        organization_id=org_a,
        workorder_number="WO-197-COMPLETE",
        execution_id="exec-197-complete",
        started_at=INSTANT + timedelta(days=10),
        quantities={
            "planned_quantity": 10,
            "produced_quantity": 10,
            "received_quantity": 10,
            "released_quantity": 10,
            "pending_quantity": 0,
            "retained_quantity": 0,
        },
        provenance_sources=SOURCE_ORDER,
        partially_released=False,
    )
    # 2. Partial (2 of 6 quantities, only N-FP and OWM in provenance)
    _seed_workorder(
        dataset.url,
        organization_id=org_a,
        workorder_number="WO-197-PARTIAL",
        execution_id="exec-197-partial",
        started_at=INSTANT + timedelta(days=11),
        quantities={
            "planned_quantity": 20,
            "produced_quantity": None,
            "received_quantity": 15,
            "released_quantity": None,
            "pending_quantity": None,
            "retained_quantity": None,
        },
        provenance_sources=("N-FP", "OWM"),
        partially_released=None,
    )
    # 3. All sources present, one quantity field NULL
    _seed_workorder(
        dataset.url,
        organization_id=org_a,
        workorder_number="WO-197-NULL-FIELD",
        execution_id="exec-197-null-field",
        started_at=INSTANT + timedelta(days=12),
        quantities={
            "planned_quantity": 10,
            "produced_quantity": 10,
            "received_quantity": 10,
            "released_quantity": 8,
            "pending_quantity": 2,
            "retained_quantity": None,
        },
        provenance_sources=SOURCE_ORDER,
        partially_released=True,
    )
    # 4. Legacy without provenance (must be unknown even when all quantities exist)
    _seed_workorder(
        dataset.url,
        organization_id=org_a,
        workorder_number="WO-197-LEGACY",
        execution_id="exec-197-legacy",
        started_at=INSTANT + timedelta(days=13),
        quantities={
            "planned_quantity": 5,
            "produced_quantity": 5,
            "received_quantity": 5,
            "released_quantity": 5,
            "pending_quantity": 0,
            "retained_quantity": 0,
        },
        provenance_sources=(),
        partially_released=False,
    )
    # 5. Historical vs current execution on the same Workorder
    _seed_workorder(
        dataset.url,
        organization_id=org_a,
        workorder_number="WO-197-HIST",
        execution_id="exec-197-hist-old",
        started_at=INSTANT + timedelta(days=14),
        quantities={
            "planned_quantity": 12,
            "produced_quantity": None,
            "received_quantity": None,
            "released_quantity": None,
            "pending_quantity": None,
            "retained_quantity": None,
        },
        provenance_sources=("N-FP",),
        partially_released=None,
    )
    _seed_workorder(
        dataset.url,
        organization_id=org_a,
        workorder_number="WO-197-HIST",
        execution_id="exec-197-hist-new",
        started_at=INSTANT + timedelta(days=15),
        quantities={
            "planned_quantity": 12,
            "produced_quantity": 12,
            "received_quantity": 12,
            "released_quantity": 12,
            "pending_quantity": 0,
            "retained_quantity": 0,
        },
        provenance_sources=SOURCE_ORDER,
        partially_released=False,
    )

    # Complete with zeros
    for path in (
        "/workorders/WO-197-COMPLETE",
        "/workorders/WO-197-COMPLETE/consolidated-result",
    ):
        resp = client.get(path, headers=auth_a)
        assert resp.status_code == 200
        body = resp.json()
        cov = body["data_coverage"]
        assert cov == {
            "status": "complete",
            "missing_sources": [],
            "quantity_fields_missing": [],
        }

    # Partial (2 of 6 quantities + 2 missing sources, processing_status preserved)
    resp = client.get(
        "/workorders/WO-197-PARTIAL/consolidated-result", headers=auth_a
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["workorder"]["processing_status"] == "consolidated"
    assert body["workorder"]["partially_released"] is None
    assert body["data_coverage"] == {
        "status": "partial",
        "missing_sources": ["GMES/OQC", "TMS"],
        "quantity_fields_missing": [
            "produced_quantity",
            "released_quantity",
            "pending_quantity",
            "retained_quantity",
        ],
    }
    assert body["workorder"]["data_coverage"] == body["data_coverage"]

    # All sources present, single missing field
    resp = client.get(
        "/workorders/WO-197-NULL-FIELD/consolidated-result", headers=auth_a
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["workorder"]["partially_released"] is True
    assert body["data_coverage"] == {
        "status": "partial",
        "missing_sources": [],
        "quantity_fields_missing": ["retained_quantity"],
    }

    # Legacy without provenance -> unknown (never promoted to complete)
    resp = client.get("/workorders/WO-197-LEGACY/consolidated-result", headers=auth_a)
    assert resp.status_code == 200
    assert resp.json()["data_coverage"] == {
        "status": "unknown",
        "missing_sources": [],
        "quantity_fields_missing": [],
    }

    # Historical execution preserves its own coverage and does not alter current
    hist_old = client.get(
        "/workorders/WO-197-HIST/consolidated-result?execution_id=exec-197-hist-old",
        headers=auth_a,
    )
    assert hist_old.status_code == 200
    assert hist_old.json()["data_coverage"] == {
        "status": "partial",
        "missing_sources": ["GMES/OQC", "OWM", "TMS"],
        "quantity_fields_missing": [
            "produced_quantity",
            "received_quantity",
            "released_quantity",
            "pending_quantity",
            "retained_quantity",
        ],
    }
    hist_cur = client.get(
        "/workorders/WO-197-HIST/consolidated-result", headers=auth_a
    )
    assert hist_cur.status_code == 200
    assert hist_cur.json()["data_coverage"]["status"] == "complete"

    # External organization isolation
    denied = client.get(
        "/workorders/WO-197-PARTIAL/consolidated-result", headers=auth_b
    )
    assert denied.status_code == 404

    # 7. Unknown execution contract version -> unknown even with all sources/quantities
    _seed_workorder(
        dataset.url,
        organization_id=org_a,
        workorder_number="WO-197-UNKNOWN-CONTRACT",
        execution_id="exec-197-unknown-contract",
        started_at=INSTANT + timedelta(hours=7),
        quantities={
            "planned_quantity": 10,
            "produced_quantity": 10,
            "received_quantity": 10,
            "released_quantity": 10,
            "pending_quantity": 0,
            "retained_quantity": 0,
        },
        provenance_sources=SOURCE_ORDER,
        pipeline_version="0.9.0",
        partially_released=False,
    )
    unknown_contract = client.get(
        "/workorders/WO-197-UNKNOWN-CONTRACT/consolidated-result", headers=auth_a
    )
    assert unknown_contract.status_code == 200
    assert unknown_contract.json()["data_coverage"] == {
        "status": "unknown",
        "missing_sources": [],
        "quantity_fields_missing": [],
    }

    # 8. Incomplete provenance (only one workorder_number row with non-null quantities)
    _seed_workorder(
        dataset.url,
        organization_id=org_a,
        workorder_number="WO-197-INCOMPLETE-PROV",
        execution_id="exec-197-incomplete-prov",
        started_at=INSTANT + timedelta(hours=8),
        quantities={
            "planned_quantity": 10,
            "produced_quantity": None,
            "received_quantity": 8,
            "released_quantity": None,
            "pending_quantity": None,
            "retained_quantity": None,
        },
        provenance_entries=(("workorder_number", "N-FP"),),
        partially_released=None,
    )
    incomplete_prov = client.get(
        "/workorders/WO-197-INCOMPLETE-PROV/consolidated-result", headers=auth_a
    )
    assert incomplete_prov.status_code == 200
    assert incomplete_prov.json()["data_coverage"] == {
        "status": "unknown",
        "missing_sources": [],
        "quantity_fields_missing": [
            "produced_quantity",
            "released_quantity",
            "pending_quantity",
            "retained_quantity",
        ],
    }

    # 9. Incomplete provenance (only one quantity row without workorder_number)
    _seed_workorder(
        dataset.url,
        organization_id=org_a,
        workorder_number="WO-197-NO-WO-PROV",
        execution_id="exec-197-no-wo-prov",
        started_at=INSTANT + timedelta(hours=9),
        quantities={
            "planned_quantity": 10,
            "produced_quantity": None,
            "received_quantity": None,
            "released_quantity": None,
            "pending_quantity": None,
            "retained_quantity": None,
        },
        provenance_entries=(("planned_quantity", "N-FP"),),
        partially_released=None,
    )
    no_wo_prov = client.get(
        "/workorders/WO-197-NO-WO-PROV", headers=auth_a
    )
    assert no_wo_prov.status_code == 200
    assert no_wo_prov.json()["data_coverage"] == {
        "status": "unknown",
        "missing_sources": [],
        "quantity_fields_missing": [
            "produced_quantity",
            "received_quantity",
            "released_quantity",
            "pending_quantity",
            "retained_quantity",
        ],
    }


def test_consolidation_persistence_query_recognizes_serial_linked_tms(dataset, api):
    """End-to-end regression: TMS linked only by serial_number yields complete."""
    client, headers = api
    org_a = dataset.org_a
    auth_a = headers([org_a])
    execution_id = "exec-197-serial-linked"
    started_at = INSTANT + timedelta(days=20)
    source_file_ids: dict[str, int] = {}

    with psycopg.connect(dataset.url) as connection:
        connection.execute(
            """INSERT INTO synergia.executions
            (id, organization_id, status, source, pipeline_version,
             started_at, finished_at)
            VALUES (%s, %s, 'completed', 'N-FP', %s, %s, %s)""",
            (
                execution_id,
                org_a,
                PIPELINE_VERSION,
                started_at,
                started_at + timedelta(minutes=1),
            ),
        )
        for source in SOURCE_ORDER:
            source_file_ids[source] = connection.execute(
                """INSERT INTO synergia.source_files
                (execution_id, file_name, content_hash, source, size_bytes, storage_key)
                VALUES (%s, %s, %s, %s, 10, %s) RETURNING id""",
                (
                    execution_id,
                    f"{execution_id}-{source.replace('/', '-')}.csv",
                    uuid4().hex * 2,
                    source,
                    f"synthetic/197/{execution_id}-{source.replace('/', '-')}.csv",
                ),
            ).fetchone()[0]

    records = [
        {
            "source": "N-FP",
            "execution_id": execution_id,
            "source_file_id": source_file_ids["N-FP"],
            "sheet": "NFP",
            "row": 2,
            "values": {
                "workorder_number": "WO-197-LINKED",
                "planned_quantity": 10,
                "serial_number": "SER-197-LINK",
            },
        },
        {
            "source": "GMES/OQC",
            "execution_id": execution_id,
            "source_file_id": source_file_ids["GMES/OQC"],
            "sheet": "OQC",
            "row": 2,
            "values": {
                "workorder_number": "WO-197-LINKED",
                "produced_quantity": 10,
                "serial_number": "SER-197-LINK",
            },
        },
        {
            "source": "OWM",
            "execution_id": execution_id,
            "source_file_id": source_file_ids["OWM"],
            "sheet": "OWM",
            "row": 2,
            "values": {
                "workorder_number": "WO-197-LINKED",
                "received_quantity": 10,
                "released_quantity": 10,
                "pending_quantity": 0,
                "retained_quantity": 0,
            },
        },
        {
            "source": "TMS",
            "execution_id": execution_id,
            "source_file_id": source_file_ids["TMS"],
            "sheet": "TMS",
            "row": 2,
            "values": {
                "serial_number": "SER-197-LINK",
                "container_number": "CONT-197",
            },
        },
    ]

    processing = process_normalized_records(
        records,
        execution_id=execution_id,
        classified_at="2026-10-05T12:00:00Z",
    )
    persisted = PostgresProcessingRepository(dataset.url).persist(
        execution_id, processing
    )
    assert persisted["confirmed_workorders"] == ["WO-197-LINKED"]
    assert persisted["failed_workorders"] == []

    for path in (
        f"/workorders/WO-197-LINKED?execution_id={execution_id}",
        f"/workorders/WO-197-LINKED/consolidated-result?execution_id={execution_id}",
    ):
        resp = client.get(path, headers=auth_a)
        assert resp.status_code == 200
        assert resp.json()["data_coverage"] == {
            "status": "complete",
            "missing_sources": [],
            "quantity_fields_missing": [],
        }
