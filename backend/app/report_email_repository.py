"""Authorized routine/revision storage, without scheduling or generation."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import psycopg
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.authorization import ActorContext, AuthorizationRepository
from app.errors import ApiError
from app.report_email_contracts import (
    REQUIRED_PERMISSIONS,
    ReportEmailRoutine,
    report_window,
    require_report_email_access,
)


def _authorize(connection, actor, organization_id, definition):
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
    ):
        definition = ReportEmailRoutine.model_validate(definition.model_dump())
        org = definition.organization_id
        with self._connect() as connection:
            _authorize(connection, actor, org, definition)
            if routine_id is None:
                if expected_revision is not None:
                    raise ApiError(
                        409, "report_email_revision_conflict", "Revisão incompatível"
                    )
                routine_id, revision = uuid4(), 1
                connection.execute(
                    "INSERT INTO synergia.report_email_routines "
                    "(id,organization_id,created_by,current_revision) "
                    "VALUES(%s,%s,%s,1)",
                    (routine_id, org, actor.user_id),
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
                    "SET current_revision=%s,next_run_at=NULL,updated_at=now() "
                    "WHERE id=%s",
                    (revision, routine_id),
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
        return {"id": routine_id, "revision": revision, "organization_id": org}

    def reserve(
        self,
        actor: ActorContext,
        routine_id: UUID,
        *,
        request_id: UUID,
        reference: datetime,
    ):
        if not isinstance(request_id, UUID) or reference.tzinfo is None:
            raise ValueError("Invalid reservation")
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
                    ):
                        raise ApiError(
                            409,
                            "report_email_request_conflict",
                            "Solicitação incompatível",
                        )
                    return existing
                start, end = report_window(
                    reference, definition.lookback_days, definition.timezone
                )
                occurrence = connection.execute(
                    "INSERT INTO synergia.report_email_occurrences "
                    "(id,routine_id,organization_id,revision,requested_by,request_id,"
                    "trigger_type,scheduled_at,period_start,period_end) "
                    "VALUES(%s,%s,%s,%s,%s,%s,'manual',%s,%s,%s) RETURNING *",
                    (
                        uuid4(),
                        routine_id,
                        row["organization_id"],
                        row["current_revision"],
                        actor.user_id,
                        request_id,
                        reference,
                        start,
                        end,
                    ),
                ).fetchone()
                _event(
                    connection,
                    actor,
                    routine_id,
                    row["organization_id"],
                    row["current_revision"],
                    "occurrence_reserved",
                )
                return occurrence
        except UniqueViolation:
            raise ApiError(
                409,
                "report_email_occurrence_active",
                "Existe uma ocorrência ativa ou incerta",
            ) from None
