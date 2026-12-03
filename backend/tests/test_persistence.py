import os

import psycopg
import pytest

from app.processing import process_normalized_records

pytestmark = pytest.mark.integration


def test_processes_traceable_normalized_records_from_current_execution() -> None:
    with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO synergia.executions (id, status, source)
                VALUES ('exec-processing-db', 'validating', 'N-FP');
                """
            )
            cursor.execute(
                """
                INSERT INTO synergia.source_files
                    (execution_id, source, file_name, content_hash)
                VALUES ('exec-processing-db', 'N-FP', 'plan.csv', %s)
                RETURNING id;
                """,
                ("c" * 64,),
            )
            source_file_id = cursor.fetchone()[0]
            cursor.execute(
                """
                INSERT INTO synergia.source_files
                    (execution_id, source, file_name, content_hash)
                VALUES ('exec-processing-db', 'OWM', 'receiving.csv', %s)
                RETURNING id;
                """,
                ("d" * 64,),
            )
            receiving_file_id = cursor.fetchone()[0]
            cursor.execute(
                """
                INSERT INTO synergia.normalized_records (
                    execution_id, source_file_id, sheet_name, row_number,
                    normalized_values, original_values
                ) VALUES (
                    'exec-processing-db', %s, 'CSV', 2,
                    '{"workorder_number": "WO-DB", "planned_quantity": 3}',
                    '{"workorder": "WO-DB", "planned_quantity": 3}'
                );
                """,
                (source_file_id,),
            )
            cursor.execute(
                """
                INSERT INTO synergia.normalized_records (
                    execution_id, source_file_id, sheet_name, row_number,
                    normalized_values, original_values
                ) VALUES (
                    'exec-processing-db', %s, 'CSV', 2,
                    '{"workorder_number": "WO-DB", "planned_quantity": 4}',
                    '{"workorder": "WO-DB", "planned_quantity": 4}'
                );
                """,
                (receiving_file_id,),
            )
            cursor.execute(
                """
                SELECT sf.source, n.execution_id, n.source_file_id,
                       n.sheet_name, n.row_number, n.normalized_values,
                       n.original_values, n.transformations
                FROM synergia.normalized_records n
                JOIN synergia.source_files sf ON sf.id = n.source_file_id
                WHERE n.execution_id = 'exec-processing-db';
                """
            )
            records = [
                {
                    "source": row[0],
                    "execution_id": row[1],
                    "source_file_id": row[2],
                    "sheet": row[3],
                    "row": row[4],
                    "values": row[5],
                    "original_values": row[6],
                    "transformations": row[7],
                }
                for row in cursor.fetchall()
            ]

            result = process_normalized_records(
                records,
                execution_id="exec-processing-db",
                classified_at="2026-08-28T12:00:00+00:00",
            )

            workorder = result["consolidation"]["workorders"][0]
            assert workorder["workorder_number"] == "WO-DB"
            assert (
                workorder["provenance"]["planned_quantity"][0]["source_file_id"]
                == source_file_id
            )
            assert {
                item["source_file_id"]
                for item in workorder["provenance"]["planned_quantity"]
            } == {source_file_id, receiving_file_id}
            assert result["summary"]["consolidated_quantities"]["planned_quantity"] == {
                "known_workorders": 1,
                "total": 3,
            }
            assert (
                result["summary"]["classifications_by_rule"]["source_divergence"] == 1
            )
        connection.rollback()


def test_creates_all_operational_entities() -> None:
    expected_tables = {
        "report_email_recipients",
        "report_email_routines",
        "report_email_revisions",
        "report_email_occurrences",
        "report_email_events",
        "report_email_packages",
        "report_email_attachments",
        "report_email_previews",
        "report_email_preview_attachments",
        "gerp_rpa_schedules",
        "gerp_rpa_publications",
        "gerp_rpa_runs",
        "nfp_sync_settings",
        "nfp_sync_runs",
        "nfp_collections",
        "nfp_collection_units",
        "nfp_publications",
        "nfp_plan_buckets",
        "ai_assistance_rate_attempts",
        "ai_assistances",
        "ai_assistance_events",
        "audit_event_catalog_v2",
        "observability_events",
        "graylog_control",
        "graylog_deliveries",
        "graylog_delivery_history",
        "graylog_scan_windows",
        "audit_event_catalog_v1",
        "audit_export_events",
        "feedback",
        "feedback_events",
        "audit_event_catalog",
        "audit_events",
        "approval_events",
        "approval_policy_activation_events",
        "approval_policies",
        "approval_requests",
        "approval_stages",
        "classifications",
        "consolidated_field_provenance",
        "data_operation_events",
        "executions",
        "email_deliveries",
        "email_delivery_attempts",
        "email_delivery_reconciliations",
        "email_notification_templates",
        "execution_idempotency",
        "execution_state_transitions",
        "holds",
        "iam_organizations",
        "imported_records",
        "identity_access_events",
        "identity_groups",
        "identity_login_attempts",
        "identity_sessions",
        "identity_users",
        "lots",
        "normalized_records",
        "oqc_decisions",
        "organizations",
        "pending_items",
        "permissions",
        "permission_catalog_versions",
        "rate_limit_buckets",
        "rate_limit_events",
        "pipeline_issues",
        "pipeline_summaries",
        "role_permissions",
        "report_artifacts",
        "report_events",
        "report_versions",
        "reports",
        "notification_events",
        "notification_occurrences",
        "notification_templates",
        "notification_template_versions",
        "notification_event_policies",
        "notification_template_activations",
        "notification_template_events",
        "notification_template_revisions",
        "notifications",
        "roles",
        "group_role_assignments",
        "rule_evaluations",
        "serials",
        "session_refresh_tokens",
        "source_files",
        "user_emails",
        "user_external_identities",
        "user_group_memberships",
        "user_permission_assignments",
        "user_role_assignments",
        "file_inspections",
        "gmes_collection_units",
        "gmes_collections",
        "gmes_production_facts",
        "gmes_publications",
        "gmes_sync_runs",
        "gmes_sync_settings",
        "workorders",
    }
    with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'synergia';
                """
            )
            assert {row[0] for row in cursor.fetchall()} == expected_tables


def test_persists_traceable_partial_release_and_reprocessing() -> None:
    with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO synergia.executions (id, status)
                VALUES ('exec-001', 'completed'), ('exec-002', 'validating');
                """
            )
            cursor.execute(
                """
                UPDATE synergia.executions
                SET reprocessed_from_id = 'exec-001', attempt = 2
                WHERE id = 'exec-002';
                """
            )
            cursor.execute(
                """
                INSERT INTO synergia.source_files
                    (execution_id, file_name, content_hash)
                VALUES ('exec-002', 'WO Status.xlsx', %s)
                RETURNING id;
                """,
                ("a" * 64,),
            )
            source_file_id = cursor.fetchone()[0]
            cursor.execute(
                """
                INSERT INTO synergia.workorders (
                    workorder_number, execution_id, source_file_id,
                    planned_quantity, received_quantity, released_quantity,
                    pending_quantity, retained_quantity, partially_released
                ) VALUES ('00001234', 'exec-002', %s, 10, 10, 6, 3, 1, true)
                RETURNING id;
                """,
                (source_file_id,),
            )
            workorder_id = cursor.fetchone()[0]
            cursor.execute(
                """
                INSERT INTO synergia.lots
                    (lot_number, workorder_id, execution_id, source_file_id)
                VALUES ('LOT-0001', %s, 'exec-002', %s)
                RETURNING id;
                """,
                (workorder_id, source_file_id),
            )
            lot_id = cursor.fetchone()[0]
            cursor.execute(
                """
                INSERT INTO synergia.serials (
                    serial_number, container_number, workorder_id, lot_id,
                    execution_id, source_file_id
                ) VALUES ('SER-0001', '0000456', %s, %s, 'exec-002', %s)
                RETURNING id;
                """,
                (workorder_id, lot_id, source_file_id),
            )
            serial_id = cursor.fetchone()[0]
            cursor.execute(
                """
                INSERT INTO synergia.pending_items (
                    workorder_id, serial_id, execution_id, source_file_id,
                    category, reason
                ) VALUES (%s, %s, 'exec-002', %s, 'release', NULL);
                """,
                (workorder_id, serial_id, source_file_id),
            )
            cursor.execute(
                """
                INSERT INTO synergia.holds (
                    workorder_id, serial_id, execution_id, source_file_id,
                    reason
                ) VALUES (%s, %s, 'exec-002', %s, NULL);
                """,
                (workorder_id, serial_id, source_file_id),
            )
            cursor.execute(
                """
                SELECT w.workorder_number, l.lot_number, s.serial_number,
                       s.container_number, w.partially_released,
                       e.reprocessed_from_id
                FROM synergia.serials s
                JOIN synergia.workorders w ON w.id = s.workorder_id
                JOIN synergia.lots l ON l.id = s.lot_id
                JOIN synergia.executions e ON e.id = s.execution_id
                WHERE s.id = %s;
                """,
                (serial_id,),
            )
            assert cursor.fetchone() == (
                "00001234",
                "LOT-0001",
                "SER-0001",
                "0000456",
                True,
                "exec-001",
            )
        connection.rollback()


def test_rejects_incompatible_workorder_lot_and_serial_hierarchies() -> None:
    with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO synergia.executions (id) VALUES ('exec-integrity');"
            )
            cursor.execute(
                """
                INSERT INTO synergia.source_files
                    (execution_id, file_name, content_hash)
                VALUES ('exec-integrity', 'integrity.xlsx', %s)
                RETURNING id;
                """,
                ("b" * 64,),
            )
            source_file_id = cursor.fetchone()[0]
            cursor.execute(
                """
                INSERT INTO synergia.workorders
                    (workorder_number, execution_id, source_file_id)
                VALUES
                    ('WO-A', 'exec-integrity', %s),
                    ('WO-B', 'exec-integrity', %s)
                RETURNING id;
                """,
                (source_file_id, source_file_id),
            )
            workorder_a, workorder_b = (row[0] for row in cursor.fetchall())
            cursor.execute(
                """
                INSERT INTO synergia.lots
                    (lot_number, workorder_id, execution_id, source_file_id)
                VALUES ('LOT-B', %s, 'exec-integrity', %s)
                RETURNING id;
                """,
                (workorder_b, source_file_id),
            )
            lot_b = cursor.fetchone()[0]

            with pytest.raises(psycopg.errors.ForeignKeyViolation):
                with connection.transaction():
                    cursor.execute(
                        """
                        INSERT INTO synergia.serials (
                            serial_number, workorder_id, lot_id,
                            execution_id, source_file_id
                        ) VALUES ('SER-INVALID', %s, %s, 'exec-integrity', %s);
                        """,
                        (workorder_a, lot_b, source_file_id),
                    )

            cursor.execute(
                """
                INSERT INTO synergia.serials (
                    serial_number, workorder_id, lot_id,
                    execution_id, source_file_id
                ) VALUES ('SER-B', %s, %s, 'exec-integrity', %s)
                RETURNING id;
                """,
                (workorder_b, lot_b, source_file_id),
            )
            serial_b = cursor.fetchone()[0]

            incompatible_inserts = (
                """
                INSERT INTO synergia.holds (
                    serial_id, workorder_id, execution_id, source_file_id
                ) VALUES (%s, %s, 'exec-integrity', %s);
                """,
                """
                INSERT INTO synergia.pending_items (
                    serial_id, workorder_id, execution_id, source_file_id,
                    category
                ) VALUES (%s, %s, 'exec-integrity', %s, 'release');
                """,
                """
                INSERT INTO synergia.oqc_decisions (
                    serial_id, workorder_id, execution_id, source_file_id,
                    decision_state
                ) VALUES (%s, %s, 'exec-integrity', %s, 'pending');
                """,
            )
            for statement in incompatible_inserts:
                with pytest.raises(psycopg.errors.ForeignKeyViolation):
                    with connection.transaction():
                        cursor.execute(
                            statement,
                            (serial_b, workorder_a, source_file_id),
                        )
        connection.rollback()


def test_rejects_same_sha256_with_different_letter_case() -> None:
    with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
        with connection.cursor() as cursor:
            cursor.execute("INSERT INTO synergia.executions (id) VALUES ('exec-hash');")
            cursor.execute(
                """
                INSERT INTO synergia.source_files
                    (execution_id, file_name, content_hash)
                VALUES ('exec-hash', 'lower.xlsx', %s);
                """,
                ("abcdef12" * 8,),
            )
            with pytest.raises(psycopg.errors.CheckViolation):
                with connection.transaction():
                    cursor.execute(
                        """
                        INSERT INTO synergia.source_files
                            (execution_id, file_name, content_hash)
                        VALUES ('exec-hash', 'upper.xlsx', %s);
                        """,
                        ("ABCDEF12" * 8,),
                    )
        connection.rollback()
