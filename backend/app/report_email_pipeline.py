"""Transactional report materialization and delivery binding (no scheduler)."""

# ruff: noqa: E501

import base64
import hashlib
import json
from datetime import UTC, datetime
from uuid import UUID, uuid4

import psycopg
from psycopg.errors import SerializationFailure
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.authorization import ActorContext, AuthorizationRepository
from app.email_contracts import EmailAttachment, EmailMessage, PermanentEmailError
from app.errors import ApiError
from app.periodic_reports import SCHEMA_VERSION, read_periodic_report
from app.report_email_contracts import ReportEmailRoutine, report_window
from app.report_email_rendering import render_report_email, validate_public_base_url
from app.report_email_repository import _authorize, _event
from app.reports import PostgresReportRepository, _export_payload


def delegated_actor(connection, user_id, correlation_id):
    with connection.cursor() as cursor:
        permissions = AuthorizationRepository._permissions(
            cursor, user_id, datetime.now(UTC)
        )
    return ActorContext(user_id, None, None, permissions, correlation_id)


def locked_context(connection, occurrence_id, actor=None):
    row = connection.execute(
        """
        SELECT o.*,r.current_revision,v.definition,v.configured_by,
               iam.display_name AS organization_name
        FROM synergia.report_email_occurrences o
        JOIN synergia.report_email_routines r ON r.id=o.routine_id
        JOIN synergia.report_email_revisions v ON v.routine_id=r.id AND v.revision=r.current_revision
        JOIN synergia.iam_organizations iam ON iam.id=o.organization_id
        WHERE o.id=%s FOR UPDATE OF r,o
    """,
        (occurrence_id,),
    ).fetchone()
    if row is None:
        raise ApiError(404, "report_email_routine_not_found", "Rotina não encontrada")
    definition = ReportEmailRoutine.model_validate(row["definition"])
    actor = actor or delegated_actor(connection, row["requested_by"], uuid4())
    _authorize(connection, actor, row["organization_id"], definition)
    if actor.user_id != row["requested_by"]:
        raise ApiError(404, "report_email_routine_not_found", "Rotina não encontrada")
    # Both the original requester and the current configuration delegator must
    # still hold permissions. An old session need not remain logged in.
    delegator = delegated_actor(connection, row["configured_by"], actor.correlation_id)
    _authorize(connection, delegator, row["organization_id"], definition)
    if row["revision"] != row["current_revision"] or not definition.enabled:
        raise ApiError(
            409, "report_email_configuration_changed", "Rotina pausada ou alterada"
        )
    return row, definition, actor


def occurrence_event(connection, actor, row, event, **details):
    _event(
        connection,
        actor,
        row["routine_id"],
        row["organization_id"],
        row["revision"],
        event,
        occurrence_id=row["id"],
        details=details,
    )


class ReportEmailPipeline:
    def __init__(self, database_url, *, public_base_url):
        self.database_url = database_url
        self.public_base_url = validate_public_base_url(public_base_url)

    def prepare(self, actor, occurrence_id, *, provider):
        if provider not in {"local_capture", "smtp", "lg_email_api"}:
            raise ValueError("Invalid report email provider")
        for attempt in range(3):
            try:
                return self._prepare(actor, occurrence_id, provider)
            except SerializationFailure:
                if attempt == 2:
                    raise ApiError(
                        409, "report_email_concurrent_update", "Tente novamente"
                    ) from None
            except (ApiError, PermanentEmailError, ValueError) as error:
                # The whole generation transaction rolled back: no half report,
                # attachment or delivery can survive a failure of the other type.
                state = "blocked" if isinstance(error, ApiError) else "failed"
                code = (
                    error.code
                    if isinstance(error, ApiError)
                    else "report_email_generation_failed"
                )
                return self._record_failure(actor, occurrence_id, state, code)
            except Exception:
                return self._record_failure(
                    actor, occurrence_id, "failed", "report_email_generation_failed"
                )
        raise AssertionError("unreachable")

    def _record_failure(self, actor, occurrence_id, state, code):
        with psycopg.connect(self.database_url, row_factory=dict_row) as connection:
            row = connection.execute(
                "SELECT * FROM synergia.report_email_occurrences WHERE id=%s FOR UPDATE",
                (occurrence_id,),
            ).fetchone()
            if (
                row is None
                or actor is not None
                and (
                    actor.user_id != row["requested_by"]
                    or not actor.allows(
                        "report.schedule.manage", row["organization_id"]
                    )
                )
            ):
                raise ApiError(
                    404, "report_email_routine_not_found", "Rotina não encontrada"
                )
            actor = actor or delegated_actor(connection, row["requested_by"], uuid4())
            if row["state"] in {"queued", "generating", "ready"}:
                connection.execute(
                    "UPDATE synergia.report_email_occurrences SET state=%s,failure_code=%s,updated_at=now() WHERE id=%s",
                    (state, code, occurrence_id),
                )
                occurrence_event(
                    connection,
                    actor,
                    row,
                    "blocked" if state == "blocked" else "generation_failed",
                )
                return {"id": occurrence_id, "state": state, "failure_code": code}
            return {
                "id": occurrence_id,
                "state": row["state"],
                "delivery_id": row["delivery_id"],
            }

    def _prepare(self, actor, occurrence_id, provider):
        with psycopg.connect(self.database_url, row_factory=dict_row) as connection:
            connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            connection.execute("SET LOCAL statement_timeout='30s'")
            row, definition, actor = locked_context(connection, occurrence_id, actor)
            if row["state"] != "queued":
                return {
                    "id": row["id"],
                    "state": row["state"],
                    "delivery_id": row["delivery_id"],
                }
            connection.execute(
                "UPDATE synergia.report_email_occurrences SET state='generating',updated_at=now() WHERE id=%s",
                (row["id"],),
            )
            if row.get("preview_id") is not None:
                prepared = self._materialize_from_preview(
                    connection, actor, row, definition
                )
                if prepared is None:
                    return {"id": row["id"], "state": "skipped"}
                items, attachments = prepared
            else:
                prepared = self._materialize_live(connection, actor, row, definition)
                if prepared is None:
                    return {"id": row["id"], "state": "skipped"}
                items, attachments = prepared
            # Validate the aggregate attachment limit using the same transport DTO.
            EmailMessage(
                uuid4(),
                definition.to[0],
                "",
                "validation",
                "validation",
                "pt-BR",
                actor.correlation_id,
                attachments=tuple(attachments),
            )
            is_test = bool(
                connection.execute(
                    """
                    SELECT 1 FROM synergia.identity_access_events
                    WHERE event_key = 'report_email.occurrence_reserved'
                      AND entity_id = %s
                      AND payload->>'occurrence_id' = %s
                      AND COALESCE((payload->>'test_send')::boolean, false)
                    LIMIT 1
                    """,
                    (str(row["routine_id"]), str(row["id"])),
                ).fetchone()
            )
            rendered = render_report_email(
                routine_name=definition.name,
                organization_name=row["organization_name"],
                reports=items,
                attachments=attachments,
                public_base_url=self.public_base_url,
                is_test=is_test,
            )
            connection.execute(
                """INSERT INTO synergia.report_email_packages
                (occurrence_id,organization_id,subject,body,html_body,template_version) VALUES(%s,%s,%s,%s,%s,%s)""",
                (
                    row["id"],
                    row["organization_id"],
                    rendered.subject,
                    rendered.body,
                    rendered.html,
                    rendered.template_version,
                ),
            )
            occurrence_event(
                connection,
                actor,
                row,
                "snapshot_prepared",
                template_version=rendered.template_version,
                artifact_hashes=[a.sha256 for a in attachments],
                artifact_sizes=[len(a.content) for a in attachments],
            )
            delivery_id = uuid4()
            connection.execute(
                """INSERT INTO synergia.email_deliveries
                (id,recipient_user_id,locale,template_version,state,provider,correlation_id,report_email_occurrence_id)
                VALUES(%s,%s,'pt-BR',%s,'queued',%s,%s,%s)""",
                (
                    delivery_id,
                    actor.user_id,
                    rendered.template_version,
                    provider,
                    actor.correlation_id,
                    row["id"],
                ),
            )
            connection.execute(
                "UPDATE synergia.report_email_occurrences SET state='enqueued',delivery_id=%s,updated_at=now() WHERE id=%s",
                (delivery_id, row["id"]),
            )
            occurrence_event(connection, actor, row, "delivery_enqueued")
            return {"id": row["id"], "state": "enqueued", "delivery_id": delivery_id}

    def _materialize_live(self, connection, actor, row, definition):
        datasets = [
            (
                selection,
                read_periodic_report(connection, definition, selection, row),
            )
            for selection in definition.reports
        ]
        if (
            all(data["count"] == 0 for _, data in datasets)
            and definition.empty_policy == "skip"
        ):
            connection.execute(
                "UPDATE synergia.report_email_occurrences SET state='skipped',failure_code='report_email_empty',updated_at=now() WHERE id=%s",
                (row["id"],),
            )
            occurrence_event(connection, actor, row, "skipped")
            return None
        if definition.incomplete_policy == "block" and any(
            data["periodic"]["warnings"] for _, data in datasets
        ):
            raise ApiError(
                409,
                "report_email_incomplete_or_stale",
                "Fontes parciais, desconhecidas ou desatualizadas",
            )
        actor_row = connection.execute(
            "SELECT display_name FROM synergia.identity_users WHERE id=%s",
            (actor.user_id,),
        ).fetchone()
        requested_by_display_name = (
            actor_row["display_name"] if actor_row is not None else None
        )
        items, attachments = [], []
        for selection, data in datasets:
            report_id = uuid4()
            version_id = uuid4()
            connection.execute(
                "INSERT INTO synergia.reports(id,report_type,organization_id,created_by_user_id) VALUES(%s,%s,%s,%s)",
                (
                    report_id,
                    selection.report_type,
                    row["organization_id"],
                    actor.user_id,
                ),
            )
            version = connection.execute(
                """
                INSERT INTO synergia.report_versions(id,report_id,version,execution_id,organization_id,
                    requested_by_user_id,requested_by_session_id,reference_at,filters,schema_version,
                    state,completeness,correlation_id,generation_mode)
                VALUES(%s,%s,1,NULL,%s,%s,NULL,%s,%s,%s,'generating',%s,%s,'periodic') RETURNING *
            """,
                (
                    version_id,
                    report_id,
                    row["organization_id"],
                    actor.user_id,
                    row["scheduled_at"],
                    Jsonb(selection.filters.model_dump(mode="json", exclude_none=True)),
                    SCHEMA_VERSION,
                    "partial" if data["periodic"]["warnings"] else "complete",
                    actor.correlation_id,
                ),
            ).fetchone()
            frozen = json.loads(json.dumps(data, default=str, sort_keys=True))
            digest = hashlib.sha256(
                json.dumps(
                    frozen,
                    sort_keys=True,
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
            connection.execute(
                "INSERT INTO synergia.report_artifacts(report_version_id,artifact_type,content,content_hash) VALUES(%s,'data',%s,%s)",
                (version_id, Jsonb(frozen), digest),
            )
            version = connection.execute(
                "UPDATE synergia.report_versions SET state='succeeded',completed_at=clock_timestamp() WHERE id=%s RETURNING *",
                (version_id,),
            ).fetchone()
            connection.execute(
                "INSERT INTO synergia.report_events(report_version_id,event_type,actor_user_id,correlation_id,payload) VALUES(%s,'report.generation_succeeded',%s,%s,%s)",
                (
                    version_id,
                    actor.user_id,
                    actor.correlation_id,
                    Jsonb({"version": 1, "mode": "periodic"}),
                ),
            )
            item = {
                **PostgresReportRepository._metadata(
                    {
                        **version,
                        "report_type": selection.report_type,
                        "requested_by_display_name": requested_by_display_name,
                    }
                ),
                "data": frozen,
            }
            content, media_type, filename = _export_payload(
                item, definition.export_format
            )
            attachment = EmailAttachment(filename, media_type.split(";", 1)[0], content)
            items.append(item)
            attachments.append(attachment)
            connection.execute(
                """INSERT INTO synergia.report_email_attachments
                (occurrence_id,organization_id,report_version_id,report_type,filename,media_type,content,content_hash)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    row["id"],
                    row["organization_id"],
                    version_id,
                    selection.report_type,
                    filename,
                    attachment.media_type,
                    content,
                    attachment.sha256,
                ),
            )
        return items, attachments

    def _materialize_from_preview(self, connection, actor, row, definition):
        preview = connection.execute(
            "SELECT * FROM synergia.report_email_previews "
            "WHERE id=%s AND organization_id=%s FOR SHARE",
            (row["preview_id"], row["organization_id"]),
        ).fetchone()
        if (
            preview is None
            or preview["routine_id"] != row["routine_id"]
            or preview["revision"] != row["revision"]
            or preview["requested_by"] != row["requested_by"]
            or preview["export_format"] != definition.export_format
        ):
            raise ApiError(
                409,
                "report_email_preview_unavailable",
                "Pacote da prévia indisponível; gere uma nova prévia",
            )
        if preview["expires_at"] <= datetime.now(UTC):
            raise ApiError(
                409,
                "report_email_preview_expired",
                "A prévia expirou; gere uma nova prévia antes de enviar",
            )
        preview_atts = connection.execute(
            "SELECT * FROM synergia.report_email_preview_attachments "
            "WHERE preview_id=%s AND organization_id=%s",
            (preview["id"], row["organization_id"]),
        ).fetchall()
        by_type = {att["report_type"]: att for att in preview_atts}
        expected_types = {selection.report_type for selection in definition.reports}
        if (
            len(preview_atts) != len(definition.reports)
            or set(by_type) != expected_types
        ):
            raise ApiError(
                409,
                "report_email_preview_unavailable",
                "Pacote da prévia incompleto; gere uma nova prévia",
            )
        if preview["is_empty"] and definition.empty_policy == "skip":
            connection.execute(
                "UPDATE synergia.report_email_occurrences SET state='skipped',failure_code='report_email_empty',updated_at=now() WHERE id=%s",
                (row["id"],),
            )
            occurrence_event(connection, actor, row, "skipped")
            return None
        if definition.incomplete_policy == "block" and preview["warnings"]:
            raise ApiError(
                409,
                "report_email_incomplete_or_stale",
                "Fontes parciais, desconhecidas ou desatualizadas",
            )
        actor_row = connection.execute(
            "SELECT display_name FROM synergia.identity_users WHERE id=%s",
            (actor.user_id,),
        ).fetchone()
        requested_by_display_name = (
            actor_row["display_name"] if actor_row is not None else None
        )
        items, attachments = [], []
        for selection in definition.reports:
            stored = by_type[selection.report_type]
            raw_content = bytes(stored["content"])
            attachment = EmailAttachment(
                stored["filename"], stored["media_type"], raw_content
            )
            if attachment.sha256 != stored["content_hash"]:
                raise ApiError(
                    409,
                    "report_email_preview_unavailable",
                    "Integridade do pacote da prévia violada; gere uma nova prévia",
                )
            report_id = stored["report_id"]
            version_id = stored["report_version_id"]
            connection.execute(
                "INSERT INTO synergia.reports(id,report_type,organization_id,created_by_user_id) VALUES(%s,%s,%s,%s)",
                (
                    report_id,
                    selection.report_type,
                    row["organization_id"],
                    actor.user_id,
                ),
            )
            version = connection.execute(
                """
                INSERT INTO synergia.report_versions(id,report_id,version,execution_id,organization_id,
                    requested_by_user_id,requested_by_session_id,reference_at,filters,schema_version,
                    state,completeness,correlation_id,generation_mode,created_at)
                VALUES(%s,%s,1,NULL,%s,%s,NULL,%s,%s,%s,'generating',%s,%s,'periodic',%s) RETURNING *
            """,
                (
                    version_id,
                    report_id,
                    row["organization_id"],
                    actor.user_id,
                    preview["reference_at"],
                    Jsonb(stored["filters"]),
                    SCHEMA_VERSION,
                    stored["completeness"],
                    actor.correlation_id,
                    preview["created_at"],
                ),
            ).fetchone()
            frozen = stored["report_data"]
            digest = hashlib.sha256(
                json.dumps(
                    frozen,
                    sort_keys=True,
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
            connection.execute(
                "INSERT INTO synergia.report_artifacts(report_version_id,artifact_type,content,content_hash) VALUES(%s,'data',%s,%s)",
                (version_id, Jsonb(frozen), digest),
            )
            version = connection.execute(
                "UPDATE synergia.report_versions SET state='succeeded',completed_at=%s WHERE id=%s RETURNING *",
                (preview["created_at"], version_id),
            ).fetchone()
            connection.execute(
                "INSERT INTO synergia.report_events(report_version_id,event_type,actor_user_id,correlation_id,payload) VALUES(%s,'report.generation_succeeded',%s,%s,%s)",
                (
                    version_id,
                    actor.user_id,
                    actor.correlation_id,
                    Jsonb(
                        {
                            "version": 1,
                            "mode": "periodic",
                            "preview_id": str(preview["id"]),
                        }
                    ),
                ),
            )
            item = {
                **PostgresReportRepository._metadata(
                    {
                        **version,
                        "report_type": selection.report_type,
                        "requested_by_display_name": requested_by_display_name,
                    }
                ),
                "data": frozen,
            }
            items.append(item)
            attachments.append(attachment)
            connection.execute(
                """INSERT INTO synergia.report_email_attachments
                (occurrence_id,organization_id,report_version_id,report_type,filename,media_type,content,content_hash)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    row["id"],
                    row["organization_id"],
                    version_id,
                    selection.report_type,
                    attachment.filename,
                    attachment.media_type,
                    attachment.content,
                    attachment.sha256,
                ),
            )
        return items, attachments

    def purge_expired_previews(
        self, *, now: datetime | None = None, limit: int = 500
    ) -> int:
        if type(limit) is not int or not 1 <= limit <= 5000:
            raise ValueError("Invalid purge batch size")
        cutoff = (now or datetime.now(UTC)).astimezone(UTC)
        with psycopg.connect(self.database_url) as connection:
            ids = [
                row[0]
                for row in connection.execute(
                    """
                    SELECT p.id
                    FROM synergia.report_email_previews p
                    WHERE p.expires_at <= %s
                      AND p.expires_at <= now()
                      AND NOT EXISTS (
                          SELECT 1 FROM synergia.report_email_occurrences o
                          WHERE o.preview_id = p.id
                      )
                    ORDER BY p.expires_at ASC, p.id
                    LIMIT %s
                    FOR UPDATE SKIP LOCKED
                    """,
                    (cutoff, limit),
                ).fetchall()
            ]
            if not ids:
                return 0
            connection.execute(
                "DELETE FROM synergia.report_email_preview_attachments "
                "WHERE preview_id = ANY(%s)",
                (ids,),
            )
            deleted = connection.execute(
                "DELETE FROM synergia.report_email_previews WHERE id = ANY(%s)",
                (ids,),
            ).rowcount
            return int(deleted or 0)

    def prepare_pending(self, *, provider, limit=10):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Invalid batch size")
        with psycopg.connect(self.database_url) as connection:
            ids = connection.execute(
                "SELECT id FROM synergia.report_email_occurrences WHERE state='queued' ORDER BY created_at,id LIMIT %s",
                (limit,),
            ).fetchall()
        return [self.prepare(None, row[0], provider=provider) for row in ids]

    def preview(
        self,
        actor: ActorContext,
        routine_id: UUID,
        *,
        reference: datetime | None = None,
    ) -> dict:
        ref = (reference or datetime.now(UTC)).astimezone(UTC)
        with psycopg.connect(self.database_url, row_factory=dict_row) as connection:
            connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            connection.execute("SET LOCAL statement_timeout='30s'")
            row = connection.execute(
                """
                SELECT r.id, r.organization_id, r.current_revision, v.definition,
                       iam.display_name AS organization_name
                FROM synergia.report_email_routines r
                JOIN synergia.report_email_revisions v
                  ON v.routine_id = r.id AND v.revision = r.current_revision
                JOIN synergia.iam_organizations iam ON iam.id = r.organization_id
                WHERE r.id = %s
                """,
                (routine_id,),
            ).fetchone()
            if row is None:
                raise ApiError(
                    404, "report_email_routine_not_found", "Rotina não encontrada"
                )
            definition = ReportEmailRoutine.model_validate(row["definition"])
            _authorize(connection, actor, row["organization_id"], definition)
            start, end = report_window(
                ref, definition.lookback_days, definition.timezone
            )
            preview_id = uuid4()
            preview_created_at = connection.execute("SELECT now() AS ts").fetchone()[
                "ts"
            ]
            actor_row = connection.execute(
                "SELECT display_name FROM synergia.identity_users WHERE id=%s",
                (actor.user_id,),
            ).fetchone()
            requested_by_display_name = (
                actor_row["display_name"] if actor_row is not None else None
            )
            synthetic_occ = {
                "id": preview_id,
                "revision": row["current_revision"],
                "organization_id": row["organization_id"],
                "period_start": start,
                "period_end": end,
                "scheduled_at": ref,
            }
            items, attachments, warnings, persisted_rows, counts = [], [], set(), [], []
            for selection in definition.reports:
                data = read_periodic_report(
                    connection, definition, selection, synthetic_occ
                )
                counts.append(data["count"])
                warnings.update(data["periodic"]["warnings"])
                frozen = json.loads(json.dumps(data, default=str, sort_keys=True))
                report_id = uuid4()
                version_id = uuid4()
                completeness = "partial" if data["periodic"]["warnings"] else "complete"
                filters_payload = selection.filters.model_dump(
                    mode="json", exclude_none=True
                )
                item = {
                    "report_id": str(report_id),
                    "version_id": str(version_id),
                    "version": 1,
                    "report_type": selection.report_type,
                    "organization_id": str(row["organization_id"]),
                    "execution_id": None,
                    "generation_mode": "periodic",
                    "requested_by_user_id": str(actor.user_id),
                    "requested_by_display_name": requested_by_display_name,
                    "reference_at": ref,
                    "created_at": preview_created_at,
                    "completed_at": preview_created_at,
                    "state": "succeeded",
                    "completeness": completeness,
                    "filters": filters_payload,
                    "schema_version": SCHEMA_VERSION,
                    "data": frozen,
                }
                content, media_type, filename = _export_payload(
                    item, definition.export_format
                )
                attachment = EmailAttachment(
                    filename, media_type.split(";", 1)[0], content
                )
                items.append(item)
                attachments.append((selection.report_type, attachment))
                persisted_rows.append(
                    (
                        preview_id,
                        row["organization_id"],
                        selection.report_type,
                        report_id,
                        version_id,
                        Jsonb(filters_payload),
                        completeness,
                        Jsonb(frozen),
                        attachment.filename,
                        attachment.media_type,
                        attachment.content,
                        attachment.sha256,
                    )
                )
            sorted_warnings = sorted(warnings)
            connection.execute(
                """
                INSERT INTO synergia.report_email_previews
                (id, routine_id, organization_id, revision, requested_by, reference_at,
                 period_start, period_end, export_format, warnings, is_empty,
                 created_at, expires_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s + interval '24 hours')
                """,
                (
                    preview_id,
                    routine_id,
                    row["organization_id"],
                    row["current_revision"],
                    actor.user_id,
                    ref,
                    start,
                    end,
                    definition.export_format,
                    Jsonb(sorted_warnings),
                    all(count == 0 for count in counts),
                    preview_created_at,
                    preview_created_at,
                ),
            )
            for att_row in persisted_rows:
                connection.execute(
                    """
                    INSERT INTO synergia.report_email_preview_attachments
                    (preview_id, organization_id, report_type, report_id, report_version_id,
                     filters, completeness, report_data, filename, media_type, content, content_hash)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    att_row,
                )
            rendered = render_report_email(
                routine_name=definition.name,
                organization_name=row["organization_name"],
                reports=items,
                attachments=[att for _, att in attachments],
                public_base_url=self.public_base_url,
                preview_mode=True,
            )
        return {
            "preview_id": preview_id,
            "routine_id": routine_id,
            "revision": row["current_revision"],
            "period_start": start,
            "period_end": end,
            "reference_at": ref,
            "subject": rendered.subject,
            "body": rendered.body,
            "html": rendered.html,
            "template_version": rendered.template_version,
            "warnings": sorted_warnings,
            "to": list(definition.to),
            "cc": list(definition.cc),
            "export_format": definition.export_format,
            "attachments": [
                {
                    "report_type": report_type,
                    "filename": att.filename,
                    "media_type": att.media_type,
                    "size_bytes": len(att.content),
                    "sha256": att.sha256,
                    "content_base64": base64.b64encode(att.content).decode("ascii"),
                }
                for report_type, att in attachments
            ],
        }
