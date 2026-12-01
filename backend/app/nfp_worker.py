"""Persistent N-FP collector. One global advisory lock serializes network I/O.

Run as a supervised process: python -m app.nfp_worker. --once drains one job.
No background task attached to a web request; unfinished jobs survive restart.
"""

from __future__ import annotations

# SQL blocks retain aligned statements for review.
# ruff: noqa: E501
import argparse
import asyncio
import logging
import os
import random
import signal
import time
from datetime import UTC, datetime

from psycopg.types.json import Jsonb

from app.business_rules import RULE_CATALOG
from app.execution import PIPELINE_VERSION
from app.imports import storage_root
from app.nfp_client import NfpClient, NfpConfig
from app.nfp_contract import (
    VERSION,
    NfpError,
    canonical,
    discover_organizations,
    plan_filters,
    reconcile,
    validate_response,
)
from app.nfp_repository import NfpRepository
from app.nfp_rpa_contract import RPA_ADAPTER
from app.nfp_rpa_fallback import (
    NfpRpaFallbackConfig,
    maybe_run_automatic_fallback,
    run_rpa_command,
)
from app.nfp_rpa_repository import NfpRpaRepository
from app.nfp_storage import read_artifact, write_artifact
from app.nfp_sync import SyncRepository
from app.observability.telemetry import (
    bind_correlation_id,
    configure_logging,
    reset_correlation_id,
    safe_log,
)


async def _request(repo, collection, client, operation, payload=None, unit=None):
    config = client.config
    used = unit["budget_used"] if unit else collection["discovery_budget_used"]
    while used < config.attempts:
        used += 1
        with repo.connect() as c:
            if unit:
                c.execute(
                    """UPDATE synergia.nfp_collection_units
                    SET attempts=attempts+1,budget_used=budget_used+1
                    WHERE collection_id=%s AND external_organization=%s AND day=%s""",
                    (collection["id"], unit["external_organization"], unit["day"]),
                )
            else:
                c.execute(
                    "UPDATE synergia.nfp_collections SET discovery_attempts=discovery_attempts+1,discovery_budget_used=discovery_budget_used+1 WHERE id=%s",
                    (collection["id"],),
                )
            repo.event(c, collection, "query_started", attempt_number=used)
        try:
            return await client.request(operation, payload)
        except NfpError as exc:
            with repo.connect() as c:
                repo.event(
                    c,
                    collection,
                    "query_failed",
                    error_code=exc.code,
                    attempt_number=used,
                )
            safe_log(
                logging.WARNING, "nfp.query.failed", error_code=exc.code, attempt=used
            )
            if not exc.retryable or used >= config.attempts:
                raise
            if exc.retry_after > config.retry_limit:
                raise NfpError("nfp_retry_after_exceeded") from None
            delay = max(
                exc.retry_after,
                min(config.retry_limit, 2 ** (used - 1) + random.random()),
            )
            with repo.connect() as c:
                repo.event(c, collection, "query_retry", attempt_number=used)
            await asyncio.sleep(delay)
    raise NfpError("nfp_attempts_exhausted")


def _copy_replay(repo, collection):
    with repo.connect() as c:
        parent = c.execute(
            "SELECT * FROM synergia.nfp_collections WHERE id=%s",
            (collection["replay_of"],),
        ).fetchone()
        if parent is None or parent["organization_id"] != collection["organization_id"]:
            raise NfpError("nfp_artifact_integrity")
        c.execute(
            "UPDATE synergia.nfp_collections SET organizations=%s,discovery_sha256=%s WHERE id=%s",
            (
                Jsonb(parent["organizations"]),
                parent["discovery_sha256"],
                collection["id"],
            ),
        )
        c.execute(
            """INSERT INTO synergia.nfp_collection_units
            (collection_id,external_organization,day,state,attempts,budget_used,
             row_count,query_fingerprint,source_sha256,artifact_sha256,artifact_key,
             size_bytes,plan_version,metadata)
            SELECT %s,external_organization,day,state,0,0,row_count,
                   query_fingerprint,source_sha256,artifact_sha256,artifact_key,
                   size_bytes,plan_version,metadata
            FROM synergia.nfp_collection_units WHERE collection_id=%s
            ON CONFLICT DO NOTHING""",
            (collection["id"], parent["id"]),
        )
        repo.event(c, collection, "replay_started")


async def _collect(repo, collection, config, root, transport):
    if collection["replay_of"]:
        _copy_replay(repo, collection)
        return
    async with NfpClient(config, transport=transport) as client:
        if collection["organizations"] is None:
            response = await _request(repo, collection, client, "organizations")
            codes = discover_organizations(response.document)
            repo.discover(collection, codes, response.sha256)
        with repo.connect() as c:
            units = c.execute(
                "SELECT * FROM synergia.nfp_collection_units WHERE collection_id=%s ORDER BY external_organization,day",
                (collection["id"],),
            ).fetchall()
        total_bytes = sum(u["size_bytes"] or 0 for u in units)
        total_rows = sum(u["row_count"] or 0 for u in units)
        failed = False
        for unit in units:
            if unit["state"] == "done":
                continue
            if not SyncRepository(repo.database_url).allowed(
                collection, datetime.now(UTC)
            ):
                raise NfpError("nfp_delegation_revoked")
            start = time.monotonic()
            try:
                response = await _request(
                    repo,
                    collection,
                    client,
                    "plan",
                    plan_filters(unit["external_organization"], unit["day"]),
                    unit,
                )
                document = validate_response(
                    response.document, unit["external_organization"], unit["day"]
                )
                size = len(canonical(document))
                total_bytes += size
                total_rows += len(document["rows"])
                if (
                    total_bytes > config.collection_bytes
                    or total_rows > config.collection_rows
                ):
                    raise NfpError("nfp_collection_limit")
                key, sha = write_artifact(
                    root, document, prefix=f"accepted/N-FP/{collection['id']}"
                )
                with repo.connect() as c:
                    c.execute(
                        """UPDATE synergia.nfp_collection_units SET state='done',
                        row_count=%s,source_sha256=%s,artifact_sha256=%s,artifact_key=%s,
                        size_bytes=%s,plan_version=%s,metadata=%s,error_code=NULL,
                        duration_ms=duration_ms+%s,updated_at=clock_timestamp()
                        WHERE collection_id=%s AND external_organization=%s AND day=%s""",
                        (
                            len(document["rows"]),
                            response.sha256,
                            sha,
                            key,
                            size,
                            document["loadVerInfo"]["lastPlanVer"],
                            Jsonb(
                                {
                                    "loadVerInfo": document["loadVerInfo"],
                                    "filters": document["filters"],
                                }
                            ),
                            int((time.monotonic() - start) * 1000),
                            collection["id"],
                            unit["external_organization"],
                            unit["day"],
                        ),
                    )
                    repo.event(
                        c,
                        collection,
                        "unit_completed",
                        record_count=len(document["rows"]),
                        duration_ms=int((time.monotonic() - start) * 1000),
                    )
            except NfpError as exc:
                failed = True
                with repo.connect() as c:
                    c.execute(
                        """UPDATE synergia.nfp_collection_units SET state='failed',
                        error_code=%s,duration_ms=duration_ms+%s,updated_at=clock_timestamp()
                        WHERE collection_id=%s AND external_organization=%s AND day=%s""",
                        (
                            exc.code,
                            int((time.monotonic() - start) * 1000),
                            collection["id"],
                            unit["external_organization"],
                            unit["day"],
                        ),
                    )
                if exc.code in {"nfp_credentials", "nfp_collection_limit"}:
                    raise
        if failed:
            raise NfpError("nfp_units_incomplete")


async def run_once(
    repo: NfpRepository,
    config: NfpConfig,
    root,
    *,
    transport=None,
    rpa_config: NfpRpaFallbackConfig | None = None,
    rpa_runner=run_rpa_command,
):
    rpa_cfg = (
        rpa_config
        if rpa_config is not None
        else NfpRpaFallbackConfig.from_environment(os.environ)
    )
    if not config.enabled and not rpa_cfg.enabled:
        return None
    # Session lock is retained on a separate autocommit connection, not a long
    # transaction. Process death closes it; another worker resumes persisted state.
    with repo.connect(autocommit=True) as lock:
        if not lock.execute(
            "SELECT pg_try_advisory_lock(234,1) AS acquired"
        ).fetchone()["acquired"]:
            return None
        try:
            with repo.connect() as c:
                if config.enabled and rpa_cfg.enabled:
                    executor_filter = ""
                elif rpa_cfg.enabled:
                    executor_filter = "AND executor = 'nfp-rpa:fallback'"
                else:
                    executor_filter = "AND executor <> 'nfp-rpa:fallback'"
                collection = c.execute(
                    f"""SELECT * FROM synergia.nfp_collections
                    WHERE state IN ('queued','collecting','processing')
                    {executor_filter}
                    ORDER BY created_at,id LIMIT 1 FOR UPDATE SKIP LOCKED"""
                ).fetchone()
                if collection is None:
                    return None
                c.execute(
                    "UPDATE synergia.nfp_collections SET state='collecting',updated_at=clock_timestamp() WHERE id=%s",
                    (collection["id"],),
                )
                repo.event(c, collection, "started")
            token = bind_correlation_id(collection["correlation_id"])
            try:
                if collection.get("executor") == "nfp-rpa:fallback":
                    if (
                        collection["adapter_version"] != RPA_ADAPTER
                        or collection["pipeline_version"] != PIPELINE_VERSION
                        or collection["rule_catalog_version"] != RULE_CATALOG["version"]
                    ):
                        raise NfpError("nfp_contract_version")
                    rpa_repo = NfpRpaRepository(repo.database_url)
                    # Revalidate live authorization before running the RPA executor.
                    rpa_repo.revalidate_collection_actor(collection)
                    batch = rpa_runner(rpa_cfg)
                    rpa_repo.complete_queued(
                        collection=collection,
                        batch=batch,
                        storage_root=root,
                    )
                    return collection["id"]
                if (
                    collection["contract_version"] != VERSION
                    or collection["adapter_version"] != VERSION
                    or collection["pipeline_version"] != PIPELINE_VERSION
                    or collection["rule_catalog_version"] != RULE_CATALOG["version"]
                ):
                    raise NfpError("nfp_contract_version")
                if not SyncRepository(repo.database_url).allowed(
                    collection, datetime.now(UTC)
                ):
                    raise NfpError("nfp_delegation_revoked")
                await _collect(repo, collection, config, root, transport)
                with repo.connect() as c:
                    units = c.execute(
                        "SELECT * FROM synergia.nfp_collection_units WHERE collection_id=%s ORDER BY external_organization,day",
                        (collection["id"],),
                    ).fetchall()
                if not units or any(u["state"] != "done" for u in units):
                    raise NfpError("nfp_units_incomplete")
                documents = []
                for unit in units:
                    document = read_artifact(
                        root,
                        unit["artifact_key"],
                        unit["artifact_sha256"],
                        config.max_bytes,
                    )
                    if document.pop("contract_version", None) != VERSION:
                        raise NfpError("nfp_contract_version")
                    document = validate_response(
                        document, unit["external_organization"], unit["day"]
                    )
                    documents.append(
                        (unit["external_organization"], unit["artifact_key"], document)
                    )
                result = reconcile(documents)
                if not SyncRepository(repo.database_url).allowed(
                    collection, datetime.now(UTC)
                ):
                    raise NfpError("nfp_delegation_revoked")
                with repo.connect() as c:
                    c.execute(
                        "UPDATE synergia.nfp_collections SET state='processing',updated_at=clock_timestamp() WHERE id=%s",
                        (collection["id"],),
                    )
                repo.publish(collection, result, root)
            except NfpError as exc:
                repo.set_incomplete(collection, exc.code)
                if collection.get("executor") != "nfp-rpa:fallback":
                    maybe_run_automatic_fallback(
                        repo,
                        collection,
                        exc.code,
                        root,
                        runner=rpa_runner,
                        config=rpa_cfg,
                    )
            except Exception as exc:
                repo.set_incomplete(collection, "nfp_processing_failed")
                safe_log(
                    logging.ERROR,
                    "nfp.processing.failed",
                    error_code="nfp_processing_failed",
                    exception_type=type(exc).__name__,
                )
            finally:
                reset_correlation_id(token)
            return collection["id"]
        finally:
            lock.execute("SELECT pg_advisory_unlock(234,1)")


def resolve_worker_configs(env) -> tuple[NfpConfig, NfpRpaFallbackConfig]:
    rpa_config = NfpRpaFallbackConfig.from_environment(env)
    try:
        api_config = NfpConfig.from_environment(env)
    except NfpError:
        if not rpa_config.enabled:
            raise
        safe_log(logging.WARNING, "nfp.worker.api_config_invalid_rpa_only")
        api_config = NfpConfig(enabled=False)
    return api_config, rpa_config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    configure_logging()
    config, rpa_config = resolve_worker_configs(os.environ)
    if not config.enabled and not rpa_config.enabled:
        safe_log(logging.INFO, "nfp.worker.disabled")
        return
    repo = NfpRepository(os.environ["DATABASE_URL"])
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    async def serve():
        while not stopping:
            if not args.once and config.enabled:
                SyncRepository(repo.database_url).tick()
            await run_once(repo, config, storage_root(), rpa_config=rpa_config)
            if args.once:
                return
            await asyncio.sleep(2)

    asyncio.run(serve())


if __name__ == "__main__":
    main()
