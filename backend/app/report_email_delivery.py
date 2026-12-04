"""Bind immutable report packages to the existing delivery worker and attempts."""

# ruff: noqa: E501

from app.email_contracts import EmailAttachment
from app.errors import ApiError
from app.report_email_pipeline import delegated_actor, locked_context, occurrence_event


def block_delivery(connection, delivery, code):
    connection.execute(
        "UPDATE synergia.email_deliveries SET state='skipped',failure_code=%s,claimed_at=NULL,updated_at=now() WHERE id=%s",
        (code, delivery["id"]),
    )
    if delivery["attempt_count"]:
        connection.execute(
            """INSERT INTO synergia.email_delivery_attempts
            (delivery_id,attempt_number,outcome,failure_code,correlation_id)
            VALUES(%s,%s,'failed',%s,%s) ON CONFLICT DO NOTHING""",
            (
                delivery["id"],
                delivery["attempt_count"],
                code,
                delivery["correlation_id"],
            ),
        )
    row = connection.execute(
        "SELECT * FROM synergia.report_email_occurrences WHERE id=%s",
        (delivery["report_email_occurrence_id"],),
    ).fetchone()
    actor = delegated_actor(connection, row["requested_by"], delivery["correlation_id"])
    occurrence_event(connection, actor, row, "blocked")


def claim_report_deliveries(connection, *, provider, max_attempts, limit):
    if limit <= 0:
        return []
    candidates = connection.execute(
        """
        SELECT * FROM synergia.email_deliveries
        WHERE report_email_occurrence_id IS NOT NULL AND provider=%s
          AND attempt_count<%s AND (
            (state IN('queued','retry') AND available_at<=now()) OR
            (state='processing' AND provider='local_capture' AND claimed_at<now()-interval '5 minutes'))
        ORDER BY available_at,created_at,id LIMIT %s FOR UPDATE SKIP LOCKED
    """,
        (provider, max_attempts, limit),
    ).fetchall()
    selected = []
    for delivery in candidates:
        try:
            row, definition, actor = locked_context(
                connection, delivery["report_email_occurrence_id"]
            )
        except ApiError:
            block_delivery(connection, delivery, "report_email_authorization_revoked")
            continue
        if row["state"] not in {"enqueued", "sending"}:
            block_delivery(connection, delivery, "report_email_occurrence_not_active")
            continue
        package = connection.execute(
            "SELECT * FROM synergia.report_email_packages WHERE occurrence_id=%s AND organization_id=%s",
            (row["id"], row["organization_id"]),
        ).fetchone()
        artifacts = connection.execute(
            "SELECT * FROM synergia.report_email_attachments WHERE occurrence_id=%s AND organization_id=%s ORDER BY report_type",
            (row["id"], row["organization_id"]),
        ).fetchall()
        if package is None or len(artifacts) != len(definition.reports):
            block_delivery(connection, delivery, "report_email_package_unavailable")
            continue
        attachments = tuple(
            EmailAttachment(a["filename"], a["media_type"], bytes(a["content"]))
            for a in artifacts
        )
        if any(
            a.sha256 != stored["content_hash"]
            for a, stored in zip(attachments, artifacts, strict=True)
        ):
            block_delivery(connection, delivery, "report_email_artifact_mismatch")
            continue
        delivery = connection.execute(
            """UPDATE synergia.email_deliveries
            SET state='processing',claimed_at=now(),attempt_count=attempt_count+1,updated_at=now()
            WHERE id=%s RETURNING *""",
            (delivery["id"],),
        ).fetchone()
        connection.execute(
            """INSERT INTO synergia.email_delivery_attempts
            (delivery_id,attempt_number,outcome,correlation_id) VALUES(%s,%s,'started',%s)""",
            (delivery["id"], delivery["attempt_count"], delivery["correlation_id"]),
        )
        selected.append(
            {
                **delivery,
                "subject_template": package["subject"],
                "body_template": package["body"],
                "html_body": package["html_body"],
                "recipient": definition.to[0],
                "additional_to": definition.to[1:],
                "cc": definition.cc,
                "attachments": attachments,
                "parameters": {},
            }
        )
    return selected


def authorize_report_attempt(connection, delivery):
    try:
        row, _, actor = locked_context(
            connection, delivery["report_email_occurrence_id"]
        )
    except ApiError:
        block_delivery(connection, delivery, "report_email_authorization_revoked")
        return False
    if row["state"] not in {"enqueued", "sending"}:
        block_delivery(connection, delivery, "report_email_occurrence_not_active")
        return False
    # This commit is the cancellation boundary. No database transaction is held
    # during HTTP; changes after this decision cannot recall a started POST.
    connection.execute(
        "UPDATE synergia.report_email_occurrences SET state='sending',updated_at=now() WHERE id=%s",
        (row["id"],),
    )
    occurrence_event(
        connection, actor, row, "send_authorized", attempt=delivery["attempt_count"]
    )
    return True
