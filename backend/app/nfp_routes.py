"""Authorized asynchronous collection commands; external secrets stay backend-only."""

from __future__ import annotations

import os
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from app.authorization import ActorContext, AuthorizationRepo, require_permission
from app.errors import ApiError, ErrorResponse
from app.imports import OrganizationOptionResponse
from app.nfp_client import NfpClient, NfpConfig
from app.nfp_contract import NfpError, discover_organizations
from app.nfp_repository import NfpRepository
from app.nfp_rpa_repository import NfpRpaRepository
from app.nfp_sync import ScheduleInput, SyncRepository

router = APIRouter(prefix="/integrations/nfp", tags=["N-FP"])
ERRORS = {code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422, 503)}


class CollectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    organization_id: UUID
    from_date: date
    to_date: date
    idempotency_key: UUID

    @field_validator("from_date", "to_date", mode="before")
    @classmethod
    def iso_date(cls, value):
        if not isinstance(value, str) or len(value) != 10:
            raise ValueError("Use AAAA-MM-DD")
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError("Use AAAA-MM-DD")
        return value

    @model_validator(mode="after")
    def valid_period(self):
        if not 0 <= (self.to_date - self.from_date).days < 7:
            raise ValueError("Informe período inclusivo de um a sete dias")
        return self


class ReplayRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: UUID


class CollectionUnit(BaseModel):
    external_organization: str
    day: date
    state: Literal["pending", "done", "failed"]
    attempts: int
    row_count: int | None
    error_code: str | None
    plan_version: str | None
    duration_ms: int


class CollectionStatus(BaseModel):
    id: UUID
    organization_id: UUID
    executor: str | None = None
    from_date: date
    to_date: date
    state: Literal[
        "queued",
        "collecting",
        "processing",
        "incomplete",
        "completed",
        "completed_with_errors",
        "validation_failed",
    ]
    organizations: list[str] | None
    execution_id: str | None
    error_code: str | None
    replay_of: UUID | None
    accepted: int
    rejected: int
    duplicates: int
    units_expected: int = 0
    units_done: int = 0
    units_empty: int = 0
    units_failed: int = 0
    units: list[CollectionUnit] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None


class Configuration(BaseModel):
    available: bool
    reason: str | None = None
    max_days: int = 7
    organizations: list[OrganizationOptionResponse]


class BucketOrigin(BaseModel):
    organization: str
    position: int
    version: str


class PlanBucket(BaseModel):
    plant: str
    target_id: str
    demand_id: str | None
    workorder_number: str | None
    production_line: str | None
    day: date
    quantity: Decimal | None
    origins: list[BucketOrigin]

    @field_serializer("quantity")
    def serialize_quantity(self, value: Decimal | None) -> str | None:
        if value is None:
            return None
        return format(value, "f")


class BucketPage(BaseModel):
    items: list[PlanBucket]
    total: int
    page: int
    page_size: int


class SyncRunStatus(BaseModel):
    id: UUID
    state: Literal["running", "completed", "partial", "abandoned"]
    from_date: date
    to_date: date
    completed_days: int
    failed_days: int
    pending_days: int


class SyncDayStatus(BaseModel):
    day: date
    refreshed_at: datetime | None
    state: Literal["complete", "stale", "missing"]
    collection_id: UUID | None


class SyncStatus(BaseModel):
    organization_id: UUID
    enabled: bool
    timezone: str
    daily_time: str
    next_run_at: datetime | None
    error_code: str | None
    can_manage: bool
    from_date: date
    to_date: date
    expected_days: int
    covered_days: int
    fresh_days: int
    coverage: Literal["complete", "stale", "partial"]
    last_success_at: datetime | None
    current_run: SyncRunStatus | None
    days: list[SyncDayStatus]


def get_nfp_repository():
    url = os.getenv("DATABASE_URL", "")
    if not url:
        raise ApiError(
            503, "nfp_storage_unavailable", "Armazenamento da coleta indisponível"
        )
    return NfpRepository(url)


Repository = Annotated[NfpRepository, Depends(get_nfp_repository)]
Creator = Annotated[ActorContext, Depends(require_permission("import.create"))]
Reader = Annotated[ActorContext, Depends(require_permission("import.read"))]


def configuration():
    try:
        result = NfpConfig.from_environment(os.environ)
    except NfpError:
        raise ApiError(
            503,
            "nfp_configuration",
            "Configuração N-FP indisponível; solicite verificação à implantação",
        ) from None
    if not result.enabled:
        raise ApiError(
            503,
            "nfp_disabled",
            "Integração N-FP desabilitada; a importação manual permanece disponível",
        )
    return result


def get_nfp_rpa_repository():
    url = os.getenv("DATABASE_URL", "")
    if not url:
        raise ApiError(
            503, "nfp_storage_unavailable", "Armazenamento da coleta indisponível"
        )
    return NfpRpaRepository(url)


def rpa_fallback_enabled() -> None:
    if os.getenv("NFP_RPA_FALLBACK_ENABLED", "false").strip().lower() != "true":
        raise ApiError(
            503,
            "nfp_rpa_disabled",
            (
                "Fallback RPA N-FP desabilitado; habilite "
                "NFP_RPA_FALLBACK_ENABLED na implantação"
            ),
        )


def translate_error(exc):
    status = {
        "nfp_not_found": 404,
        "nfp_access_denied": 403,
        "nfp_idempotency_conflict": 409,
        "nfp_not_resumable": 409,
        "nfp_replay_not_supported": 409,
        "nfp_invalid_period": 422,
        "nfp_response_contract": 422,
        "nfp_contract_version": 422,
        "nfp_invalid_date": 422,
        "nfp_invalid_value": 422,
        "nfp_invalid_quantity": 422,
        "nfp_collection_limit": 413,
    }.get(exc.code, 503)
    return ApiError(status, exc.code, "Não foi possível atender a solicitação N-FP")


@router.get(
    "/configuration",
    response_model=Configuration,
    responses=ERRORS,
    summary="Consultar disponibilidade e destinos IAM autorizados",
)
def get_configuration(actor: Creator, authorization_repository: AuthorizationRepo):
    try:
        config = NfpConfig.from_environment(os.environ)
        available, reason = config.enabled, None if config.enabled else "nfp_disabled"
    except NfpError:
        available, reason = False, "nfp_configuration"
        config = NfpConfig()
    return Configuration(
        available=available,
        reason=reason,
        max_days=config.max_days,
        organizations=authorization_repository.list_active_organizations(
            actor.scopes_for("import.create")
        ),
    )


@router.get(
    "/source-organizations",
    response_model=list[str],
    responses=ERRORS,
    summary="Descobrir organizações reais na API LG, sem criar concessões IAM",
)
async def source_organizations(
    actor: Reader, authorization_repository: AuthorizationRepo, request: Request
):
    # External lookup codes are source metadata, not internal access grants.
    if not authorization_repository.list_active_organizations(
        actor.scopes_for("import.read")
    ):
        authorization_repository.audit_denial(actor, "import.read", request)
        raise translate_error(NfpError("nfp_access_denied"))
    config = configuration()
    try:
        async with NfpClient(config) as client:
            response = await client.request("organizations")
        return discover_organizations(response.document)
    except NfpError as exc:
        raise translate_error(exc) from None


@router.get(
    "/synchronizations/organizations",
    response_model=list[OrganizationOptionResponse],
    responses=ERRORS,
    summary="Listar destinos internos autorizados para acompanhamento N-FP",
)
def sync_organizations(actor: Reader, authorization_repository: AuthorizationRepo):
    return authorization_repository.list_active_organizations(
        actor.scopes_for("import.read")
    )


@router.get(
    "/synchronizations/{organization_id}",
    response_model=SyncStatus,
    responses=ERRORS,
    summary="Consultar cobertura e atualização da janela móvel de um mês",
)
def sync_status(
    organization_id: UUID,
    actor: Reader,
    repo: Repository,
    request: Request,
    authorization_repository: AuthorizationRepo,
):
    try:
        return SyncRepository(repo.database_url).status(actor, organization_id)
    except NfpError as exc:
        if exc.code == "nfp_access_denied":
            authorization_repository.audit_denial(
                actor, "import.read", request, organization_id=organization_id
            )
        raise translate_error(exc) from None


@router.put(
    "/synchronizations/{organization_id}",
    response_model=SyncStatus,
    responses=ERRORS,
    summary="Configurar delegação durável e revogável para sincronização diária",
)
def configure_sync(
    organization_id: UUID,
    payload: ScheduleInput,
    actor: Annotated[ActorContext, Depends(require_permission("nfp.manage"))],
    repo: Repository,
    request: Request,
    authorization_repository: AuthorizationRepo,
):
    try:
        return SyncRepository(repo.database_url).configure(
            actor, organization_id, payload, datetime.now(UTC)
        )
    except NfpError as exc:
        if exc.code == "nfp_access_denied":
            authorization_repository.audit_denial(
                actor, "nfp.manage", request, organization_id=organization_id
            )
        raise translate_error(exc) from None


@router.post(
    "/synchronizations/{organization_id}/run",
    response_model=SyncStatus,
    responses=ERRORS,
    summary="Antecipar sincronização sem duplicar a rodada em andamento",
)
def request_sync(
    organization_id: UUID,
    actor: Annotated[ActorContext, Depends(require_permission("nfp.manage"))],
    repo: Repository,
    request: Request,
    authorization_repository: AuthorizationRepo,
):
    try:
        return SyncRepository(repo.database_url).request_now(
            actor, organization_id, datetime.now(UTC)
        )
    except NfpError as exc:
        if exc.code == "nfp_access_denied":
            authorization_repository.audit_denial(
                actor, "nfp.manage", request, organization_id=organization_id
            )
        raise translate_error(exc) from None


@router.post(
    "/collections",
    response_model=CollectionStatus,
    status_code=202,
    responses=ERRORS,
    summary="Reservar coleta N-FP assíncrona e idempotente",
)
def create_collection(
    payload: CollectionRequest,
    actor: Creator,
    repo: Repository,
    request: Request,
    authorization_repository: AuthorizationRepo,
):
    config = configuration()
    try:
        result = repo.create(
            actor=actor, **payload.model_dump(), max_days=config.max_days
        )
        return CollectionStatus.model_validate(result)
    except NfpError as exc:
        if exc.code == "nfp_access_denied":
            authorization_repository.audit_denial(
                actor, "import.create", request, organization_id=payload.organization_id
            )
        raise translate_error(exc) from None


@router.get(
    "/collections",
    response_model=list[CollectionStatus],
    responses=ERRORS,
    summary="Listar coletas recentes no escopo autorizado",
)
def list_collections(
    actor: Reader, repo: Repository, page: int = Query(1, ge=1, le=1000)
):
    scopes = actor.scope_filter("import.read")
    with repo.connect() as c:
        rows = c.execute(
            """SELECT * FROM synergia.nfp_collections
            WHERE (%s OR organization_id=ANY(%s)) ORDER BY created_at DESC,id
            LIMIT 20 OFFSET %s""",
            (scopes is None, list(scopes or []), (page - 1) * 20),
        ).fetchall()
    return [CollectionStatus.model_validate(row) for row in rows]


@router.get(
    "/collections/{collection_id}",
    response_model=CollectionStatus,
    responses=ERRORS,
    summary="Acompanhar coleta N-FP sem expor artefatos ou registros",
)
def get_collection(collection_id: UUID, actor: Reader, repo: Repository):
    row = repo.get(collection_id, actor.scope_filter("import.read"))
    if row is None:
        raise ApiError(404, "nfp_not_found", "Coleta não encontrada")
    return CollectionStatus.model_validate(row)


@router.get(
    "/collections/{collection_id}/buckets",
    response_model=BucketPage,
    responses=ERRORS,
    summary="Consultar buckets diários aceitos sem promover quantidades a indicadores",
)
def get_buckets(
    collection_id: UUID,
    repo: Repository,
    actor: Annotated[ActorContext, Depends(require_permission("business.read"))],
    page: int = Query(1, ge=1, le=100000),
    page_size: int = Query(20, ge=1, le=100),
):
    scopes = actor.scope_filter("business.read")
    with repo.connect() as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        collection = c.execute(
            """SELECT execution_id FROM synergia.nfp_collections
            WHERE id=%s AND (%s OR organization_id=ANY(%s))""",
            (collection_id, scopes is None, list(scopes or [])),
        ).fetchone()
        if collection is None:
            raise ApiError(404, "nfp_not_found", "Coleta não encontrada")
        execution_id = collection["execution_id"]
        total = c.execute(
            "SELECT count(*) AS n FROM synergia.nfp_plan_buckets WHERE execution_id=%s",
            (execution_id,),
        ).fetchone()["n"]
        rows = c.execute(
            """SELECT plant,target_id,demand_id,workorder_number,
            production_line,day,quantity,origins FROM synergia.nfp_plan_buckets
            WHERE execution_id=%s ORDER BY day,plant,target_id,id LIMIT %s OFFSET %s""",
            (execution_id, page_size, (page - 1) * page_size),
        ).fetchall()
    # Response models deliberately discard internal artifact keys from origins.
    return BucketPage(
        items=[PlanBucket.model_validate(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/collections/{collection_id}/resume",
    response_model=CollectionStatus,
    status_code=202,
    responses=ERRORS,
    summary="Retomar unidades faltantes da mesma coleta",
)
def resume_collection(collection_id: UUID, actor: Creator, repo: Repository):
    configuration()
    try:
        return CollectionStatus.model_validate(repo.resume(collection_id, actor))
    except NfpError as exc:
        raise translate_error(exc) from None


@router.post(
    "/collections/{collection_id}/replay",
    response_model=CollectionStatus,
    status_code=202,
    responses=ERRORS,
    summary="Reproduzir adaptação dos artefatos sem consultar N-FP",
)
def replay_collection(
    collection_id: UUID,
    payload: ReplayRequest,
    repo: Repository,
    actor: Annotated[ActorContext, Depends(require_permission("execution.reprocess"))],
):
    configuration()
    try:
        return CollectionStatus.model_validate(
            repo.replay(collection_id, actor, payload.idempotency_key)
        )
    except NfpError as exc:
        raise translate_error(exc) from None


class RpaIngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    organization_id: UUID
    idempotency_key: UUID
    reference_date: date
    batch: dict[str, Any]


class RpaIngestResponse(BaseModel):
    collection_id: UUID
    execution_id: str | None
    state: str
    reused_execution: bool
    accepted: int
    rejected: int
    duplicates: int
    warnings: list[dict[str, Any]]
    requested_plants: list[str]


@router.post(
    "/rpa/ingest",
    response_model=RpaIngestResponse,
    status_code=201,
    responses=ERRORS,
    summary="Ingerir lote consolidado do fallback RPA N-FP no pipeline",
)
def ingest_rpa_batch(
    payload: RpaIngestRequest,
    actor: Creator,
    repo: Annotated[NfpRpaRepository, Depends(get_nfp_rpa_repository)],
):
    rpa_fallback_enabled()
    storage_root = Path(os.getenv("IMPORT_STORAGE_DIR", ".data/imports"))
    try:
        result = repo.ingest(
            actor=actor,
            organization_id=payload.organization_id,
            idempotency_key=payload.idempotency_key,
            reference_date=payload.reference_date,
            batch=payload.batch,
            storage_root=storage_root,
        )
        return RpaIngestResponse.model_validate(result)
    except NfpError as exc:
        raise translate_error(exc) from None


class RpaTriggerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    organization_id: UUID
    idempotency_key: UUID
    reference_date: date


class RpaTriggerResponse(BaseModel):
    collection_id: UUID
    state: str


@router.post(
    "/rpa/trigger",
    response_model=RpaTriggerResponse,
    status_code=202,
    responses=ERRORS,
    summary="Acionar manualmente a coleta fallback RPA N-FP na fila durável",
)
def trigger_rpa_fallback(
    payload: RpaTriggerRequest,
    actor: Creator,
    repo: Annotated[NfpRpaRepository, Depends(get_nfp_rpa_repository)],
):
    rpa_fallback_enabled()
    try:
        result = repo.enqueue_manual(
            actor=actor,
            organization_id=payload.organization_id,
            idempotency_key=payload.idempotency_key,
            reference_date=payload.reference_date,
        )
        return RpaTriggerResponse.model_validate(result)
    except NfpError as exc:
        raise translate_error(exc) from None
