"""Persisted low-cardinality operational metrics; never queries the LG API."""
# SQL aggregates are kept as aligned complete statements.
# ruff: noqa: E501

from __future__ import annotations

import os

import psycopg
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily


class NfpCollector:
    def collect(self):
        available = GaugeMetricFamily(
            "synergia_nfp_metrics_available", "N-FP metrics database is readable."
        )
        url = os.getenv("DATABASE_URL", "")
        if not url:
            available.add_metric([], 0)
            yield available
            return
        try:
            with psycopg.connect(url, connect_timeout=2) as c:
                c.execute("SET LOCAL statement_timeout='2s'")
                states = c.execute(
                    "SELECT state,count(*) FROM synergia.nfp_collections GROUP BY state"
                ).fetchall()
                units = c.execute(
                    "SELECT state,count(*) FROM synergia.nfp_collection_units GROUP BY state"
                ).fetchall()
                received, retries, seconds = c.execute(
                    "SELECT COALESCE(sum(row_count),0),COALESCE(sum(GREATEST(attempts-1,0)),0),COALESCE(sum(duration_ms),0)/1000.0 FROM synergia.nfp_collection_units"
                ).fetchone()
                accepted, rejected, duplicates = c.execute(
                    "SELECT COALESCE(sum(accepted),0),COALESCE(sum(rejected),0),COALESCE(sum(duplicates),0) FROM synergia.nfp_collections"
                ).fetchone()
                failures = c.execute(
                    "SELECT payload->>'error_code',count(*) FROM synergia.identity_access_events WHERE event_key='nfp.query_failed' GROUP BY payload->>'error_code'"
                ).fetchall()
        except (psycopg.Error, OSError):
            available.add_metric([], 0)
            yield available
            return
        available.add_metric([], 1)
        yield available
        for name, help_text, values in (
            ("collections", "Persisted collections by state.", states),
            ("units", "Persisted organization/day units by state.", units),
        ):
            metric = GaugeMetricFamily(
                "synergia_nfp_" + name, help_text, labels=["state"]
            )
            for state, count in values:
                metric.add_metric([state], count)
            yield metric
        records = CounterMetricFamily(
            "synergia_nfp_records",
            "Collection records by result (including replay activity).",
            labels=["result"],
        )
        for label, value in (
            ("received", received),
            ("accepted", accepted),
            ("rejected", rejected),
            ("duplicates", duplicates),
        ):
            records.add_metric([label], value)
        yield records
        retry_metric = CounterMetricFamily(
            "synergia_nfp_retries", "Persisted unit attempts beyond the initial call."
        )
        retry_metric.add_metric([], retries)
        yield retry_metric
        duration = CounterMetricFamily(
            "synergia_nfp_unit_duration_seconds", "Sum of persisted unit durations."
        )
        duration.add_metric([], float(seconds))
        yield duration
        errors = CounterMetricFamily(
            "synergia_nfp_query_failures",
            "Failed source queries by bounded reason.",
            labels=["reason"],
        )
        allowed = {
            "nfp_credentials",
            "nfp_forbidden",
            "nfp_rate_limited",
            "nfp_upstream",
            "nfp_request_rejected",
            "nfp_redirect",
            "nfp_json",
            "nfp_network",
            "nfp_timeout",
            "nfp_response_limit",
        }
        for reason, count in failures:
            if reason in allowed:
                errors.add_metric([reason], count)
        yield errors
