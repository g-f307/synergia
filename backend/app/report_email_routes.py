"""Authorized API for managing, previewing, and auditing report email routines."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.authorization import (
    ActorContext,
    require_global_permission,
    require_permission,
)
from app.errors import ApiError, ErrorResponse
from app.imports import OrganizationOptionResponse
from app.report_email_contracts import ReportEmailRoutine, ReportEmailSelection
from app.report_email_pipeline import ReportEmailPipeline
from app.report_email_repository import ReportEmailRepository

router = APIRouter(prefix="/reports/schedules", tags=["Reports"])
ERRORS = {code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422, 503)}


def get_report_email_repository() -> ReportEmailRepository:
    url = os.getenv("DATABASE_URL", "")
    if not url:
        raise ApiError(
            503,
            "report_email_storage_unavailable",
            "Armazenamento de rotinas indisponível",
        )
    return ReportEmailRepository(url)


def get_report_email_pipeline() -> ReportEmailPipeline:
    url = os.getenv("DATABASE_URL", "")
    if not url:
        raise ApiError(
            503,
            "report_email_storage_unavailable",
            "Armazenamento de rotinas indisponível",
        )
    public_base_url = os.getenv("EMAIL_REPORT_PUBLIC_BASE_URL", "").strip()
    if not public_base_url:
        raise ApiError(
            503,
            "report_email_configuration_invalid",
            "EMAIL_REPORT_PUBLIC_BASE_URL não configurada",
        )
    try:
        return ReportEmailPipeline(url, public_base_url=public_base_url)
    except ValueError as exc:
        raise ApiError(
            503,
            "report_email_configuration_invalid",
            "URL pública de relatórios inválida",
        ) from exc


def require_report_schedule_manager(
    actor: Annotated[
        ActorContext, Depends(require_permission("report.schedule.manage"))
    ],
    _read: Annotated[ActorContext, Depends(require_permission("report.read"))],
    _generate: Annotated[ActorContext, Depends(require_permission("report.generate"))],
    _export: Annotated[ActorContext, Depends(require_permission("report.export"))],
) -> ActorContext:
    return actor


Repository = Annotated[ReportEmailRepository, Depends(get_report_email_repository)]
Pipeline = Annotated[ReportEmailPipeline, Depends(get_report_email_pipeline)]
Manager = Annotated[ActorContext, Depends(require_report_schedule_manager)]
Admin = Annotated[ActorContext, Depends(require_global_permission("access.admin"))]
Reader = Annotated[ActorContext, Depends(require_permission("report.read"))]


class RecipientMutationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    organization_id: UUID
    email: str = Field(min_length=3, max_length=254)


class RecipientResponse(BaseModel):
    normalized_email: str
    authorized_at: datetime


class RevokedRecipientResponse(BaseModel):
    normalized_email: str
    disabled_at: datetime


class RoutineUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    organization_id: UUID
    enabled: bool = False
    timezone: str = Field(default="America/Manaus", max_length=100)
    daily_time: str = Field(default="08:00")
    frequency: Literal["daily", "weekly"] = "daily"
    weekdays: list[int] = Field(default_factory=list)
    lookback_days: int = Field(default=7, ge=1, le=366, strict=True)
    stale_after_hours: int = Field(default=48, ge=1, le=168, strict=True)
    reports: list[ReportEmailSelection] = Field(min_length=1, max_length=2)
    export_format: Literal["csv", "json"] = "csv"
    to: list[str] = Field(min_length=1, max_length=20)
    cc: list[str] = Field(min_length=1, max_length=20)
    empty_policy: Literal["skip", "send_empty"] = "skip"
    incomplete_policy: Literal["block", "send_with_warning"] = "block"
    expected_revision: int | None = None

    @model_validator(mode="after")
    def validate_domain_contract(self) -> RoutineUpsertRequest:
        ReportEmailRoutine.model_validate(
            self.model_dump(exclude={"expected_revision"})
        )
        return self

    def to_routine(self) -> ReportEmailRoutine:
        return ReportEmailRoutine.model_validate(
            self.model_dump(exclude={"expected_revision"})
        )


class RoutineToggleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool
    expected_revision: int = Field(ge=1, strict=True)


class RoutinePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference_at: datetime | None = None


class RoutineRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    reference_at: datetime | None = None
    test_send: bool = False
    preview_id: UUID | None = None


class OccurrenceAttachmentResponse(BaseModel):
    report_version_id: UUID
    report_type: Literal["workorder_consolidated", "oqc_summary"]
    filename: str
    media_type: str
    size_bytes: int
    sha256: str


class RoutineLatestOccurrenceResponse(BaseModel):
    id: UUID
    state: str
    trigger_type: Literal["manual", "scheduled"]
    revision: int
    scheduled_at: datetime
    period_start: datetime
    period_end: datetime
    failure_code: str | None = None
    delivery_id: UUID | None = None
    updated_at: datetime


class RoutineResponse(BaseModel):
    id: UUID
    organization_id: UUID
    organization_name: str
    organization_code: str
    current_revision: int
    next_run_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    definition: dict
    latest_occurrence: RoutineLatestOccurrenceResponse | None = None


class RoutinePageResponse(BaseModel):
    items: list[RoutineResponse]
    total: int
    page: int
    page_size: int


class RoutineSavedResponse(BaseModel):
    id: UUID
    revision: int
    organization_id: UUID
    next_run_at: datetime | None = None


class OccurrenceResponse(BaseModel):
    id: UUID
    routine_id: UUID
    organization_id: UUID
    revision: int
    trigger_type: Literal["manual", "scheduled"]
    scheduled_at: datetime
    period_start: datetime
    period_end: datetime
    state: str
    failure_code: str | None = None
    delivery_id: UUID | None = None
    created_at: datetime
    updated_at: datetime
    is_test: bool = False
    attachments: list[OccurrenceAttachmentResponse] = Field(default_factory=list)


class OccurrencePageResponse(BaseModel):
    items: list[OccurrenceResponse]
    total: int
    page: int
    page_size: int


class PreviewAttachmentResponse(BaseModel):
    report_type: Literal["workorder_consolidated", "oqc_summary"]
    filename: str
    media_type: str
    size_bytes: int
    sha256: str
    content_base64: str


class RoutinePreviewResponse(BaseModel):
    preview_id: UUID
    routine_id: UUID
    revision: int
    period_start: datetime
    period_end: datetime
    reference_at: datetime
    subject: str
    body: str
    html: str
    template_version: str
    warnings: list[str]
    to: list[str]
    cc: list[str]
    export_format: Literal["csv", "json"]
    attachments: list[PreviewAttachmentResponse]


class RoutineOptionsResponse(BaseModel):
    organizations: list[OrganizationOptionResponse]
    report_types: list[str]
    export_formats: list[str]
    empty_policies: list[str]
    incomplete_policies: list[str]


@router.get("/options", response_model=RoutineOptionsResponse, responses=ERRORS)
def get_schedule_options(actor: Manager, repo: Repository) -> RoutineOptionsResponse:
    orgs = repo.list_authorized_organizations(actor)
    return RoutineOptionsResponse(
        organizations=[OrganizationOptionResponse.model_validate(o) for o in orgs],
        report_types=["workorder_consolidated", "oqc_summary"],
        export_formats=["csv", "json"],
        empty_policies=["skip", "send_empty"],
        incomplete_policies=["block", "send_with_warning"],
    )


@router.get("/recipients", response_model=list[RecipientResponse], responses=ERRORS)
def list_authorized_recipients(
    organization_id: UUID, actor: Manager, repo: Repository
) -> list[RecipientResponse]:
    rows = repo.list_recipients(actor, organization_id)
    return [RecipientResponse.model_validate(row) for row in rows]


@router.post(
    "/recipients",
    status_code=201,
    response_model=RecipientResponse,
    responses=ERRORS,
)
def authorize_recipient(
    payload: RecipientMutationRequest, actor: Admin, repo: Repository
) -> RecipientResponse:
    row = repo.authorize_recipient(actor, payload.organization_id, payload.email)
    return RecipientResponse.model_validate(row)


@router.post(
    "/recipients/revoke",
    response_model=RevokedRecipientResponse,
    responses=ERRORS,
)
def revoke_recipient(
    payload: RecipientMutationRequest, actor: Admin, repo: Repository
) -> RevokedRecipientResponse:
    row = repo.revoke_recipient(actor, payload.organization_id, payload.email)
    return RevokedRecipientResponse.model_validate(row)


@router.get("", response_model=RoutinePageResponse, responses=ERRORS)
def list_routines(
    actor: Manager,
    repo: Repository,
    organization_id: UUID | None = None,
    page: int = Query(default=1, ge=1, le=500),
    page_size: int = Query(default=25, ge=1, le=100),
) -> RoutinePageResponse:
    data = repo.list_routines(
        actor, organization_id=organization_id, page=page, page_size=page_size
    )
    return RoutinePageResponse.model_validate(data)


@router.post(
    "",
    status_code=201,
    response_model=RoutineSavedResponse,
    responses=ERRORS,
)
def create_routine(
    payload: RoutineUpsertRequest, actor: Manager, repo: Repository
) -> RoutineSavedResponse:
    saved = repo.save(
        actor,
        payload.to_routine(),
        routine_id=None,
        expected_revision=payload.expected_revision,
    )
    return RoutineSavedResponse.model_validate(saved)


@router.get("/{routine_id}", response_model=RoutineResponse, responses=ERRORS)
def get_routine(routine_id: UUID, actor: Manager, repo: Repository) -> RoutineResponse:
    return RoutineResponse.model_validate(repo.get_routine(actor, routine_id))


@router.put("/{routine_id}", response_model=RoutineSavedResponse, responses=ERRORS)
def update_routine(
    routine_id: UUID,
    payload: RoutineUpsertRequest,
    actor: Manager,
    repo: Repository,
) -> RoutineSavedResponse:
    saved = repo.save(
        actor,
        payload.to_routine(),
        routine_id=routine_id,
        expected_revision=payload.expected_revision,
    )
    return RoutineSavedResponse.model_validate(saved)


@router.post(
    "/{routine_id}/toggle", response_model=RoutineSavedResponse, responses=ERRORS
)
def toggle_routine(
    routine_id: UUID,
    payload: RoutineToggleRequest,
    actor: Manager,
    repo: Repository,
) -> RoutineSavedResponse:
    saved = repo.toggle_routine(
        actor,
        routine_id,
        enabled=payload.enabled,
        expected_revision=payload.expected_revision,
    )
    return RoutineSavedResponse.model_validate(saved)


@router.post(
    "/{routine_id}/preview", response_model=RoutinePreviewResponse, responses=ERRORS
)
def preview_routine(
    routine_id: UUID,
    actor: Manager,
    pipeline: Pipeline,
    payload: RoutinePreviewRequest | None = None,
) -> RoutinePreviewResponse:
    ref = payload.reference_at if payload else None
    result = pipeline.preview(actor, routine_id, reference=ref)
    return RoutinePreviewResponse.model_validate(result)


@router.post(
    "/{routine_id}/run",
    status_code=202,
    response_model=OccurrenceResponse,
    responses=ERRORS,
)
def run_routine_now(
    routine_id: UUID,
    payload: RoutineRunRequest,
    actor: Manager,
    repo: Repository,
) -> OccurrenceResponse:
    reference = (payload.reference_at or datetime.now(UTC)).astimezone(UTC)
    occurrence = repo.reserve(
        actor,
        routine_id,
        request_id=payload.request_id,
        reference=reference,
        test_send=payload.test_send,
        preview_id=payload.preview_id,
    )
    return OccurrenceResponse.model_validate({**dict(occurrence), "attachments": []})


@router.get(
    "/{routine_id}/occurrences",
    response_model=OccurrencePageResponse,
    responses=ERRORS,
)
def list_routine_occurrences(
    routine_id: UUID,
    actor: Reader,
    repo: Repository,
    page: int = Query(default=1, ge=1, le=500),
    page_size: int = Query(default=25, ge=1, le=100),
) -> OccurrencePageResponse:
    data = repo.list_occurrences(actor, routine_id, page=page, page_size=page_size)
    return OccurrencePageResponse.model_validate(data)


@router.get(
    "/{routine_id}/occurrences/{occurrence_id}/attachments/{report_type}",
    responses=ERRORS,
)
def download_occurrence_attachment(
    routine_id: UUID,
    occurrence_id: UUID,
    report_type: Literal["workorder_consolidated", "oqc_summary"],
    actor: Manager,
    repo: Repository,
) -> Response:
    attachment = repo.get_attachment(actor, routine_id, occurrence_id, report_type)
    return Response(
        content=attachment["content"],
        media_type=attachment["media_type"],
        headers={
            "Content-Disposition": f'attachment; filename="{attachment["filename"]}"',
            "X-Content-Type-Options": "nosniff",
            "ETag": f'"{attachment["sha256"]}"',
        },
    )
