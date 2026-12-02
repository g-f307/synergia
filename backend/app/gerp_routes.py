"""Authorized endpoints for GERP OQC WIP Check scheduling, progress, and holds."""

from __future__ import annotations

import os
import re
from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.authorization import ActorContext, require_permission
from app.errors import ApiError, ErrorResponse
from app.gerp_rpa_contract import CODE, DEFAULT_RESPONSIBILITIES
from app.gerp_rpa_repository import GerpRpaRepository
from app.imports import OrganizationOptionResponse

router = APIRouter(prefix="/integrations/gerp", tags=["GERP"])
ERRORS = {code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422, 503)}
DAILY_TIME_RE = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


def get_gerp_repository() -> GerpRpaRepository:
    url = os.getenv("DATABASE_URL", "")
    if not url:
        raise ApiError(
            503, "gerp_storage_unavailable", "Armazenamento do GERP indisponível"
        )
    return GerpRpaRepository(url)


def require_gerp_executor() -> None:
    if os.getenv("GERP_RPA_ENABLED", "false").strip().lower() != "true":
        raise ApiError(503, "gerp_rpa_disabled", "Executor GERP desabilitado")


Repository = Annotated[GerpRpaRepository, Depends(get_gerp_repository)]
Reader = Annotated[ActorContext, Depends(require_permission("import.read"))]
Creator = Annotated[ActorContext, Depends(require_permission("import.create"))]


class GerpScheduleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    organization_id: UUID
    enabled: bool
    timezone: str = Field(default="America/Manaus", min_length=1, max_length=100)
    daily_time: str = Field(default="08:00")
    lookback_days: int = Field(default=1, ge=1, le=366)
    responsibilities: list[str] = Field(
        default_factory=lambda: list(DEFAULT_RESPONSIBILITIES), min_length=1
    )

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("Fuso horário inválido") from exc
        return value

    @field_validator("daily_time")
    @classmethod
    def valid_daily_time(cls, value: str) -> str:
        if not DAILY_TIME_RE.fullmatch(value):
            raise ValueError("Use HH:MM no formato 24h")
        return value

    @field_validator("responsibilities")
    @classmethod
    def valid_responsibilities(cls, value: list[str]) -> list[str]:
        normalized = sorted({item.strip().upper() for item in value if item.strip()})
        if not normalized or any(not CODE.fullmatch(code) for code in normalized):
            raise ValueError("Informe códigos válidos no formato NWn")
        return normalized


class GerpManualRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    organization_id: UUID
    from_date: date | None = None
    to_date: date | None = None

    @model_validator(mode="after")
    def valid_range(self) -> GerpManualRunRequest:
        if self.from_date and self.to_date and self.from_date > self.to_date:
            raise ValueError("A data inicial deve ser anterior ou igual à data final")
        return self


class GerpCancelRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    organization_id: UUID


class GerpRunSummary(BaseModel):
    id: UUID
    organization_id: UUID
    trigger_type: Literal["scheduled", "manual"]
    scheduled_day: date
    from_date: date
    to_date: date
    responsibilities: list[str]
    state: Literal[
        "queued", "collecting", "publishing", "completed", "failed", "cancelled"
    ]
    stage: str
    progress_percent: int
    current_organization: str | None = None
    completed_organizations: int
    total_organizations: int
    attempts: int
    error_code: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    updated_at: datetime
    result_status: str | None = None
    total_records: int | None = None


class GerpSyncStatusResponse(BaseModel):
    organization_id: UUID
    enabled: bool
    timezone: str
    daily_time: str
    lookback_days: int
    responsibilities: list[str]
    next_run_at: datetime | None = None
    updated_at: datetime | None = None
    can_manage: bool
    can_read_holds: bool
    active_run: GerpRunSummary | None = None
    latest_run: GerpRunSummary | None = None
    recent_runs: list[GerpRunSummary]


class GerpWipCheckResponse(BaseModel):
    id: UUID
    organization_id: UUID
    trigger_type: Literal["scheduled", "manual"]
    scheduled_day: date
    from_date: date
    to_date: date
    responsibilities: list[str]
    state: Literal[
        "queued", "collecting", "publishing", "completed", "failed", "cancelled"
    ]
    stage: str
    progress_percent: int
    current_organization: str | None = None
    completed_organizations: int
    total_organizations: int
    attempts: int
    error_code: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    updated_at: datetime
    result: dict[str, Any] | None = None
    page: int
    page_size: int


@router.get(
    "/organizations",
    response_model=list[OrganizationOptionResponse],
    responses=ERRORS,
    summary="Listar organizações autorizadas para a integração GERP",
)
def list_organizations(actor: Reader, repo: Repository):
    return repo.list_organizations(actor)


@router.get(
    "/sync",
    response_model=GerpSyncStatusResponse,
    responses=ERRORS,
    summary="Consultar agendamento, progresso real e histórico da coleta GERP",
)
def get_sync_status(organization_id: UUID, actor: Reader, repo: Repository):
    if not actor.allows("import.read", organization_id):
        raise ApiError(404, "gerp_organization_not_found", "Organização não encontrada")
    return repo.get_sync_status(organization_id, actor)


@router.put(
    "/sync",
    response_model=GerpSyncStatusResponse,
    responses=ERRORS,
    summary="Configurar agendamento diário da coleta GERP",
)
def configure_sync(body: GerpScheduleRequest, actor: Creator, repo: Repository):
    if not actor.allows("import.create", body.organization_id):
        raise ApiError(404, "gerp_organization_not_found", "Organização não encontrada")
    if body.enabled:
        require_gerp_executor()
    return repo.upsert_schedule(
        body.organization_id,
        actor,
        enabled=body.enabled,
        timezone=body.timezone,
        daily_time=body.daily_time,
        lookback_days=body.lookback_days,
        responsibilities=body.responsibilities,
    )


@router.post(
    "/sync/run",
    status_code=202,
    response_model=GerpSyncStatusResponse,
    responses=ERRORS,
    summary="Solicitar execução manual imediata da automação GERP",
)
def trigger_manual_run(body: GerpManualRunRequest, actor: Creator, repo: Repository):
    if not actor.allows("import.create", body.organization_id):
        raise ApiError(404, "gerp_organization_not_found", "Organização não encontrada")
    require_gerp_executor()
    return repo.enqueue_manual_run(
        body.organization_id,
        actor,
        from_date=body.from_date,
        to_date=body.to_date,
    )


@router.post(
    "/sync/cancel",
    response_model=GerpSyncStatusResponse,
    responses=ERRORS,
    summary="Cancelar execução ativa da automação GERP sem salvar dados",
)
def cancel_active_run(body: GerpCancelRunRequest, actor: Creator, repo: Repository):
    if not actor.allows("import.create", body.organization_id):
        raise ApiError(404, "gerp_organization_not_found", "Organização não encontrada")
    return repo.cancel_active_run(body.organization_id, actor)


@router.get(
    "/wip-check",
    response_model=GerpWipCheckResponse,
    responses=ERRORS,
    summary="Consultar resultado paginado do OQC WIP Check do GERP",
)
def get_wip_check(
    organization_id: UUID,
    actor: Reader,
    repo: Repository,
    run_id: UUID | None = None,
    scheduled_day: date | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
):
    if not actor.allows("import.read", organization_id):
        raise ApiError(404, "gerp_collection_not_found", "Coleta GERP não encontrada")
    return repo.get_wip_check(
        organization_id,
        run_id=run_id,
        scheduled_day=scheduled_day,
        page=page,
        page_size=page_size,
        include_holds=actor.allows("business.read", organization_id),
    )
