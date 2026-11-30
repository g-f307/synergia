"""Durability, atomic publication and authorization on private PostgreSQL."""
# Fixture SQL is intentionally kept in complete statements.
# ruff: noqa: E501

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from uuid import uuid4

import httpx
import psycopg
import pytest
from psycopg.rows import dict_row

from app.authorization import ActorContext
from tests.test_nfp_client import config
from tests.test_nfp_contract import envelope, row

pytest_plugins = ("tests.test_workorder_snapshots_persistence",)
pytestmark = [pytest.mark.integration, pytest.mark.security]


@pytest.fixture
def nfp_dataset(isolated_database, tmp_path):
    from app.nfp_repository import NfpRepository

    org, other, user, session, correlation = [uuid4() for _ in range(5)]
    with psycopg.connect(isolated_database) as c:
        for id in (org, other):
            c.execute(
                "INSERT INTO synergia.iam_organizations (id,organization_code,display_name) VALUES (%s,%s,'Synthetic NFP')",
                (id, "syn-" + id.hex),
            )
        c.execute(
            "INSERT INTO synergia.identity_users (id,status,display_name) VALUES (%s,'active','Synthetic NFP')",
            (user,),
        )
        c.execute(
            "INSERT INTO synergia.identity_sessions (id,user_id,status,idle_expires_at,absolute_expires_at,authentication_method) VALUES (%s,%s,'active',now()+interval '1 hour',now()+interval '2 hours','synthetic')",
            (session, user),
        )
    actor = ActorContext(
        user,
        session,
        uuid4(),
        {
            "import.create": frozenset({org}),
            "import.read": frozenset({org}),
            "execution.reprocess": frozenset({org}),
        },
        correlation,
    )
    return NfpRepository(isolated_database), actor, org, other, tmp_path


def create(ds, *, key=None, **changes):
    repo, actor, org, _, _ = ds
    return repo.create(
        actor=actor,
        organization_id=org,
        from_date=date(2026, 6, 15),
        to_date=date(2026, 6, 15),
        idempotency_key=key or uuid4(),
        **changes,
    )


def run(ds, handler, **cfg):
    from app.nfp_worker import run_once

    return asyncio.run(
        run_once(ds[0], config(**cfg), ds[4], transport=httpx.MockTransport(handler))
    )


def handler(request):
    if request.method == "GET":
        return httpx.Response(
            200, json=[{"codeValue": "SYN-A"}, {"codeValue": "SYN-B"}]
        )
    payload = json.loads(request.content)
    return httpx.Response(
        200, json=envelope(payload["targetOrgId"], payload["fromDate"])
    )


def sql(ds, statement, params=()):
    with psycopg.connect(ds[0].database_url, row_factory=dict_row) as c:
        return c.execute(statement, params).fetchall()


def test_duplicate_requests_share_one_durable_collection_even_concurrently(nfp_dataset):
    key = uuid4()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: create(nfp_dataset, key=key), range(2)))
    assert results[0]["id"] == results[1]["id"]
    assert len(sql(nfp_dataset, "SELECT id FROM synergia.nfp_collections")) == 1


def test_key_reuse_with_different_scope_is_rejected(nfp_dataset):
    from app.nfp_contract import NfpError

    key = uuid4()
    create(nfp_dataset, key=key)
    repo, actor, org, _, _ = nfp_dataset
    with pytest.raises(NfpError, match="idempotency_conflict"):
        repo.create(
            actor=actor,
            organization_id=org,
            from_date=date(2026, 6, 16),
            to_date=date(2026, 6, 16),
            idempotency_key=key,
        )


def test_collects_every_discovered_organization_and_publishes_pipeline(nfp_dataset):
    collection = create(nfp_dataset)
    run(nfp_dataset, handler)
    result = nfp_dataset[0].get(
        collection["id"], nfp_dataset[1].scope_filter("import.read")
    )
    assert result["state"] == "completed"
    assert result["organizations"] == ["SYN-A", "SYN-B"]
    assert result["units_done"] == 2
    assert result["duplicates"] == 1
    assert result["accepted"] == 1
    quantities = sql(
        nfp_dataset,
        "SELECT planned_quantity,produced_quantity FROM synergia.workorders",
    )
    assert quantities == [{"planned_quantity": None, "produced_quantity": None}]
    buckets = sql(nfp_dataset, "SELECT quantity,plant FROM synergia.nfp_plan_buckets")
    assert str(buckets[0]["quantity"]) == "4.125000000000"
    assert buckets[0]["plant"] == "SYN-PLANT"
    assert len(sql(nfp_dataset, "SELECT * FROM synergia.organizations")) == 0
    assert len(sql(nfp_dataset, "SELECT * FROM synergia.iam_organizations")) == 2
    assert (
        sql(nfp_dataset, "SELECT count(*) AS n FROM synergia.graylog_deliveries")[0][
            "n"
        ]
        > 0
    )
    assert "DO-NOT-RETAIN" not in str(
        [p.read_text() for p in nfp_dataset[4].rglob("*.json")]
    )


def test_same_snapshot_new_collection_reuses_execution(nfp_dataset):
    first = create(nfp_dataset)
    run(nfp_dataset, handler)
    second = create(nfp_dataset)
    run(nfp_dataset, handler)
    a, b = [nfp_dataset[0].get(x["id"], None) for x in (first, second)]
    assert a["execution_id"] == b["execution_id"]
    assert len(sql(nfp_dataset, "SELECT id FROM synergia.executions")) == 1
    assert len(sql(nfp_dataset, "SELECT * FROM synergia.nfp_plan_buckets")) == 1


def test_failed_unit_cannot_publish_partial_operational_results(nfp_dataset):
    def fail(request):
        if (
            request.method == "POST"
            and json.loads(request.content)["targetOrgId"] == "SYN-B"
        ):
            return httpx.Response(403, text="PRIVATE")
        return handler(request)

    collection = create(nfp_dataset)
    run(nfp_dataset, fail)
    result = nfp_dataset[0].get(collection["id"], None)
    assert result["state"] == "incomplete"
    assert result["units_failed"] == 1
    assert result["execution_id"] is None
    assert sql(nfp_dataset, "SELECT * FROM synergia.workorders") == []


def test_resume_uses_frozen_organizations_and_only_missing_units(nfp_dataset):
    def fail(request):
        if (
            request.method == "POST"
            and json.loads(request.content)["targetOrgId"] == "SYN-B"
        ):
            return httpx.Response(403)
        return handler(request)

    collection = create(nfp_dataset)
    run(nfp_dataset, fail)
    nfp_dataset[0].resume(collection["id"], nfp_dataset[1])
    seen = []

    def resume(request):
        seen.append(request)
        assert request.method == "POST"
        assert json.loads(request.content)["targetOrgId"] == "SYN-B"
        return handler(request)

    run(nfp_dataset, resume)
    assert len(seen) == 1
    assert nfp_dataset[0].get(collection["id"], None)["state"] == "completed"


def test_unauthorized_destination_is_not_queried_or_written(nfp_dataset):
    from app.nfp_contract import NfpError

    repo, actor, _, other, _ = nfp_dataset
    with pytest.raises(NfpError, match="access_denied"):
        repo.create(
            actor=actor,
            organization_id=other,
            from_date=date(2026, 6, 15),
            to_date=date(2026, 6, 15),
            idempotency_key=uuid4(),
        )
    collection = create(nfp_dataset)
    assert repo.get(collection["id"], frozenset({other})) is None
    assert len(sql(nfp_dataset, "SELECT id FROM synergia.nfp_collections")) == 1


def test_credential_failure_stops_remaining_queries(nfp_dataset):
    seen = []

    def fail(request):
        seen.append(request.method)
        return handler(request) if request.method == "GET" else httpx.Response(401)

    collection = create(nfp_dataset)
    run(nfp_dataset, fail)
    assert seen == ["GET", "POST"]
    assert nfp_dataset[0].get(collection["id"], None)["state"] == "incomplete"


def test_nineteen_organizations_empty_units_are_complete_not_missing(nfp_dataset):
    def many(request):
        if request.method == "GET":
            return httpx.Response(
                200, json=[{"codeValue": f"SYN-{i:02d}"} for i in range(19)]
            )
        p = json.loads(request.content)
        return httpx.Response(
            200, json=envelope(p["targetOrgId"], p["fromDate"], rows=[])
        )

    collection = create(nfp_dataset)
    run(nfp_dataset, many)
    result = nfp_dataset[0].get(collection["id"], None)
    assert result["state"] == "completed"
    assert result["units_done"] == result["units_empty"] == 19
    assert result["accepted"] == 0


def test_replay_validates_stored_artifacts_without_network(nfp_dataset):
    first = create(nfp_dataset)
    run(nfp_dataset, handler)
    replay = nfp_dataset[0].replay(first["id"], nfp_dataset[1], uuid4())

    def never(request):
        pytest.fail("Replay must not contact N-FP")

    run(nfp_dataset, never)
    result = nfp_dataset[0].get(replay["id"], None)
    assert result["state"] == "completed"
    assert (
        result["execution_id"] == nfp_dataset[0].get(first["id"], None)["execution_id"]
    )


def test_changed_version_during_multi_day_collection_blocks_publication(nfp_dataset):
    repo, actor, org, _, _ = nfp_dataset
    c = repo.create(
        actor=actor,
        organization_id=org,
        from_date=date(2026, 6, 15),
        to_date=date(2026, 6, 16),
        idempotency_key=uuid4(),
    )

    def drift(request):
        if request.method == "GET":
            return httpx.Response(200, json=[{"codeValue": "SYN-A"}])
        p = json.loads(request.content)
        version = "SYN-V1" if p["fromDate"] == "2026-06-15" else "SYN-V2"
        return httpx.Response(
            200, json=envelope("SYN-A", p["fromDate"], version=version)
        )

    run(nfp_dataset, drift)
    result = repo.get(c["id"], None)
    assert result["state"] == "incomplete"
    assert result["error_code"] == "nfp_version_changed"
    assert result["execution_id"] is None


def test_another_worker_cannot_claim_while_collector_lock_is_held(nfp_dataset):
    create(nfp_dataset)
    with nfp_dataset[0].connect(autocommit=True) as lock:
        lock.execute("SELECT pg_advisory_lock(234,1)")
        assert run(nfp_dataset, handler) is None
        assert sql(nfp_dataset, "SELECT * FROM synergia.nfp_collection_units") == []


def test_process_restart_reuses_committed_units_without_rediscovery(nfp_dataset):
    collection = create(nfp_dataset)

    def interrupted(request):
        if (
            request.method == "POST"
            and json.loads(request.content)["targetOrgId"] == "SYN-B"
        ):
            raise asyncio.CancelledError()
        return handler(request)

    with pytest.raises(asyncio.CancelledError):
        run(nfp_dataset, interrupted)
    assert nfp_dataset[0].get(collection["id"], None)["state"] == "collecting"

    def restarted(request):
        assert request.method == "POST"
        assert json.loads(request.content)["targetOrgId"] == "SYN-B"
        return handler(request)

    run(nfp_dataset, restarted)
    assert nfp_dataset[0].get(collection["id"], None)["state"] == "completed"
    assert len(sql(nfp_dataset, "SELECT id FROM synergia.executions")) == 1


def test_tampered_artifact_blocks_replay_without_new_operational_rows(nfp_dataset):
    first = create(nfp_dataset)
    run(nfp_dataset, handler)
    replay = nfp_dataset[0].replay(first["id"], nfp_dataset[1], uuid4())
    artifact = sql(
        nfp_dataset,
        "SELECT artifact_key FROM synergia.nfp_collection_units WHERE collection_id=%s LIMIT 1",
        (first["id"],),
    )[0]
    # A controlled test writes a different canonical artifact at the expected key.
    path = nfp_dataset[4] / artifact["artifact_key"]
    path.write_bytes(b"{}")
    run(nfp_dataset, lambda request: pytest.fail("Replay cannot contact source"))
    result = nfp_dataset[0].get(replay["id"], None)
    assert result["state"] == "incomplete"
    assert result["error_code"] == "nfp_artifact_integrity"
    assert len(sql(nfp_dataset, "SELECT id FROM synergia.executions")) == 1


def test_new_source_version_creates_history_without_overwriting_prior_buckets(
    nfp_dataset,
):
    create(nfp_dataset)
    run(nfp_dataset, handler)

    def newer(request):
        if request.method == "GET":
            return handler(request)
        p = json.loads(request.content)
        return httpx.Response(
            200,
            json=envelope(
                p["targetOrgId"], p["fromDate"], version="SYN-V2", rows=[row(Qty=9)]
            ),
        )

    create(nfp_dataset)
    run(nfp_dataset, newer)
    assert len(sql(nfp_dataset, "SELECT id FROM synergia.executions")) == 2
    assert {
        str(x["quantity"])
        for x in sql(nfp_dataset, "SELECT quantity FROM synergia.nfp_plan_buckets")
    } == {"4.125000000000", "9.000000000000"}


def test_metrics_report_persisted_counts_without_source_values(
    nfp_dataset, monkeypatch
):
    from app.nfp_metrics import NfpCollector

    create(nfp_dataset)
    run(nfp_dataset, handler)
    monkeypatch.setenv("DATABASE_URL", nfp_dataset[0].database_url)
    samples = {
        (sample.name, tuple(sorted(sample.labels.items()))): sample.value
        for family in NfpCollector().collect()
        for sample in family.samples
    }
    assert samples[("synergia_nfp_collections", (("state", "completed"),))] == 1
    assert samples[("synergia_nfp_units", (("state", "done"),))] == 2
    assert samples[("synergia_nfp_records_total", (("result", "accepted"),))] == 1
    assert "SYN-PLANT" not in str(samples)


def test_nfp_audit_and_graylog_keep_only_numeric_operational_metadata(nfp_dataset):
    from datetime import UTC, datetime, timedelta

    from app.audit import AuditQuery, AuditRepository, sanitize_event

    create(nfp_dataset)
    run(nfp_dataset, handler)
    now = datetime.now(UTC)
    query = AuditQuery(
        organization_id=nfp_dataset[2],
        occurred_from=now - timedelta(minutes=1),
        occurred_to=now + timedelta(minutes=1),
        action="nfp.unit_completed",
    )
    rows, _ = AuditRepository(nfp_dataset[0].database_url).read(query, limit=20)
    event = rows[0]
    assert sanitize_event(event).metadata["record_count"] == 1
    snapshot = sql(
        nfp_dataset,
        "SELECT source_snapshot FROM synergia.graylog_deliveries WHERE event_key=%s",
        (event["id"],),
    )[0]["source_snapshot"]
    assert snapshot["metadata"]["record_count"] == 1
    assert "SYN-PLANT" not in str(snapshot)


def test_discovery_retry_budget_survives_repeated_worker_restarts(nfp_dataset):
    collection = create(nfp_dataset)

    def interrupted(request):
        raise asyncio.CancelledError()

    for _ in range(3):
        with pytest.raises(asyncio.CancelledError):
            run(nfp_dataset, interrupted)
    run(nfp_dataset, lambda request: pytest.fail("Discovery budget must be durable"))
    result = nfp_dataset[0].get(collection["id"], None)
    assert result["state"] == "incomplete"
    assert result["error_code"] == "nfp_attempts_exhausted"
    nfp_dataset[0].resume(collection["id"], nfp_dataset[1])
    run(nfp_dataset, handler)
    assert nfp_dataset[0].get(collection["id"], None)["state"] == "completed"


def test_backup_includes_response_needed_to_resume_an_incomplete_collection(
    nfp_dataset,
):
    from app.data_operations import (
        DataOperationConfig,
        _archive_member_name,
        _file_inventory,
        _source_path,
    )

    def fail(request):
        if (
            request.method == "POST"
            and json.loads(request.content)["targetOrgId"] == "SYN-B"
        ):
            return httpx.Response(403)
        return handler(request)

    collection = create(nfp_dataset)
    run(nfp_dataset, fail)
    key = sql(
        nfp_dataset,
        "SELECT artifact_key FROM synergia.nfp_collection_units WHERE collection_id=%s AND state='done'",
        (collection["id"],),
    )[0]["artifact_key"]
    config = DataOperationConfig(
        nfp_dataset[0].database_url,
        nfp_dataset[4],
        nfp_dataset[4] / "avatars",
        "synthetic-nfp-backup",
    )
    with psycopg.connect(nfp_dataset[0].database_url) as connection:
        entries = _file_inventory(connection, config)
    response = next(item for item in entries if item["relative_path"] == key)
    assert _source_path(config, response).is_file()
    assert _archive_member_name(response).startswith("imports/accepted/")


def test_reused_publication_a_b_a_restores_current_workorder_snapshot_without_mutating_history(
    nfp_dataset,
):
    from datetime import UTC, datetime

    from app.execution_filters import ExecutionQueryFilters
    from app.workorder_indicators import read_current_workorder_indicators
    from app.workorder_snapshots import workorder_snapshot_query

    def version_b(request):
        if request.method == "GET":
            return handler(request)
        p = json.loads(request.content)
        return httpx.Response(
            200,
            json=envelope(
                p["targetOrgId"], p["fromDate"], version="SYN-V2", rows=[row(Qty=9)]
            ),
        )

    c1 = create(nfp_dataset)
    run(nfp_dataset, handler)
    exec_a = nfp_dataset[0].get(c1["id"], None)["execution_id"]
    orig_a_updated = sql(
        nfp_dataset,
        "SELECT updated_at FROM synergia.workorders WHERE execution_id=%s",
        (exec_a,),
    )[0]["updated_at"]

    c2 = create(nfp_dataset)
    run(nfp_dataset, version_b)
    exec_b = nfp_dataset[0].get(c2["id"], None)["execution_id"]
    assert exec_b != exec_a
    between_b_and_a2 = datetime.now(UTC)

    c3 = create(nfp_dataset)
    run(nfp_dataset, handler)
    assert nfp_dataset[0].get(c3["id"], None)["execution_id"] == exec_a

    # History is immutable: still 2 executions and original snapshot timestamp intact.
    assert len(sql(nfp_dataset, "SELECT id FROM synergia.executions")) == 2
    assert (
        sql(
            nfp_dataset,
            "SELECT updated_at FROM synergia.workorders WHERE execution_id=%s",
            (exec_a,),
        )[0]["updated_at"]
        == orig_a_updated
    )

    scopes = frozenset({nfp_dataset[2]})
    with psycopg.connect(nfp_dataset[0].database_url, row_factory=psycopg.rows.dict_row) as conn:
        current_rows, current_total = workorder_snapshot_query(
            organization_scopes=scopes, view="current", workorder_number="000056"
        ).page(conn, page=1, page_size=10, sort="updated_desc")
        assert current_total == 1
        assert current_rows[0]["execution_id"] == exec_a

        history_rows, history_total = workorder_snapshot_query(
            organization_scopes=scopes, view="history", workorder_number="000056"
        ).page(conn, page=1, page_size=10, sort="updated_desc")
        assert history_total == 2
        assert {r["execution_id"] for r in history_rows} == {exec_a, exec_b}

        bounded_rows, _ = workorder_snapshot_query(
            organization_scopes=scopes,
            filters=ExecutionQueryFilters(date_to=between_b_and_a2),
            view="current",
            workorder_number="000056",
        ).page(conn, page=1, page_size=10, sort="updated_desc")
        assert bounded_rows[0]["execution_id"] == exec_b

        indicators = read_current_workorder_indicators(
            conn, organization_scopes=scopes
        )
        assert indicators.total == 1
