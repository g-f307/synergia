"""Authorized routine/revision storage, without scheduling or generation."""

import hashlib
from datetime import UTC, datetime
from uuid import UUID, uuid4

import psycopg
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.authorization import ActorContext, AuthorizationRepository
from app.email_config import normalize_smtp_mailbox
from app.errors import ApiError
from app.report_email_contracts import (
    REQUIRED_PERMISSIONS,
    ReportEmailRoutine,
    compute_next_routine_run_at,
    report_window,
    require_report_email_access,
)


def _authorize(
    connection, actor, organization_id, definition, *, check_recipients: bool = True
):
    require_report_email_access(actor, organization_id)
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT 1 FROM synergia.identity_users u,synergia.iam_organizations o "
            "WHERE u.id=%s AND u.status='active' AND o.id=%s "
            "AND o.is_active FOR SHARE OF u,o",
            (actor.user_id, organization_id),
        )
        if cursor.fetchone() is None:
            raise ApiError(
                404, "report_email_routine_not_found", "Rotina não encontrada"
            )
        permissions = AuthorizationRepository._permissions(
            cursor, actor.user_id, datetime.now(UTC)
        )
        if not all(
            None in permissions.get(key, ())
            or organization_id in permissions.get(key, ())
            for key in REQUIRED_PERMISSIONS
        ):
            raise ApiError(
                404, "report_email_routine_not_found", "Rotina não encontrada"
            )
        if check_recipients:
            cursor.execute(
                "SELECT normalized_email FROM synergia.report_email_recipients "
                "WHERE organization_id=%s AND disabled_at IS NULL "
                "AND normalized_email=ANY(%s) FOR SHARE",
                (organization_id, list(definition.to + definition.cc)),
            )
            allowed = {row["normalized_email"] for row in cursor.fetchall()}
            if allowed != set(definition.to + definition.cc):
                raise ApiError(
                    422,
                    "report_email_recipient_not_authorized",
                    "Destinatário não autorizado para a organização",
                )


def _event(
    connection,
    actor,
    routine_id,
    organization_id,
    revision,
    event,
    *,
    occurrence_id=None,
    details=None,
):
    payload = {"revision": revision}
    if occurrence_id is not None:
        payload["occurrence_id"] = str(occurrence_id)
    if details:
        payload.update(details)
    connection.execute(
        "INSERT INTO synergia.identity_access_events "
        "(event_key,actor_user_id,organization_id,entity_type,entity_id,payload) "
        "VALUES(%s,%s,%s,'report_email_routine',%s,%s)",
        (
            f"report_email.{event}",
            actor.user_id,
            organization_id,
            str(routine_id),
            Jsonb(payload),
        ),
    )
    connection.execute(
        "INSERT INTO synergia.report_email_events "
        "(routine_id,organization_id,actor_id,revision,event_type,"
        "correlation_id,occurrence_id) "
        "VALUES(%s,%s,%s,%s,%s,%s,%s)",
        (
            routine_id,
            organization_id,
            actor.user_id,
            revision,
            event,
            actor.correlation_id,
            occurrence_id,
        ),
    )


class ReportEmailRepository:
    def __init__(self, database_url: str):
        self.database_url = database_url

    def _connect(self):
        return psycopg.connect(self.database_url, row_factory=dict_row)

    def save(
        self,
        actor: ActorContext,
        definition: ReportEmailRoutine,
        *,
        routine_id: UUID | None = None,
        expected_revision: int | None = None,
        check_recipients: bool = True,
    ):
        definition = ReportEmailRoutine.model_validate(definition.model_dump())
        org = definition.organization_id
        next_run_at = compute_next_routine_run_at(definition)
        with self._connect() as connection:
            _authorize(
                connection,
                actor,
                org,
                definition,
                check_recipients=check_recipients,
            )
            if routine_id is None:
                if expected_revision is not None:
                    raise ApiError(
                        409, "report_email_revision_conflict", "Revisão incompatível"
                    )
                routine_id, revision = uuid4(), 1
                connection.execute(
                    "INSERT INTO synergia.report_email_routines "
                    "(id,organization_id,created_by,current_revision,next_run_at) "
                    "VALUES(%s,%s,%s,1,%s)",
                    (routine_id, org, actor.user_id, next_run_at),
                )
            else:
                row = connection.execute(
                    "SELECT current_revision FROM synergia.report_email_routines "
                    "WHERE id=%s AND organization_id=%s FOR UPDATE",
                    (routine_id, org),
                ).fetchone()
                if row is None:
                    raise ApiError(
                        404, "report_email_routine_not_found", "Rotina não encontrada"
                    )
                if (
                    type(expected_revision) is not int
                    or expected_revision != row["current_revision"]
                ):
                    raise ApiError(
                        409,
                        "report_email_revision_conflict",
                        "A configuração foi alterada",
                    )
                revision = expected_revision + 1
                # Nothing transmitted can be recalled; only pre-send work stops.
                connection.execute(
                    "UPDATE synergia.report_email_occurrences "
                    "SET state='cancelled',failure_code='configuration_changed', "
                    "updated_at=now() WHERE routine_id=%s "
                    "AND state IN('queued','generating','ready')",
                    (routine_id,),
                )
                if connection.execute(
                    "SELECT 1 FROM synergia.report_email_occurrences "
                    "WHERE routine_id=%s AND failure_code='configuration_changed' "
                    "AND revision=%s LIMIT 1",
                    (routine_id, expected_revision),
                ).fetchone():
                    _event(
                        connection,
                        actor,
                        routine_id,
                        org,
                        expected_revision,
                        "pending_cancelled",
                    )
                connection.execute(
                    "UPDATE synergia.report_email_routines "
                    "SET current_revision=%s,next_run_at=%s,updated_at=now() "
                    "WHERE id=%s",
                    (revision, next_run_at, routine_id),
                )
            connection.execute(
                "INSERT INTO synergia.report_email_revisions "
                "(routine_id,organization_id,revision,configured_by,definition) "
                "VALUES(%s,%s,%s,%s,%s)",
                (
                    routine_id,
                    org,
                    revision,
                    actor.user_id,
                    Jsonb(definition.model_dump(mode="json")),
                ),
            )
            _event(connection, actor, routine_id, org, revision, "configuration_saved")
        return {
            "id": routine_id,
            "revision": revision,
            "organization_id": org,
            "next_run_at": next_run_at,
        }

    def reserve(
        self,
        actor: ActorContext,
        routine_id: UUID,
        *,
        request_id: UUID,
        reference: datetime,
        test_send: bool = False,
        preview_id: UUID | None = None,
    ):
        if not isinstance(request_id, UUID) or reference.tzinfo is None:
            raise ValueError("Invalid reservation")
        if preview_id is not None and not isinstance(preview_id, UUID):
            raise ValueError("Invalid preview_id")
        try:
            with self._connect() as connection:
                row = connection.execute(
                    "SELECT r.organization_id,r.current_revision,v.definition "
                    "FROM synergia.report_email_routines r "
                    "JOIN synergia.report_email_revisions v "
                    "ON v.routine_id=r.id AND v.revision=r.current_revision "
                    "WHERE r.id=%s FOR UPDATE OF r",
                    (routine_id,),
                ).fetchone()
                if row is None:
                    raise ApiError(
                        404, "report_email_routine_not_found", "Rotina não encontrada"
                    )
                definition = ReportEmailRoutine.model_validate(row["definition"])
                _authorize(connection, actor, row["organization_id"], definition)
                existing = connection.execute(
                    "SELECT * FROM synergia.report_email_occurrences "
                    "WHERE request_id=%s",
                    (request_id,),
                ).fetchone()
                if existing:
                    if (
                        existing["routine_id"] != routine_id
                        or existing["requested_by"] != actor.user_id
                        or existing.get("preview_id") != preview_id
                    ):
                        raise ApiError(
                            409,
                            "report_email_request_conflict",
                            "Solicitação incompatível",
                        )
                    persisted_test = bool(
                        connection.execute(
                            """
                            SELECT 1 FROM synergia.identity_access_events
                            WHERE event_key = 'report_email.occurrence_reserved'
                              AND entity_id = %s
                              AND payload->>'occurrence_id' = %s
                              AND COALESCE((payload->>'test_send')::boolean, false)
                            LIMIT 1
                            """,
                            (str(routine_id), str(existing["id"])),
                        ).fetchone()
                    )
                    if bool(test_send) != persisted_test:
                        raise ApiError(
                            409,
                            "report_email_request_conflict",
                            "Solicitação incompatível com o modo de envio anterior",
                        )
                    return {**dict(existing), "is_test": persisted_test}
                if preview_id is not None:
                    preview = connection.execute(
                        "SELECT * FROM synergia.report_email_previews "
                        "WHERE id=%s AND organization_id=%s FOR SHARE",
                        (preview_id, row["organization_id"]),
                    ).fetchone()
                    if (
                        preview is None
                        or preview["routine_id"] != routine_id
                        or preview["requested_by"] != actor.user_id
                    ):
                        raise ApiError(
                            409,
                            "report_email_preview_invalid",
                            "Prévia inválida ou indisponível; gere uma nova prévia",
                        )
                    if preview["revision"] != row["current_revision"]:
                        raise ApiError(
                            409,
                            "report_email_preview_stale",
                            "A rotina foi alterada após a prévia; gere uma nova prévia",
                        )
                    if preview["expires_at"] <= datetime.now(UTC):
                        raise ApiError(
                            409,
                            "report_email_preview_expired",
                            "A prévia expirou; gere uma nova prévia antes de enviar",
                        )
                    already_used = connection.execute(
                        "SELECT 1 FROM synergia.report_email_occurrences "
                        "WHERE preview_id=%s LIMIT 1",
                        (preview_id,),
                    ).fetchone()
                    if already_used is not None:
                        raise ApiError(
                            409,
                            "report_email_preview_already_used",
                            "Esta prévia já foi utilizada; gere uma nova prévia",
                        )
                    preview_atts = connection.execute(
                        "SELECT report_type, content, content_hash "
                        "FROM synergia.report_email_preview_attachments "
                        "WHERE preview_id=%s AND organization_id=%s",
                        (preview_id, row["organization_id"]),
                    ).fetchall()
                    expected_types = {s.report_type for s in definition.reports}
                    if (
                        preview["export_format"] != definition.export_format
                        or len(preview_atts) != len(definition.reports)
                        or {a["report_type"] for a in preview_atts} != expected_types
                        or any(
                            hashlib.sha256(bytes(a["content"])).hexdigest()
                            != a["content_hash"]
                            for a in preview_atts
                        )
                    ):
                        raise ApiError(
                            409,
                            "report_email_preview_invalid",
                            "Pacote da prévia inválido; gere uma nova prévia",
                        )
                    reference = preview["reference_at"]
                    start = preview["period_start"]
                    end = preview["period_end"]
                else:
                    start, end = report_window(
                        reference, definition.lookback_days, definition.timezone
                    )
                occurrence_id = preview_id if preview_id is not None else uuid4()
                occurrence = connection.execute(
                    "INSERT INTO synergia.report_email_occurrences "
                    "(id,routine_id,organization_id,revision,requested_by,request_id,"
                    "trigger_type,scheduled_at,period_start,period_end,preview_id) "
                    "VALUES(%s,%s,%s,%s,%s,%s,'manual',%s,%s,%s,%s) RETURNING *",
                    (
                        occurrence_id,
                        routine_id,
                        row["organization_id"],
                        row["current_revision"],
                        actor.user_id,
                        request_id,
                        reference,
                        start,
                        end,
                        preview_id,
                    ),
                ).fetchone()
                event_details = {"test_send": bool(test_send)}
                if preview_id is not None:
                    event_details["preview_id"] = str(preview_id)
                _event(
                    connection,
                    actor,
                    routine_id,
                    row["organization_id"],
                    row["current_revision"],
                    "occurrence_reserved",
                    occurrence_id=occurrence["id"],
                    details=event_details,
                )
                return {**dict(occurrence), "is_test": bool(test_send)}
        except UniqueViolation as error:
            if (
                getattr(error, "diag", None)
                and error.diag.constraint_name
                == "report_email_occurrences_preview_once"
            ):
                raise ApiError(
                    409,
                    "report_email_preview_already_used",
                    "Esta prévia já foi utilizada; gere uma nova prévia",
                ) from None
            raise ApiError(
                409,
                "report_email_occurrence_active",
                "Existe uma ocorrência ativa ou incerta",
            ) from None

    def _authorized_org_ids(
        self, connection: psycopg.Connection, actor: ActorContext
    ) -> list[UUID]:
        rows = connection.execute(
            "SELECT id FROM synergia.iam_organizations "
            "WHERE is_active ORDER BY display_name, id"
        ).fetchall()
        return [
            row["id"]
            for row in rows
            if all(actor.allows(key, row["id"]) for key in REQUIRED_PERMISSIONS)
        ]

    def list_authorized_organizations(self, actor: ActorContext) -> list[dict]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id, organization_code, display_name "
                "FROM synergia.iam_organizations WHERE is_active "
                "ORDER BY display_name, organization_code"
            ).fetchall()
        return [
            {
                "id": row["id"],
                "organization_code": row["organization_code"],
                "display_name": row["display_name"],
            }
            for row in rows
            if all(actor.allows(key, row["id"]) for key in REQUIRED_PERMISSIONS)
        ]

    def list_recipients(self, actor: ActorContext, organization_id: UUID) -> list[dict]:
        require_report_email_access(actor, organization_id)
        with self._connect() as connection:
            org = connection.execute(
                "SELECT 1 FROM synergia.iam_organizations WHERE id=%s AND is_active",
                (organization_id,),
            ).fetchone()
            if org is None:
                raise ApiError(
                    404, "report_email_routine_not_found", "Rotina não encontrada"
                )
            rows = connection.execute(
                """
                SELECT normalized_email, authorized_at
                FROM synergia.report_email_recipients
                WHERE organization_id = %s AND disabled_at IS NULL
                ORDER BY normalized_email
                """,
                (organization_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def authorize_recipient(
        self, actor: ActorContext, organization_id: UUID, email: str
    ) -> dict:
        if None not in actor.scopes_for("access.admin"):
            raise ApiError(403, "access_denied", "Ação administrativa não autorizada")
        try:
            normalized = normalize_smtp_mailbox(email)
        except ValueError as exc:
            raise ApiError(
                422, "report_email_recipient_invalid", "E-mail inválido"
            ) from exc
        with self._connect() as connection:
            org = connection.execute(
                "SELECT 1 FROM synergia.iam_organizations WHERE id=%s AND is_active",
                (organization_id,),
            ).fetchone()
            if org is None:
                raise ApiError(
                    404, "report_email_routine_not_found", "Rotina não encontrada"
                )
            row = connection.execute(
                """
                INSERT INTO synergia.report_email_recipients (
                    organization_id, normalized_email, authorized_by,
                    authorized_at, disabled_at
                )
                VALUES (%s, %s, %s, now(), NULL)
                ON CONFLICT (organization_id, normalized_email)
                DO UPDATE SET authorized_by = EXCLUDED.authorized_by,
                              authorized_at = now(),
                              disabled_at = NULL
                RETURNING normalized_email, authorized_at
                """,
                (organization_id, normalized, actor.user_id),
            ).fetchone()
            recipient_ref = hashlib.sha256(
                f"{organization_id}:{normalized}".encode()
            ).hexdigest()
            connection.execute(
                """
                INSERT INTO synergia.identity_access_events (
                    event_key, actor_user_id, organization_id,
                    entity_type, entity_id, payload, correlation_id
                )
                VALUES (
                    'report_email.recipient_authorized', %s, %s,
                    'report_email_recipient', %s, %s, %s
                )
                """,
                (
                    actor.user_id,
                    organization_id,
                    recipient_ref,
                    Jsonb({"recipient_ref": recipient_ref}),
                    actor.correlation_id,
                ),
            )
        return dict(row)

    def revoke_recipient(
        self, actor: ActorContext, organization_id: UUID, email: str
    ) -> dict:
        if None not in actor.scopes_for("access.admin"):
            raise ApiError(403, "access_denied", "Ação administrativa não autorizada")
        try:
            normalized = normalize_smtp_mailbox(email)
        except ValueError as exc:
            raise ApiError(
                422, "report_email_recipient_invalid", "E-mail inválido"
            ) from exc
        with self._connect() as connection:
            row = connection.execute(
                """
                UPDATE synergia.report_email_recipients
                SET disabled_at = now()
                WHERE organization_id = %s
                  AND normalized_email = %s
                  AND disabled_at IS NULL
                RETURNING normalized_email, disabled_at
                """,
                (organization_id, normalized),
            ).fetchone()
            if row is None:
                raise ApiError(
                    404,
                    "report_email_recipient_not_found",
                    "Destinatário não encontrado",
                )
            recipient_ref = hashlib.sha256(
                f"{organization_id}:{normalized}".encode()
            ).hexdigest()
            connection.execute(
                """
                INSERT INTO synergia.identity_access_events (
                    event_key, actor_user_id, organization_id,
                    entity_type, entity_id, payload, correlation_id
                )
                VALUES (
                    'report_email.recipient_revoked', %s, %s,
                    'report_email_recipient', %s, %s, %s
                )
                """,
                (
                    actor.user_id,
                    organization_id,
                    recipient_ref,
                    Jsonb({"recipient_ref": recipient_ref}),
                    actor.correlation_id,
                ),
            )
        return dict(row)

    def _hydrate_routine(self, row: dict) -> dict:
        definition = ReportEmailRoutine.model_validate(row["definition"])
        latest = None
        if row.get("latest_occurrence_id") is not None:
            latest = {
                "id": row["latest_occurrence_id"],
                "state": row["latest_state"],
                "trigger_type": row["latest_trigger_type"],
                "revision": row["latest_revision"],
                "scheduled_at": row["latest_scheduled_at"],
                "period_start": row["latest_period_start"],
                "period_end": row["latest_period_end"],
                "failure_code": row["latest_failure_code"],
                "delivery_id": row["latest_delivery_id"],
                "updated_at": row["latest_updated_at"],
            }
        return {
            "id": row["id"],
            "organization_id": row["organization_id"],
            "organization_name": row["organization_name"],
            "organization_code": row["organization_code"],
            "current_revision": row["current_revision"],
            "next_run_at": row["next_run_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "definition": definition.model_dump(mode="json"),
            "latest_occurrence": latest,
        }

    def list_routines(
        self,
        actor: ActorContext,
        *,
        organization_id: UUID | None = None,
        page: int = 1,
        page_size: int = 25,
    ) -> dict:
        offset = (page - 1) * page_size
        with self._connect() as connection:
            if organization_id is not None:
                require_report_email_access(actor, organization_id)
                org_ids = [organization_id]
            else:
                org_ids = self._authorized_org_ids(connection, actor)
            if not org_ids:
                return {"items": [], "total": 0, "page": page, "page_size": page_size}
            total = connection.execute(
                "SELECT count(*) AS total FROM synergia.report_email_routines "
                "WHERE organization_id = ANY(%s)",
                (org_ids,),
            ).fetchone()["total"]
            rows = connection.execute(
                """
                SELECT r.id, r.organization_id, r.current_revision, r.next_run_at,
                       r.created_at, r.updated_at, v.definition,
                       iam.display_name AS organization_name,
                       iam.organization_code,
                       occ.id AS latest_occurrence_id,
                       occ.state AS latest_state,
                       occ.trigger_type AS latest_trigger_type,
                       occ.revision AS latest_revision,
                       occ.scheduled_at AS latest_scheduled_at,
                       occ.period_start AS latest_period_start,
                       occ.period_end AS latest_period_end,
                       occ.failure_code AS latest_failure_code,
                       occ.delivery_id AS latest_delivery_id,
                       occ.updated_at AS latest_updated_at
                FROM synergia.report_email_routines r
                JOIN synergia.report_email_revisions v
                  ON v.routine_id = r.id AND v.revision = r.current_revision
                JOIN synergia.iam_organizations iam ON iam.id = r.organization_id
                LEFT JOIN LATERAL (
                    SELECT o.* FROM synergia.report_email_occurrences o
                    WHERE o.routine_id = r.id
                    ORDER BY o.created_at DESC, o.id DESC
                    LIMIT 1
                ) occ ON true
                WHERE r.organization_id = ANY(%s)
                ORDER BY r.updated_at DESC, r.id DESC
                LIMIT %s OFFSET %s
                """,
                (org_ids, page_size, offset),
            ).fetchall()
        return {
            "items": [self._hydrate_routine(row) for row in rows],
            "total": total,
            "page": page,
            "page_size": page_size,
        }

    def get_routine(self, actor: ActorContext, routine_id: UUID) -> dict:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT r.id, r.organization_id, r.current_revision, r.next_run_at,
                       r.created_at, r.updated_at, v.definition,
                       iam.display_name AS organization_name,
                       iam.organization_code,
                       occ.id AS latest_occurrence_id,
                       occ.state AS latest_state,
                       occ.trigger_type AS latest_trigger_type,
                       occ.revision AS latest_revision,
                       occ.scheduled_at AS latest_scheduled_at,
                       occ.period_start AS latest_period_start,
                       occ.period_end AS latest_period_end,
                       occ.failure_code AS latest_failure_code,
                       occ.delivery_id AS latest_delivery_id,
                       occ.updated_at AS latest_updated_at
                FROM synergia.report_email_routines r
                JOIN synergia.report_email_revisions v
                  ON v.routine_id = r.id AND v.revision = r.current_revision
                JOIN synergia.iam_organizations iam ON iam.id = r.organization_id
                LEFT JOIN LATERAL (
                    SELECT o.* FROM synergia.report_email_occurrences o
                    WHERE o.routine_id = r.id
                    ORDER BY o.created_at DESC, o.id DESC
                    LIMIT 1
                ) occ ON true
                WHERE r.id = %s
                """,
                (routine_id,),
            ).fetchone()
            if row is None:
                raise ApiError(
                    404, "report_email_routine_not_found", "Rotina não encontrada"
                )
            require_report_email_access(actor, row["organization_id"])
            return self._hydrate_routine(row)

    def toggle_routine(
        self,
        actor: ActorContext,
        routine_id: UUID,
        *,
        enabled: bool,
        expected_revision: int,
    ) -> dict:
        current = self.get_routine(actor, routine_id)
        updated_def = ReportEmailRoutine.model_validate(
            {**current["definition"], "enabled": enabled}
        )
        # Pausing is a safety control and must succeed even after recipient revocation.
        return self.save(
            actor,
            updated_def,
            routine_id=routine_id,
            expected_revision=expected_revision,
            check_recipients=bool(enabled),
        )

    def list_occurrences(
        self,
        actor: ActorContext,
        routine_id: UUID,
        *,
        page: int = 1,
        page_size: int = 25,
    ) -> dict:
        offset = (page - 1) * page_size
        with self._connect() as connection:
            routine = connection.execute(
                "SELECT organization_id FROM synergia.report_email_routines "
                "WHERE id=%s",
                (routine_id,),
            ).fetchone()
            if routine is None or not actor.allows(
                "report.read", routine["organization_id"]
            ):
                raise ApiError(
                    404, "report_email_routine_not_found", "Rotina não encontrada"
                )
            total = connection.execute(
                "SELECT count(*) AS total FROM synergia.report_email_occurrences "
                "WHERE routine_id = %s",
                (routine_id,),
            ).fetchone()["total"]
            rows = connection.execute(
                """
                SELECT o.id, o.routine_id, o.organization_id, o.revision,
                       o.trigger_type, o.scheduled_at, o.period_start, o.period_end,
                       o.state, o.failure_code, o.delivery_id,
                       o.created_at, o.updated_at,
                       EXISTS (
                           SELECT 1 FROM synergia.identity_access_events e
                           WHERE e.event_key = 'report_email.occurrence_reserved'
                             AND e.entity_id = o.routine_id::text
                             AND e.payload->>'occurrence_id' = o.id::text
                             AND COALESCE((e.payload->>'test_send')::boolean, false)
                       ) AS is_test
                FROM synergia.report_email_occurrences o
                WHERE o.routine_id = %s
                ORDER BY o.created_at DESC, o.id DESC
                LIMIT %s OFFSET %s
                """,
                (routine_id, page_size, offset),
            ).fetchall()
            occ_ids = [row["id"] for row in rows]
            attachments_by_occ: dict[UUID, list[dict]] = {}
            if occ_ids:
                att_rows = connection.execute(
                    """
                    SELECT occurrence_id, report_version_id, report_type, filename,
                           media_type, octet_length(content) AS size_bytes, content_hash
                    FROM synergia.report_email_attachments
                    WHERE occurrence_id = ANY(%s)
                    ORDER BY report_type
                    """,
                    (occ_ids,),
                ).fetchall()
                for att in att_rows:
                    attachments_by_occ.setdefault(att["occurrence_id"], []).append(
                        {
                            "report_version_id": att["report_version_id"],
                            "report_type": att["report_type"],
                            "filename": att["filename"],
                            "media_type": att["media_type"],
                            "size_bytes": att["size_bytes"],
                            "sha256": att["content_hash"],
                        }
                    )
        items = [
            {**dict(row), "attachments": attachments_by_occ.get(row["id"], [])}
            for row in rows
        ]
        return {"items": items, "total": total, "page": page, "page_size": page_size}

    def get_attachment(
        self,
        actor: ActorContext,
        routine_id: UUID,
        occurrence_id: UUID,
        report_type: str,
    ) -> dict:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT a.filename, a.media_type, a.content, a.content_hash,
                       o.organization_id
                FROM synergia.report_email_attachments a
                JOIN synergia.report_email_occurrences o ON o.id = a.occurrence_id
                WHERE o.routine_id = %s AND a.occurrence_id = %s AND a.report_type = %s
                """,
                (routine_id, occurrence_id, report_type),
            ).fetchone()
            if row is None:
                raise ApiError(
                    404, "report_email_attachment_not_found", "Anexo não encontrado"
                )
            require_report_email_access(actor, row["organization_id"])
        return {
            "filename": row["filename"],
            "media_type": row["media_type"],
            "content": bytes(row["content"]),
            "sha256": row["content_hash"],
        }
