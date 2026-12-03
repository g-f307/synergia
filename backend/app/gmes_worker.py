"""Background worker for GMES/OQC: RPA Total Decision (primary, 1st) + GMES API
(complementary, 2nd)."""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any
from uuid import UUID

from app.gmes_client import GmesApiClient, GmesApiConfig
from app.gmes_contract import GmesError
from app.gmes_reconciliation import reconcile_gmes_channels
from app.gmes_repository import MAX_RECOVERY_ATTEMPTS, GmesRepository
from app.gmes_rpa_runner import GmesRpaConfig, GmesRpaOutcome, run_gmes_rpa
from app.gmes_storage import read_gmes_artifact, write_gmes_artifact
from app.observability.telemetry import safe_log
from app.pipeline import read_source
from app.total_decision_spec import SOURCE as TOTAL_DECISION_SOURCE


def _resolve_api_window(
    from_date: date, to_date: date, rpa_manifest: dict[str, Any]
) -> tuple[date, date]:
    """Align complementary API query window to actual RPA period and prod date."""
    api_from = from_date
    api_to = to_date
    p_from = rpa_manifest.get("period_from")
    p_to = rpa_manifest.get("period_to")
    if isinstance(p_from, str) and len(p_from) >= 10:
        try:
            api_from = date.fromisoformat(p_from[:10])
        except ValueError:
            pass
    if isinstance(p_to, str) and len(p_to) >= 10:
        try:
            api_to = date.fromisoformat(p_to[:10])
        except ValueError:
            pass
    earliest_prod = rpa_manifest.get("earliest_prod_date")
    if isinstance(earliest_prod, str) and len(earliest_prod) >= 10:
        try:
            prod_d = date.fromisoformat(earliest_prod[:10])
            if prod_d < api_from and (api_from - prod_d).days <= 90:
                api_from = prod_d
        except ValueError:
            pass
    if api_to < api_from:
        api_to = api_from
    return api_from, api_to


_SAFE_ORG_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_BRACKET_ORG_RE = re.compile(r"^\[([A-Za-z0-9._-]+)\]")

_ALLOWED_PS_KEYS = frozenset(
    {
        "FLAG",
        "ORGANIZATION_ID",
        "ORG_ID",
        "ORGANIZATION_CODE",
        "ORG_CODE",
        "ORG_NAME",
        "SCHEDULE_GROUP_NAME",
        "WIP_LINE_CODE",
        "WORK_ORDER_ID",
        "WORK_ORDER_NAME",
        "WO_NAME",
        "MODEL_NAME",
        "SUFFIX_NAME",
        "WO_QTY",
        "FINISH_QTY",
        "COMPLETE_QTY",
        "WO_RESULT_QTY",
        "OQC_RSLT",
        "_ctx_org",
    }
)
_ALLOWED_PW_KEYS = frozenset(
    {
        "ORGANIZATION_ID",
        "ORG_ID",
        "ORGANIZATION_CODE",
        "ORG_CODE",
        "ORG_NAME",
        "SCHEDULE_GROUP_ABBR_NAME",
        "WIP_LINE_CODE",
        "WORK_ORDER_NAME",
        "WO_NAME",
        "PRODUCT_SPECIFICATION_ID",
        "PRODUCTION_PLAN_QTY",
        "PLAN_QTY",
        "FINISH_QTY",
        "OQC_OK_QTY",
        "OQC_HOLD_QTY",
        "OQC_NG_QTY",
        "OQC_REWORK_QTY",
        "WMS_TRANSFER_QTY",
        "ERP_TRANSFER_QTY",
        "_ctx_org",
    }
)


_ALLOWED_RPA_LOT_KEYS = frozenset(
    {
        "ORG_ID",
        "ORGANIZATION_ID",
        "ORG_CODE",
        "ORGANIZATION_CODE",
        "ORG_NAME",
        "external_organization",
        "WO_NAME",
        "WORK_ORDER_NAME",
        "workorder_number",
        "OQC_LOT_ID",
        "oqc_lot_id",
        "TOTAL_DECISION_RESULT",
        "total_decision_result",
        "HOLD_QTY",
        "hold_qty",
    }
)


def _minimize_api_rows(
    rows: list[dict[str, Any]], allowed_keys: frozenset[str]
) -> list[dict[str, Any]]:
    """Strip any non-allowlisted/restricted fields before persisting API rows."""
    return [{k: v for k, v in row.items() if k in allowed_keys} for row in rows]


def _parse_total_decision_xlsx_lots(xlsx_bytes: bytes) -> list[dict[str, Any]]:
    """Extract normalized lot dicts from a validated Total Decision XLSX."""
    import tempfile

    with tempfile.TemporaryDirectory(prefix="gmes-xlsx-sync-") as td:
        xlsx_path = Path(td) / "total-decision.xlsx"
        xlsx_path.write_bytes(xlsx_bytes)
        tables, _issues = read_source(xlsx_path, ".xlsx", TOTAL_DECISION_SOURCE)
        if not tables:
            return []
        _sheet_name, headers, rows_iter = tables[0]
        records: list[dict[str, Any]] = []
        for row in rows_iter:
            mapped = dict(zip(headers, row, strict=False))
            records.append(
                {
                    "workorder_number": mapped.get("J:WO Name"),
                    "oqc_lot_id": mapped.get("BE:OQC_LOT_ID"),
                    "total_decision_result": mapped.get("AK:Total Decision / Result"),
                    "hold_qty": mapped.get("AX:Hold Qty"),
                    "org_id": mapped.get("BM:ORG_ID"),
                }
            )
        return records


def _sync_rpa_lots_with_published_xlsx(
    xlsx_bytes: bytes,
    search_rows: list[dict[str, Any]],
    discovered_organizations: list[str],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Compare published XLSX lots against search_rows and align decisions."""
    try:
        xlsx_records = _parse_total_decision_xlsx_lots(xlsx_bytes)
    except Exception:
        return list(search_rows), {"verified": False}
    xlsx_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for rec in xlsx_records:
        wo = str(rec.get("workorder_number") or "").strip()
        lot_id = str(rec.get("oqc_lot_id") or "").strip()
        if wo or lot_id:
            xlsx_by_key[(wo, lot_id)] = rec

    search_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    effective: list[dict[str, Any]] = []
    decision_changes = 0
    hold_qty_changes = 0
    for row in search_rows:
        wo = str(
            row.get("WO_NAME")
            or row.get("WORK_ORDER_NAME")
            or row.get("workorder_number")
            or ""
        ).strip()
        lot_id = str(row.get("OQC_LOT_ID") or row.get("oqc_lot_id") or "").strip()
        key = (wo, lot_id)
        search_by_key[key] = row
        updated_row = dict(row)
        xlsx_rec = xlsx_by_key.get(key)
        if xlsx_rec is not None:
            xlsx_dec = xlsx_rec.get("total_decision_result")
            old_dec = (
                row["TOTAL_DECISION_RESULT"]
                if "TOTAL_DECISION_RESULT" in row
                and row["TOTAL_DECISION_RESULT"] is not None
                else row.get("total_decision_result")
            )
            if (
                str(xlsx_dec or "").strip().upper()
                != str(old_dec or "").strip().upper()
            ):
                decision_changes += 1
            updated_row["TOTAL_DECISION_RESULT"] = xlsx_dec
            updated_row["total_decision_result"] = xlsx_dec

            xlsx_hold = xlsx_rec.get("hold_qty")
            old_hold = (
                row["HOLD_QTY"]
                if "HOLD_QTY" in row and row["HOLD_QTY"] is not None
                else row.get("hold_qty")
            )
            if (None if xlsx_hold is None else str(xlsx_hold).strip()) != (
                None if old_hold is None else str(old_hold).strip()
            ):
                hold_qty_changes += 1
            updated_row["HOLD_QTY"] = xlsx_hold
            updated_row["hold_qty"] = xlsx_hold
        effective.append(updated_row)

    added_keys = [k for k in xlsx_by_key if k not in search_by_key]
    missing_keys = [k for k in search_by_key if k not in xlsx_by_key]
    # Incorporate newly arrived XLSX lots when org context is unambiguous.
    default_org = (
        discovered_organizations[0] if len(discovered_organizations) == 1 else None
    )
    added_incorporated = 0
    if search_by_key and any(k in xlsx_by_key for k in search_by_key) and default_org:
        for k in added_keys:
            rec = xlsx_by_key[k]
            effective.append(
                {
                    "ORG_CODE": default_org,
                    "WO_NAME": rec.get("workorder_number"),
                    "OQC_LOT_ID": rec.get("oqc_lot_id"),
                    "TOTAL_DECISION_RESULT": rec.get("total_decision_result"),
                    "total_decision_result": rec.get("total_decision_result"),
                    "HOLD_QTY": rec.get("hold_qty"),
                    "hold_qty": rec.get("hold_qty"),
                }
            )
            added_incorporated += 1

    consistency = {
        "verified": True,
        "xlsx_lot_count": len(xlsx_records),
        "search_lot_count": len(search_rows),
        "added_in_xlsx": len(added_keys),
        "added_incorporated": added_incorporated,
        "missing_in_xlsx": len(missing_keys),
        "decision_changes": decision_changes,
        "hold_qty_changes": hold_qty_changes,
    }
    return effective, consistency


def _extract_org_code(name: str | None, fallback: str) -> str:
    raw = (name or "").strip()
    if raw:
        m = _BRACKET_ORG_RE.match(raw)
        if m:
            return m.group(1)
        if _SAFE_ORG_RE.match(raw):
            return raw
    return fallback


_TOPOLOGY_LOCK = threading.Lock()
_TOPOLOGY_CACHE: dict[
    tuple[str, str], tuple[float, list[tuple[str, str, list[str]]], int]
] = {}
_TOPOLOGY_TTL_SECONDS = 3600.0


def _make_api_client(api_client_factory, api_config: GmesApiConfig, deadline: float):
    try:
        return api_client_factory(api_config, deadline=deadline)
    except TypeError:
        return api_client_factory(api_config)


def _probe_gmes_api_functional(
    api_config: GmesApiConfig,
    api_client_factory,
    *,
    probe_timeout_seconds: int | None = None,
) -> tuple[bool, list[dict[str, str]], str | None, int]:
    """Test GMES API with a real functional data request (not /health).

    Calls POST /api/v1/gmes/org-combo via discover_organizations() using a
    single fail-fast attempt and bounded timeout. If it returns non-empty
    organizations, the collection keeps the hybrid RPA + API flow; otherwise
    the worker degrades cleanly to RPA-only without waiting on API retries.
    """
    t0 = time.perf_counter()
    if probe_timeout_seconds is not None:
        timeout_sec = max(1, probe_timeout_seconds)
    else:
        raw_timeout = os.getenv("GMES_API_PROBE_TIMEOUT_SECONDS", "8").strip()
        try:
            timeout_sec = max(3, min(30, int(raw_timeout)))
        except ValueError:
            timeout_sec = 8
    probe_cfg = replace(
        api_config,
        connect_timeout=min(api_config.connect_timeout, min(5, timeout_sec)),
        read_timeout=min(api_config.read_timeout, timeout_sec),
        attempt_deadline=min(api_config.attempt_deadline, timeout_sec),
        attempts=1,
    )
    try:
        discovered = api_client_factory(probe_cfg).discover_organizations()
        if not discovered:
            raise GmesError("gmes_catalog_empty")
        return True, discovered, None, int((time.perf_counter() - t0) * 1000)
    except GmesError as exc:
        return False, [], exc.code, int((time.perf_counter() - t0) * 1000)
    except Exception:
        return False, [], "gmes_upstream", int((time.perf_counter() - t0) * 1000)


def _get_org_topology(
    *,
    oid: str,
    api_config: GmesApiConfig,
    api_client_factory,
    deadline: float,
) -> tuple[list[tuple[str, str, list[str]]], int]:
    """Return cached (topology, skipped_non_fa_groups) for one org."""
    cache_key = (api_config.base_url or "", oid)
    now = time.monotonic()
    with _TOPOLOGY_LOCK:
        cached = _TOPOLOGY_CACHE.get(cache_key)
        if cached is not None and cached[0] > now:
            return cached[1], cached[2]

    client = _make_api_client(api_client_factory, api_config, deadline)
    groups = client.discover_schedule_groups(oid)
    fa_groups = [g for g in groups if "FA" in (g.get("facility_code") or "").upper()]
    selected_groups = fa_groups or groups
    skipped_groups = max(0, len(groups) - len(selected_groups))
    topology: list[tuple[str, str, list[str]]] = []

    def _load_lines(grp: dict[str, Any]) -> tuple[str, str, list[str]]:
        gid = grp["schedule_group_id"]
        fac = grp["facility_code"]
        lines = _make_api_client(
            api_client_factory, api_config, deadline
        ).discover_wip_lines(gid)
        return gid, fac, [ln["wip_line_id"] for ln in lines]

    if len(selected_groups) <= 1:
        for grp in selected_groups:
            if time.perf_counter() >= deadline:
                raise GmesError("gmes_timeout")
            topology.append(_load_lines(grp))
    else:
        gpool = ThreadPoolExecutor(max_workers=min(4, len(selected_groups)))
        try:
            futs = [gpool.submit(_load_lines, grp) for grp in selected_groups]
            try:
                for fut in as_completed(
                    futs, timeout=max(0.05, deadline - time.perf_counter())
                ):
                    rem = deadline - time.perf_counter()
                    if rem <= 0:
                        raise GmesError("gmes_timeout")
                    topology.append(fut.result(timeout=rem))
            except TimeoutError:
                raise GmesError("gmes_timeout") from None
        finally:
            gpool.shutdown(wait=False, cancel_futures=True)

    if topology:
        with _TOPOLOGY_LOCK:
            _TOPOLOGY_CACHE[cache_key] = (
                time.monotonic() + _TOPOLOGY_TTL_SECONDS,
                topology,
                skipped_groups,
            )
    return topology, skipped_groups


def _fetch_org_complementary_api(
    *,
    oid: str,
    api_config: GmesApiConfig,
    api_client_factory,
    api_from: date,
    api_to: date,
    source_line_ids: set[str],
    deadline: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    ps_out: list[dict[str, Any]] = []
    pw_out: list[dict[str, Any]] = []
    if time.perf_counter() >= deadline:
        raise GmesError("gmes_timeout")
    topology, skipped_groups = _get_org_topology(
        oid=oid,
        api_config=api_config,
        api_client_factory=api_client_factory,
        deadline=deadline,
    )
    for gid, fac, all_line_ids in topology:
        if time.perf_counter() >= deadline:
            raise GmesError("gmes_timeout")
        line_ids = (
            [lid for lid in all_line_ids if lid in source_line_ids]
            if source_line_ids
            else all_line_ids
        )
        if not line_ids:
            continue
        if time.perf_counter() >= deadline:
            raise GmesError("gmes_timeout")
        ep_pool = ThreadPoolExecutor(max_workers=2)
        try:
            ps_fut = ep_pool.submit(
                _make_api_client(
                    api_client_factory, api_config, deadline
                ).fetch_production_status,
                org_id=oid,
                schedule_group_id=gid,
                facility_code=fac,
                wip_line_ids=line_ids,
                from_date=api_from,
                to_date=api_to,
            )
            pw_fut = ep_pool.submit(
                _make_api_client(
                    api_client_factory, api_config, deadline
                ).fetch_pom_workorder_results,
                wip_line_ids=line_ids,
                from_date=api_from,
                to_date=api_to,
            )
            rem = max(0.05, deadline - time.perf_counter())
            try:
                ps_out.extend(ps_fut.result(timeout=rem))
                rem2 = max(0.05, deadline - time.perf_counter())
                pw_out.extend(pw_fut.result(timeout=rem2))
            except TimeoutError:
                raise GmesError("gmes_timeout") from None
        finally:
            ep_pool.shutdown(wait=False, cancel_futures=True)
        if time.perf_counter() >= deadline:
            raise GmesError("gmes_timeout")
    return ps_out, pw_out, skipped_groups


class _LeaseHeartbeat:
    """Background lease renewer for long-running RPA/API collection steps."""

    def __init__(
        self,
        repo: GmesRepository,
        collection_id: UUID,
        worker_id: str | None,
        interval_seconds: float = 60.0,
    ) -> None:
        self._repo = repo
        self._col_id = collection_id
        self._worker_id = worker_id
        self._interval = interval_seconds
        self._stop = threading.Event()
        self.lost = threading.Event()
        self._thread: threading.Thread | None = None

    def __enter__(self) -> _LeaseHeartbeat:
        if self._worker_id is not None:
            self._thread = threading.Thread(
                target=self._run, daemon=True, name="gmes-lease-hb"
            )
            self._thread.start()
        return self

    def _run(self) -> None:
        assert self._worker_id is not None
        while not self._stop.wait(self._interval):
            try:
                if not self._repo.renew_lease(self._col_id, worker_id=self._worker_id):
                    self.lost.set()
                    break
            except Exception:
                self.lost.set()
                break

    def __exit__(self, *_exc: Any) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)


def process_gmes_collection(
    repo: GmesRepository,
    collection: dict[str, Any],
    *,
    storage_root: Path,
    rpa_config: GmesRpaConfig | None = None,
    api_config: GmesApiConfig | None = None,
    rpa_runner=run_gmes_rpa,
    api_client_factory=GmesApiClient,
) -> dict[str, Any]:
    """Execute one GMES/OQC collection: RPA first, then GMES API, then publish."""
    col_id = UUID(str(collection["id"]))
    worker_id = collection.get("claimed_by")
    from_date = (
        date.fromisoformat(collection["from_date"])
        if isinstance(collection["from_date"], str)
        else collection["from_date"]
    )
    to_date = (
        date.fromisoformat(collection["to_date"])
        if isinstance(collection["to_date"], str)
        else collection["to_date"]
    )
    r_cfg = rpa_config if rpa_config is not None else GmesRpaConfig.from_environment()
    a_cfg = api_config if api_config is not None else GmesApiConfig.from_environment()

    # Revalidate live delegation before running external channels.
    try:
        repo.revalidate_collection_actor(collection)
    except GmesError as exc:
        repo.update_collection_progress(
            col_id,
            state="incomplete",
            rpa_state="failed",
            api_state="skipped",
            error_code=exc.code,
            finished=True,
            expected_owner=worker_id,
        )
        return repo.get_collection(col_id)

    # Abort cleanly if cancelled before starting external work.
    if repo.is_collection_cancelled(col_id):
        return repo.get_collection(col_id)

    with _LeaseHeartbeat(repo, col_id, worker_id) as heartbeat:
        return _process_gmes_collection_body(
            repo,
            collection,
            col_id=col_id,
            worker_id=worker_id,
            from_date=from_date,
            to_date=to_date,
            r_cfg=r_cfg,
            a_cfg=a_cfg,
            storage_root=storage_root,
            rpa_runner=rpa_runner,
            api_client_factory=api_client_factory,
            heartbeat=heartbeat,
        )


def _process_gmes_collection_body(
    repo: GmesRepository,
    collection: dict[str, Any],
    *,
    col_id: UUID,
    worker_id: str | None,
    from_date: date,
    to_date: date,
    r_cfg: GmesRpaConfig,
    a_cfg: GmesApiConfig,
    storage_root: Path,
    rpa_runner,
    api_client_factory,
    heartbeat: _LeaseHeartbeat,
) -> dict[str, Any]:
    # --- STEP 0 (PRE-FLIGHT): Functional GMES API probe (real data, not /health) ---
    api_probe_ok: bool | None = None
    api_probe_error: str | None = None
    probed_orgs: list[dict[str, str]] = []
    if a_cfg.enabled:
        ok, probed_orgs, probe_err, probe_ms = _probe_gmes_api_functional(
            a_cfg, api_client_factory
        )
        api_probe_ok = ok
        api_probe_error = probe_err
        if ok:
            safe_log(
                logging.INFO,
                "gmes.api.probe_ok",
                collection_id=str(col_id),
                orgs_count=len(probed_orgs),
                duration_ms=probe_ms,
            )
        else:
            repo.record_unit(
                collection_id=col_id,
                channel="api",
                unit_key=f"api:probe:{from_date.isoformat()}..{to_date.isoformat()}",
                external_organization="ALL",
                from_date=from_date,
                to_date=to_date,
                state="failed",
                attempts=1,
                error_code=probe_err or "gmes_upstream",
                duration_ms=probe_ms,
                expected_owner=worker_id,
            )
            safe_log(
                logging.WARNING,
                "gmes.api.probe_failed",
                collection_id=str(col_id),
                error_code=probe_err or "gmes_upstream",
                duration_ms=probe_ms,
            )

    # --- STEP 1 (PRIMARY): RPA Total Decision (reuse done unit or run with budget) ---
    existing_units = repo.get_collection(col_id).get("units") or []
    existing_rpa = next((u for u in existing_units if u.get("channel") == "rpa"), None)
    t_rpa = time.perf_counter()
    rpa_attempts = 0
    rpa_outcome: GmesRpaOutcome | None = None
    last_rpa_exc: GmesError | None = None
    reused_rpa = False
    if (
        existing_rpa is not None
        and existing_rpa.get("state") == "done"
        and existing_rpa.get("artifact_key")
        and existing_rpa.get("artifact_sha256")
        and collection.get("rpa_manifest")
    ):
        try:
            reused_bytes = read_gmes_artifact(
                storage_root,
                existing_rpa["artifact_key"],
                existing_rpa["artifact_sha256"],
            )
            reused_rows: list[dict[str, Any]] = []
            unit_meta = existing_rpa.get("metadata") or {}
            if unit_meta.get("rpa_lots_key") and unit_meta.get("rpa_lots_sha256"):
                raw_lots = read_gmes_artifact(
                    storage_root,
                    unit_meta["rpa_lots_key"],
                    unit_meta["rpa_lots_sha256"],
                )
                parsed_lots = json.loads(raw_lots.decode("utf-8"))
                if isinstance(parsed_lots, list):
                    reused_rows = parsed_lots
            rpa_outcome = GmesRpaOutcome(
                manifest=dict(collection["rpa_manifest"]),
                xlsx_bytes=reused_bytes,
                search_rows=reused_rows,
                awaiting_authentication=False,
            )
            reused_rpa = True
        except GmesError:
            rpa_outcome = None
    elif (
        existing_rpa is not None
        and int(existing_rpa.get("attempts") or 0) >= MAX_RECOVERY_ATTEMPTS
    ):
        repo.update_collection_progress(
            col_id,
            state="incomplete",
            rpa_state="failed",
            api_state="skipped",
            error_code="gmes_resume_not_allowed",
            finished=True,
            expected_owner=worker_id,
        )
        return repo.get_collection(col_id)

    prior_rpa_attempts = int(existing_rpa.get("attempts") or 0) if existing_rpa else 0
    remaining_rpa_budget = max(0, MAX_RECOVERY_ATTEMPTS - prior_rpa_attempts)
    max_rpa_attempts = min(2, remaining_rpa_budget) if not reused_rpa else 0
    for attempt in range(1, max_rpa_attempts + 1):
        rpa_attempts = attempt
        if attempt > 1:
            if heartbeat.lost.is_set() or repo.is_collection_cancelled(col_id):
                return repo.get_collection(col_id)
            if worker_id is not None and not repo.renew_lease(
                col_id, worker_id=worker_id
            ):
                return repo.get_collection(col_id)
            time.sleep(2.0)
        try:
            rpa_outcome = rpa_runner(
                r_cfg, from_date=from_date, to_date=to_date, organization="ALL"
            )
            last_rpa_exc = None
            break
        except GmesError as exc:
            last_rpa_exc = exc
            if exc.code in {"gmes_rpa_failed", "gmes_rpa_timeout"} and (
                attempt < max_rpa_attempts
            ):
                safe_log(
                    logging.WARNING,
                    "gmes.rpa.retrying",
                    collection_id=str(col_id),
                    attempt=attempt,
                    error_code=exc.code,
                )
                continue
            break
        except Exception:
            repo.update_collection_progress(
                col_id,
                state="incomplete",
                rpa_state="failed",
                api_state="skipped",
                error_code="gmes_rpa_failed",
                finished=True,
                expected_owner=worker_id,
            )
            raise

    if last_rpa_exc is not None or rpa_outcome is None:
        exc = last_rpa_exc or GmesError("gmes_rpa_failed")
        dur_ms = int((time.perf_counter() - t_rpa) * 1000)
        repo.record_unit(
            collection_id=col_id,
            channel="rpa",
            unit_key=f"rpa:ALL:{from_date.isoformat()}..{to_date.isoformat()}",
            external_organization="ALL",
            from_date=from_date,
            to_date=to_date,
            state="failed",
            attempts=rpa_attempts,
            error_code=exc.code,
            duration_ms=dur_ms,
            expected_owner=worker_id,
        )
        repo.update_collection_progress(
            col_id,
            state="incomplete",
            rpa_state="failed",
            api_state="skipped",
            error_code=exc.code,
            finished=True,
            expected_owner=worker_id,
        )
        safe_log(
            logging.WARNING,
            "gmes.rpa.failed",
            collection_id=str(col_id),
            error_code=exc.code,
            attempts=rpa_attempts,
        )
        return repo.get_collection(col_id)

    dur_rpa_ms = int((time.perf_counter() - t_rpa) * 1000)
    # Check lease loss & cancellation BEFORE any state transition.
    if heartbeat.lost.is_set() or repo.is_collection_cancelled(col_id):
        return repo.get_collection(col_id)

    if rpa_outcome.awaiting_authentication or rpa_outcome.xlsx_bytes is None:
        repo.record_unit(
            collection_id=col_id,
            channel="rpa",
            unit_key=f"rpa:ALL:{from_date.isoformat()}..{to_date.isoformat()}",
            external_organization="ALL",
            from_date=from_date,
            to_date=to_date,
            state="awaiting_authentication",
            attempts=rpa_attempts,
            error_code="gmes_awaiting_authentication",
            duration_ms=dur_rpa_ms,
            metadata=rpa_outcome.manifest,
            expected_owner=worker_id,
        )
        repo.update_collection_progress(
            col_id,
            state="awaiting_authentication",
            rpa_state="awaiting_authentication",
            api_state="skipped",
            error_code="gmes_awaiting_authentication",
            rpa_manifest=rpa_outcome.manifest,
            expected_owner=worker_id,
        )
        return repo.get_collection(col_id)

    if not reused_rpa:
        art_key, art_sha, art_size = write_gmes_artifact(
            storage_root, col_id, "rpa", "total-decision.xlsx", rpa_outcome.xlsx_bytes
        )
        minimized_rpa_lots = _minimize_api_rows(
            rpa_outcome.search_rows, _ALLOWED_RPA_LOT_KEYS
        )
        lots_key, lots_sha, _lots_size = write_gmes_artifact(
            storage_root, col_id, "rpa", "rpa-lots.json", minimized_rpa_lots
        )
        if not repo.record_unit(
            collection_id=col_id,
            channel="rpa",
            unit_key=f"rpa:ALL:{from_date.isoformat()}..{to_date.isoformat()}",
            external_organization=str(
                rpa_outcome.manifest.get("organization") or "ALL"
            ),
            from_date=from_date,
            to_date=to_date,
            state="done",
            attempts=rpa_attempts,
            row_count=int(rpa_outcome.manifest.get("searched_rows") or 0),
            source_sha256=art_sha,
            artifact_sha256=art_sha,
            artifact_key=art_key,
            size_bytes=art_size,
            duration_ms=dur_rpa_ms,
            metadata={
                "discovered_organizations": rpa_outcome.manifest.get(
                    "discovered_organizations"
                )
                or [],
                "rpa_lots_key": lots_key,
                "rpa_lots_sha256": lots_sha,
            },
            expected_owner=worker_id,
        ):
            return repo.get_collection(col_id)
    next_state = (
        "collecting_api"
        if (a_cfg.enabled and api_probe_ok is True)
        else "reconciling"
    )
    if not repo.update_collection_progress(
        col_id,
        state=next_state,
        rpa_state="done",
        source_organizations=rpa_outcome.manifest.get("discovered_organizations") or [],
        rpa_manifest=rpa_outcome.manifest,
        expected_owner=worker_id,
    ):
        return repo.get_collection(col_id)
    if worker_id is not None and not repo.renew_lease(col_id, worker_id=worker_id):
        return repo.get_collection(col_id)

    # --- STEP 2 (COMPLEMENTARY): GMES API ---
    api_ps_rows: list[dict[str, Any]] = []
    api_pw_rows: list[dict[str, Any]] = []
    api_state = "disabled"
    api_orgs_expected = 0
    api_orgs_succeeded = 0
    api_orgs_failed = 0
    api_groups_skipped = 0
    org_id_to_code: dict[str, str] = {
        o["organization_id"]: _extract_org_code(
            o.get("organization_name"), o["organization_id"]
        )
        for o in probed_orgs
    }
    if a_cfg.enabled and api_probe_ok is False:
        api_state = "failed"
    elif a_cfg.enabled:
        t_api = time.perf_counter()
        api_budget = max(
            15.0, float(os.getenv("GMES_API_TOTAL_BUDGET_SECONDS", "120"))
        )
        deadline = t_api + api_budget
        api_from, api_to = _resolve_api_window(
            from_date, to_date, rpa_outcome.manifest or {}
        )
        try:
            target_org_ids = list(rpa_outcome.manifest.get("source_org_ids") or [])
            source_line_ids = {
                str(lid) for lid in (rpa_outcome.manifest.get("source_line_ids") or [])
            }
            if not target_org_ids:
                discovered = (
                    probed_orgs
                    or api_client_factory(a_cfg).discover_organizations()
                )
                target_org_ids = [o["organization_id"] for o in discovered]
                org_id_to_code.update(
                    {
                        o["organization_id"]: _extract_org_code(
                            o.get("organization_name"), o["organization_id"]
                        )
                        for o in discovered
                    }
                )
            for row in rpa_outcome.search_rows:
                rid = str(row.get("ORG_ID") or "").strip()
                rcode = str(
                    row.get("ORG_CODE")
                    or row.get("ORGANIZATION_CODE")
                    or row.get("ORG_NAME")
                    or ""
                ).strip()
                if rid and rcode:
                    org_id_to_code.setdefault(rid, rcode)

            api_orgs_expected = len(target_org_ids)
            max_workers = min(4, max(1, len(target_org_ids)))
            org_errors: dict[str, GmesError] = {}
            pool = ThreadPoolExecutor(max_workers=max_workers)
            try:
                futures = {
                    pool.submit(
                        _fetch_org_complementary_api,
                        oid=oid,
                        api_config=a_cfg,
                        api_client_factory=api_client_factory,
                        api_from=api_from,
                        api_to=api_to,
                        source_line_ids=source_line_ids,
                        deadline=deadline,
                    ): oid
                    for oid in target_org_ids
                }
                done_oids: set[str] = set()
                try:
                    for fut in as_completed(
                        futures, timeout=max(0.05, deadline - time.perf_counter())
                    ):
                        oid = futures[fut]
                        done_oids.add(oid)
                        if heartbeat.lost.is_set() or repo.is_collection_cancelled(
                            col_id
                        ):
                            return repo.get_collection(col_id)
                        org_label = org_id_to_code.get(oid, oid)
                        try:
                            ps_rows, pw_rows, skipped_grps = fut.result()
                            api_groups_skipped += skipped_grps
                            ps_rows = _minimize_api_rows(ps_rows, _ALLOWED_PS_KEYS)
                            pw_rows = _minimize_api_rows(pw_rows, _ALLOWED_PW_KEYS)
                            for r in ps_rows:
                                r.setdefault("_ctx_org", org_label)
                            for r in pw_rows:
                                r.setdefault("_ctx_org", org_label)
                            api_ps_rows.extend(ps_rows)
                            api_pw_rows.extend(pw_rows)
                            api_orgs_succeeded += 1
                            org_key, org_sha, org_size = write_gmes_artifact(
                                storage_root,
                                col_id,
                                "api",
                                f"gmes-api-{oid}.json",
                                {"prod_status": ps_rows, "pom_wo": pw_rows},
                            )
                            if not repo.record_unit(
                                collection_id=col_id,
                                channel="api",
                                unit_key=f"api:{oid}:{api_from.isoformat()}..{api_to.isoformat()}",
                                external_organization=org_label,
                                from_date=api_from,
                                to_date=api_to,
                                state="done",
                                attempts=1,
                                row_count=len(ps_rows) + len(pw_rows),
                                source_sha256=org_sha,
                                artifact_sha256=org_sha,
                                artifact_key=org_key,
                                size_bytes=org_size,
                                duration_ms=int((time.perf_counter() - t_api) * 1000),
                                expected_owner=worker_id,
                            ):
                                return repo.get_collection(col_id)
                        except GmesError as exc:
                            org_errors[oid] = exc
                            api_orgs_failed += 1
                            repo.record_unit(
                                collection_id=col_id,
                                channel="api",
                                unit_key=f"api:{oid}:{api_from.isoformat()}..{api_to.isoformat()}",
                                external_organization=org_label,
                                from_date=api_from,
                                to_date=api_to,
                                state="failed",
                                attempts=1,
                                error_code=exc.code,
                                duration_ms=int((time.perf_counter() - t_api) * 1000),
                                expected_owner=worker_id,
                            )
                            safe_log(
                                logging.WARNING,
                                "gmes.api.org_failed",
                                collection_id=str(col_id),
                                external_org=oid,
                                error_code=exc.code,
                            )
                except TimeoutError:
                    for oid in target_org_ids:
                        if oid in done_oids:
                            continue
                        org_label = org_id_to_code.get(oid, oid)
                        org_errors[oid] = GmesError("gmes_timeout")
                        api_orgs_failed += 1
                        repo.record_unit(
                            collection_id=col_id,
                            channel="api",
                            unit_key=f"api:{oid}:{api_from.isoformat()}..{api_to.isoformat()}",
                            external_organization=org_label,
                            from_date=api_from,
                            to_date=api_to,
                            state="failed",
                            attempts=1,
                            error_code="gmes_timeout",
                            duration_ms=int((time.perf_counter() - t_api) * 1000),
                            expected_owner=worker_id,
                        )
            finally:
                pool.shutdown(wait=False, cancel_futures=True)

            if org_errors:
                api_state = "failed"
            else:
                preview_rec = reconcile_gmes_channels(
                    rpa_lots=rpa_outcome.search_rows,
                    api_prod_status_rows=api_ps_rows,
                    api_pom_wo_rows=api_pw_rows,
                    rpa_available=True,
                    api_available=True,
                    org_id_to_code=org_id_to_code,
                )
                dedup_wo_count = int(
                    preview_rec.summary["api_coverage"]["total_api_workorders"]
                )
                api_key, api_sha, api_size = write_gmes_artifact(
                    storage_root,
                    col_id,
                    "api",
                    "gmes-api-complementary.json",
                    {"prod_status": api_ps_rows, "pom_wo": api_pw_rows},
                )
                if not repo.record_unit(
                    collection_id=col_id,
                    channel="api",
                    unit_key=f"api:complementary:{api_from.isoformat()}..{api_to.isoformat()}",
                    external_organization="ALL",
                    from_date=api_from,
                    to_date=api_to,
                    state="done",
                    attempts=1,
                    row_count=dedup_wo_count,
                    source_sha256=api_sha,
                    artifact_sha256=api_sha,
                    artifact_key=api_key,
                    size_bytes=api_size,
                    duration_ms=int((time.perf_counter() - t_api) * 1000),
                    expected_owner=worker_id,
                ):
                    return repo.get_collection(col_id)
                api_state = "done"
        except GmesError as exc:
            repo.record_unit(
                collection_id=col_id,
                channel="api",
                unit_key=f"api:complementary:{api_from.isoformat()}..{api_to.isoformat()}",
                external_organization="ALL",
                from_date=api_from,
                to_date=api_to,
                state="failed",
                attempts=1,
                error_code=exc.code,
                duration_ms=int((time.perf_counter() - t_api) * 1000),
                expected_owner=worker_id,
            )
            api_state = "failed"
            safe_log(
                logging.WARNING,
                "gmes.api.complementary_failed",
                collection_id=str(col_id),
                error_code=exc.code,
            )

    # --- STEP 3: RECONCILE & PUBLISH ---
    if heartbeat.lost.is_set():
        return repo.get_collection(col_id)
    if not repo.update_collection_progress(
        col_id, state="reconciling", api_state=api_state, expected_owner=worker_id
    ):
        return repo.get_collection(col_id)
    if worker_id is not None and not repo.renew_lease(col_id, worker_id=worker_id):
        return repo.get_collection(col_id)

    effective_rpa_lots, xlsx_consistency = _sync_rpa_lots_with_published_xlsx(
        rpa_outcome.xlsx_bytes,
        rpa_outcome.search_rows,
        list(rpa_outcome.manifest.get("discovered_organizations") or []),
    )
    reconciliation = reconcile_gmes_channels(
        rpa_lots=effective_rpa_lots,
        api_prod_status_rows=api_ps_rows,
        api_pom_wo_rows=api_pw_rows,
        rpa_available=True,
        api_available=(api_state == "done"),
        org_id_to_code=org_id_to_code,
    )
    reconciliation.summary["technical_coverage"]["xlsx_capture_consistency"] = (
        xlsx_consistency
    )
    reconciliation.summary["technical_coverage"]["api_probe_ok"] = api_probe_ok
    reconciliation.summary["technical_coverage"]["api_scope"] = (
        "rpa_scoped"
        if rpa_outcome.search_rows
        else ("catalog_fa_only" if api_groups_skipped > 0 else "catalog_full")
    )
    reconciliation.summary["technical_coverage"]["api_groups_skipped"] = (
        api_groups_skipped
    )
    if (
        isinstance(rpa_outcome.manifest, dict)
        and "xlsx_data_rows" in rpa_outcome.manifest
        and "searched_rows" in rpa_outcome.manifest
    ):
        reconciliation.summary["technical_coverage"]["xlsx_vs_search_delta"] = int(
            rpa_outcome.manifest["xlsx_data_rows"]
        ) - int(rpa_outcome.manifest["searched_rows"])
    if api_probe_error is not None:
        reconciliation.summary["technical_coverage"]["api_probe_error"] = (
            api_probe_error
        )
    reconciliation.summary["technical_coverage"]["api_orgs_expected"] = (
        api_orgs_expected
    )
    reconciliation.summary["technical_coverage"]["api_orgs_succeeded"] = (
        api_orgs_succeeded
    )
    reconciliation.summary["technical_coverage"]["api_orgs_failed"] = api_orgs_failed
    try:
        return repo.publish_collection(
            collection=collection,
            xlsx_bytes=rpa_outcome.xlsx_bytes,
            rpa_manifest=rpa_outcome.manifest,
            reconciliation=reconciliation,
            storage_root=storage_root,
            api_state=api_state,
            revalidate_actor=True,
            expected_owner=worker_id,
        )
    except GmesError as exc:
        if exc.code == "gmes_cancelled":
            return repo.get_collection(col_id)
        raise


def run_worker_once(
    database_url: str,
    storage_root: Path,
    *,
    rpa_config: GmesRpaConfig | None = None,
    api_config: GmesApiConfig | None = None,
) -> dict[str, Any] | None:
    repo = GmesRepository(database_url)
    repo.recover_expired_leases()
    try:
        repo.enqueue_due_synchronizations()
    except Exception as exc:
        safe_log(
            logging.ERROR,
            "gmes.worker.scheduler_error",
            error_type=type(exc).__name__,
        )
    queued = repo.claim_next_queued()
    if queued is None:
        return None
    return process_gmes_collection(
        repo,
        queued,
        storage_root=storage_root,
        rpa_config=rpa_config,
        api_config=api_config,
    )


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="GMES/OQC background worker")
    parser.add_argument("--once", action="store_true", help="Drain one job and exit")
    args = parser.parse_args()
    database_url = os.environ["DATABASE_URL"]
    storage_root = Path(os.environ.get("IMPORT_STORAGE_DIR", "data/imports"))
    poll_seconds = max(int(os.environ.get("GMES_WORKER_POLL_SECONDS", "5")), 1)
    safe_log(logging.INFO, "gmes.worker.started", poll_seconds=poll_seconds)
    if args.once:
        run_worker_once(database_url, storage_root)
        return
    while True:
        try:
            processed = run_worker_once(database_url, storage_root)
            if processed is None:
                time.sleep(poll_seconds)
        except KeyboardInterrupt:
            break
        except Exception as exc:
            safe_log(
                logging.ERROR, "gmes.worker.loop_error", error_type=type(exc).__name__
            )
            time.sleep(poll_seconds)


if __name__ == "__main__":
    main()
