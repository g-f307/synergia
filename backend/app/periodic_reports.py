"""Read the current canonical projection once, then freeze a bounded period.

This is not temporal reconstruction: a current row outside the window is not
replaced by a historical version that happens to fit the requested dates.
"""

# SQL is kept in aligned clauses for review, as in reports.py.
# ruff: noqa: E501

from collections import Counter
from datetime import timedelta

from app.consolidation import derive_workorder_data_coverage
from app.errors import ApiError
from app.workorder_snapshots import workorder_snapshot_query

SCHEMA_VERSION = "periodic-report@1.0.0"
MAX_ROWS = 10000


def read_periodic_report(connection, definition, selection, occurrence):
    query = workorder_snapshot_query(
        organization_scopes=frozenset({definition.organization_id}), view="current"
    )
    start, end, reference = (
        occurrence[k] for k in ("period_start", "period_end", "scheduled_at")
    )
    # Filter AFTER the current winner is chosen: excluding a later publication
    # must not resurrect another historical snapshot of the same Workorder.
    clauses = [
        "e.started_at<=%s",
        "(e.finished_at IS NULL OR e.finished_at<=%s)",
        "w.updated_at<=%s",
        "NOT EXISTS(SELECT 1 FROM synergia.nfp_collections nc "
        "WHERE nc.execution_id=w.execution_id AND nc.organization_id=w.organization_id "
        "AND nc.state IN('completed','completed_with_errors') AND nc.finished_at>%s)",
    ]
    values = [reference, reference, reference, reference]
    filters = selection.filters
    if filters.workorder_number:
        clauses.append("w.workorder_number=%s")
        values.append(filters.workorder_number)
    if selection.report_type == "workorder_consolidated":
        clauses.extend(["w.updated_at >= %s", "w.updated_at < %s"])
        values.extend([start, end])
        if filters.state:
            clauses.append("w.processing_status=%s")
            values.append(filters.state)
        rows = connection.execute(
            query.cte
            + """
            SELECT w.*,e.pipeline_version,e.status AS execution_status,
              ARRAY(SELECT l.lot_number FROM synergia.lots l
                WHERE l.workorder_id=w.snapshot_id AND l.execution_id=w.execution_id
                AND l.updated_at<=%s ORDER BY l.lot_number) AS lots,
              (SELECT count(*) FROM synergia.serials s WHERE s.workorder_id=w.snapshot_id
                AND s.execution_id=w.execution_id AND s.updated_at<=%s) AS serial_count,
              (SELECT count(*) FROM synergia.pending_items p WHERE p.workorder_id=w.snapshot_id
                AND p.execution_id=w.execution_id AND p.updated_at<=%s AND p.status='open') AS open_pending_count
            FROM workorder_snapshots w JOIN synergia.executions e ON e.id=w.execution_id
            WHERE """
            + " AND ".join(clauses)
            + " ORDER BY w.workorder_number LIMIT %s",
            (*query.parameters, reference, reference, reference, *values, MAX_ROWS + 1),
        ).fetchall()
        data = {"kind": selection.report_type, "count": len(rows), "workorders": rows}
    else:
        clauses.extend(["q.updated_at >= %s", "q.updated_at < %s"])
        values.extend([start, end])
        for expression, value in (
            ("q.decision_state=%s", filters.state),
            ("l.lot_number=%s", filters.lot_number),
            ("p.priority=%s", filters.priority),
        ):
            if value:
                clauses.append(expression)
                values.append(value)
        # Pending items are related context, never a multiplier of OQC facts.
        rows = connection.execute(
            query.cte
            + """
            SELECT w.*,e.pipeline_version,e.status AS execution_status,
                   q.id AS decision_id,q.updated_at AS decision_updated_at,
                   q.decision_state,q.reason,l.lot_number,q.serial_id,
                   p.id AS pending_item_id,p.priority,p.priority_score,
                   p.reason AS pending_reason,p.status AS pending_status
            FROM workorder_snapshots w JOIN synergia.executions e ON e.id=w.execution_id
            JOIN LATERAL (
                SELECT DISTINCT ON (decision.lot_id,decision.serial_id) decision.*
                FROM synergia.oqc_decisions decision
                WHERE decision.workorder_id=w.snapshot_id AND decision.execution_id=w.execution_id
                ORDER BY decision.lot_id,decision.serial_id,decision.updated_at DESC,decision.id DESC
            ) q ON true
            LEFT JOIN synergia.lots l ON l.id=q.lot_id AND l.execution_id=q.execution_id
                AND l.updated_at<=%s
            LEFT JOIN LATERAL (
                SELECT pending.* FROM synergia.pending_items pending
                WHERE pending.workorder_id=w.snapshot_id AND pending.execution_id=w.execution_id
                  AND pending.lot_id IS NOT DISTINCT FROM q.lot_id
                  AND pending.serial_id IS NOT DISTINCT FROM q.serial_id AND pending.updated_at<=%s
                ORDER BY pending.priority_score DESC NULLS LAST,pending.id DESC LIMIT 1
            ) p ON true
            WHERE """
            + " AND ".join(clauses)
            + " ORDER BY w.workorder_number,q.id LIMIT %s",
            (*query.parameters, reference, reference, *values, MAX_ROWS + 1),
        ).fetchall()
        data = {
            "kind": selection.report_type,
            "count": len(rows),
            "items": rows,
            "distinct_lots": len(
                {
                    (r["workorder_number"], r["lot_number"])
                    for r in rows
                    if r["lot_number"] is not None
                }
            ),
        }
        for field in ("reason", "priority", "organization_code"):
            key = "by_organization" if field == "organization_code" else f"by_{field}"
            data[key] = dict(
                sorted(Counter(r.get(field) or "not_informed" for r in rows).items())
            )
    if len(rows) > MAX_ROWS:
        raise ApiError(
            422, "report_email_row_limit", "Relatório excede o limite de registros"
        )
    coverage, source_dates, measured_by_id = [], [], {}
    by_workorder = {row["snapshot_id"]: row for row in rows}
    provenance = (
        connection.execute(
            """
        SELECT p.workorder_id,p.source,p.field_name,f.imported_at
        FROM synergia.consolidated_field_provenance p
        JOIN synergia.source_files f ON f.id=p.source_file_id AND f.execution_id=p.execution_id
        WHERE p.workorder_id=ANY(%s) ORDER BY p.workorder_id,p.id
    """,
            (list(by_workorder),),
        ).fetchall()
        if by_workorder
        else []
    )
    by_id = {}
    for p in provenance:
        by_id.setdefault(p["workorder_id"], []).append(p)
    for key, row in by_workorder.items():
        entries = by_id.get(key, [])
        measured = derive_workorder_data_coverage(
            row, entries, pipeline_version=row["pipeline_version"]
        )
        row["data_coverage"] = measured
        measured_by_id[key] = measured
        coverage.append(measured["status"])
        if row["execution_status"] != "completed":
            coverage.append("partial")
        dates = [p["imported_at"] for p in entries if p["imported_at"] <= reference]
        source_dates.append(
            min(dates) if dates and len(dates) == len(entries) else None
        )
    quality = (
        "unknown"
        if not coverage or "unknown" in coverage
        else ("partial" if "partial" in coverage else "complete")
    )
    latest = min(source_dates) if source_dates and all(source_dates) else None
    warnings = [] if quality == "complete" else [f"coverage_{quality}"]
    if latest is None:
        warnings.append("freshness_unknown")
    elif reference - latest > timedelta(hours=definition.stale_after_hours):
        warnings.append("stale_data")
    if not rows:
        warnings.append("no_data")
    data["periodic"] = {
        "date_basis": "updated_at",
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "timezone": definition.timezone,
        "coverage": quality,
        "warnings": warnings,
        "last_updated_at": latest.isoformat() if latest else None,
        "contributing_execution_ids": sorted({r["execution_id"] for r in rows}),
        "routine_revision": occurrence["revision"],
        "occurrence_id": str(occurrence["id"]),
    }
    # Export only the type's declared sections, not internal selection helpers,
    # source cells, or Workorder quantity columns in an OQC attachment.
    fields = {
        "workorder_number",
        "organization_code",
        "execution_id",
        "updated_at",
    }
    if selection.report_type == "workorder_consolidated":
        fields.update(
            {
                "processing_status",
                "planned_quantity",
                "produced_quantity",
                "received_quantity",
                "released_quantity",
                "pending_quantity",
                "retained_quantity",
                "partially_released",
                "lots",
                "serial_count",
                "open_pending_count",
            }
        )
    else:
        fields.update(
            {
                "lot_number",
                "serial_id",
                "decision_id",
                "decision_state",
                "reason",
                "pending_item_id",
                "priority",
                "priority_score",
                "pending_reason",
                "pending_status",
            }
        )
    for row in rows:
        measured = measured_by_id[row["snapshot_id"]]
        if selection.report_type == "oqc_summary":
            row["updated_at"] = row["decision_updated_at"]
        for key in set(row) - fields:
            row.pop(key)
        row["data_coverage"] = measured
    return data
