"""Authorized async endpoints for GMES/OQC (RPA primary + API complementary)."""

from __future__ import annotations

import os
import threading
import time
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator

from app.authorization import ActorContext, AuthorizationRepo, require_permission
from app.errors import ApiError, ErrorResponse
from app.gmes_client import GmesApiClient, GmesApiConfig
from app.gmes_contract import GmesError
from app.gmes_repository import GmesRepository
from app.gmes_rpa_runner import GmesRpaConfig
from app.imports import OrganizationOptionResponse

router = APIRouter(prefix="/integrations/gmes-oqc", tags=["GMES/OQC"])
ERRORS = {code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422, 503)}


class GmesConfigurationResponse(BaseModel):
    rpa_enabled: bool
    api_enabled: bool
    available: bool
    primary_channel: Literal["rpa"] = "rpa"
    complementary_channel: Literal["api"] = "api"
    reason: str | None = None
    organizations: list[OrganizationOptionResponse]


class GmesSourceOrganization(BaseModel):
    organization_id: str
    organization_name: str
    applicable: bool = True
    note: str | None = None


class GmesSyncSettingsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool
    timezone: str = Field(min_length=1, max_length=100)
    daily_time: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


class GmesTriggerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    organization_id: UUID
    from_date: date | None = None
    to_date: date | None = None

    @field_validator("from_date", "to_date", mode="before")
    @classmethod
    def iso_date(cls, value: Any) -> Any:
        if value is None:
            return None
        if (
            not isinstance(value, str)
            or len(value) != 10
            or date.fromisoformat(value).isoformat() != value
        ):
            raise ValueError("Use AAAA-MM-DD")
        return value


class GmesReplayRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: UUID


class GmesUnitResponse(BaseModel):
    channel: Literal["rpa", "api"]
    unit_key: str
    external_organization: str
    from_date: date
    to_date: date
    state: Literal["pending", "done", "failed", "awaiting_authentication"]
    attempts: int
    row_count: int | None = None
    error_code: str | None = None
    duration_ms: int = 0


class GmesCollectionResponse(BaseModel):
    id: UUID
    organization_id: UUID
    executor: str
    from_date: date
    to_date: date
    state: Literal[
        "queued",
        "collecting_rpa",
        "collecting_api",
        "reconciling",
        "processing",
        "awaiting_authentication",
        "incomplete",
        "completed",
        "completed_with_errors",
        "validation_failed",
        "cancelled",
    ]
    rpa_state: Literal[
        "pending", "done", "failed", "awaiting_authentication", "skipped"
    ]
    api_state: Literal["pending", "done", "failed", "disabled", "skipped"]
    source_organizations: list[str] = Field(default_factory=list)
    rpa_manifest: dict[str, Any] | None = None
    reconciliation_summary: dict[str, Any] | None = None
    execution_id: str | None = None
    error_code: str | None = None
    replay_of: UUID | None = None
    accepted: int = 0
    rejected: int = 0
    duplicates: int = 0
    units_expected: int = 0
    units_done: int = 0
    units_failed: int = 0
    units: list[GmesUnitResponse] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None = None


class GmesSyncRunSummary(BaseModel):
    id: UUID
    state: Literal["running", "completed", "partial", "abandoned", "cancelled"]
    from_date: date
    to_date: date
    created_at: datetime
    finished_at: datetime | None = None


class GmesSyncStatusResponse(BaseModel):
    organization_id: UUID
    configured: bool
    enabled: bool
    can_manage: bool = False
    timezone: str
    daily_time: str
    revision: int
    next_run_at: datetime | None = None
    error_code: str | None = None
    window_from: date
    window_to: date
    active_run: GmesSyncRunSummary | None = None
    last_collection: GmesCollectionResponse | None = None
    last_published_collection_id: UUID | None = None
    last_published_execution_id: str | None = None
    last_published_at: datetime | None = None


class GmesProductionFactResponse(BaseModel):
    external_organization: str
    schedule_group_name: str | None = None
    wip_line_code: str | None = None
    workorder_id: str | None = None
    workorder_number: str
    model_name: str | None = None
    suffix_name: str | None = None
    wo_qty: Decimal | None = None
    plan_qty: Decimal | None = None
    finish_qty: Decimal | None = None
    complete_qty: Decimal | None = None
    wo_result_qty: Decimal | None = None
    oqc_rslt_raw: str | None = None
    oqc_ok_qty: Decimal | None = None
    oqc_hold_qty: Decimal | None = None
    oqc_ng_qty: Decimal | None = None
    oqc_rework_qty: Decimal | None = None
    wms_transfer_qty: Decimal | None = None
    erp_transfer_qty: Decimal | None = None
    reconciliation_status: Literal[
        "matched_rpa", "api_only_no_oqc_lot", "oqc_rslt_masked_conflict"
    ]

    @field_serializer(
        "wo_qty",
        "plan_qty",
        "finish_qty",
        "complete_qty",
        "wo_result_qty",
        "oqc_ok_qty",
        "oqc_hold_qty",
        "oqc_ng_qty",
        "oqc_rework_qty",
        "wms_transfer_qty",
        "erp_transfer_qty",
    )
    def serialize_decimal(self, value: Decimal | None) -> str | None:
        return None if value is None else format(value, "f")


class GmesProductionFactPage(BaseModel):
    items: list[GmesProductionFactResponse]
    total: int
    page: int
    page_size: int


def _db_url() -> str:
    url = (os.getenv("DATABASE_URL") or "").strip()
    if not url:
        raise ApiError(503, "database_unavailable", "Banco de dados indisponível.")
    return url


def _storage_root() -> Path:
    return Path(os.getenv("IMPORT_STORAGE_DIR", "data/imports"))


def _repo() -> GmesRepository:
    return GmesRepository(_db_url())


def _translate_error(exc: GmesError) -> ApiError:
    status_map = {
        "gmes_disabled": 503,
        "gmes_rpa_disabled": 503,
        "gmes_api_disabled": 503,
        "gmes_configuration": 422,
        "gmes_rpa_configuration": 422,
        "gmes_not_found": 404,
        "gmes_delegation_revoked": 403,
        "gmes_idempotency_conflict": 409,
        "gmes_replay_not_supported": 409,
        "gmes_resume_not_allowed": 409,
        "gmes_cancel_not_allowed": 409,
        "gmes_response_contract": 422,
    }
    return ApiError(
        exc.status_code or status_map.get(exc.code, 502), exc.code, exc.message
    )


def _authorized_orgs(
    actor: ActorContext,
    authorization_repository: AuthorizationRepo,
    permission: str,
) -> list[dict[str, Any]]:
    return authorization_repository.list_active_organizations(
        actor.scopes_for(permission)
    )


def _authorized_org_ids(
    actor: ActorContext,
    authorization_repository: AuthorizationRepo,
    permission: str,
) -> list[UUID]:
    return [
        UUID(str(row["id"]))
        for row in _authorized_orgs(actor, authorization_repository, permission)
    ]


def _can_manage(actor: ActorContext, organization_id: UUID) -> bool:
    return (
        actor.allows("gmes.manage", organization_id)
        and actor.allows("import.create", organization_id)
        and actor.allows("import.read", organization_id)
    )


@router.get(
    "/configuration", response_model=GmesConfigurationResponse, responses=ERRORS
)
def get_gmes_configuration(
    actor: Annotated[ActorContext, Depends(require_permission("import.read"))],
    authorization_repository: AuthorizationRepo,
) -> GmesConfigurationResponse:
    rpa_cfg = GmesRpaConfig.from_environment()
    try:
        api_cfg = GmesApiConfig.from_environment()
        api_enabled = api_cfg.enabled
    except GmesError:
        api_enabled = False
    available = rpa_cfg.enabled
    reason = None if available else "gmes_rpa_disabled"
    return GmesConfigurationResponse(
        rpa_enabled=rpa_cfg.enabled,
        api_enabled=api_enabled,
        available=available,
        reason=reason,
        organizations=_authorized_orgs(actor, authorization_repository, "import.read"),
    )


_SOURCE_ORGS_LOCK = threading.Lock()
_SOURCE_ORGS_CACHE: tuple[float, list[GmesSourceOrganization]] | None = None
_SOURCE_ORGS_TTL_SECONDS = 1800.0


@router.get(
    "/source-organizations",
    response_model=list[GmesSourceOrganization],
    responses=ERRORS,
)
def get_gmes_source_organizations(
    actor: Annotated[ActorContext, Depends(require_permission("import.read"))],
    authorization_repository: AuthorizationRepo,
    refresh: Annotated[bool, Query()] = False,
) -> list[GmesSourceOrganization]:
    global _SOURCE_ORGS_CACHE
    now = time.monotonic()
    if not refresh:
        with _SOURCE_ORGS_LOCK:
            if _SOURCE_ORGS_CACHE is not None and _SOURCE_ORGS_CACHE[0] > now:
                return _SOURCE_ORGS_CACHE[1]
        org_ids = _authorized_org_ids(actor, authorization_repository, "import.read")
        collections = _repo().list_collections(organization_ids=org_ids, limit=1)
        if collections and collections[0].get("source_organizations"):
            return [
                GmesSourceOrganization(
                    organization_id=code, organization_name=code, applicable=True
                )
                for code in collections[0]["source_organizations"]
            ]

    try:
        api_cfg = GmesApiConfig.from_environment()
        if api_cfg.enabled:
            fast_cfg = GmesApiConfig(
                enabled=api_cfg.enabled,
                base_url=api_cfg.base_url,
                token=api_cfg.token,
                http_approved_origin=api_cfg.http_approved_origin,
                max_days=api_cfg.max_days,
                connect_timeout=api_cfg.connect_timeout,
                read_timeout=min(api_cfg.read_timeout, 15.0),
                attempt_deadline=min(api_cfg.attempt_deadline, 20.0),
                max_bytes=api_cfg.max_bytes,
                max_rows=api_cfg.max_rows,
                attempts=1,
                retry_after_limit=api_cfg.retry_after_limit,
            )
            orgs = GmesApiClient(fast_cfg).discover_organizations()
            result = [
                GmesSourceOrganization(
                    organization_id=o["organization_id"],
                    organization_name=o["organization_name"],
                    applicable=True,
                )
                for o in orgs
            ]
            with _SOURCE_ORGS_LOCK:
                _SOURCE_ORGS_CACHE = (
                    time.monotonic() + _SOURCE_ORGS_TTL_SECONDS,
                    result,
                )
            return result
    except GmesError:
        pass

    org_ids = _authorized_org_ids(actor, authorization_repository, "import.read")
    collections = _repo().list_collections(organization_ids=org_ids, limit=1)
    if collections and collections[0].get("source_organizations"):
        return [
            GmesSourceOrganization(
                organization_id=code, organization_name=code, applicable=True
            )
            for code in collections[0]["source_organizations"]
        ]
    return []


@router.get(
    "/synchronizations/organizations",
    response_model=list[OrganizationOptionResponse],
    responses=ERRORS,
)
def list_gmes_sync_organizations(
    actor: Annotated[ActorContext, Depends(require_permission("import.read"))],
    authorization_repository: AuthorizationRepo,
) -> list[OrganizationOptionResponse]:
    return _authorized_orgs(actor, authorization_repository, "import.read")


@router.get(
    "/synchronizations/{organization_id}",
    response_model=GmesSyncStatusResponse,
    responses=ERRORS,
)
def get_gmes_sync_status(
    organization_id: UUID,
    actor: Annotated[ActorContext, Depends(require_permission("import.read"))],
) -> GmesSyncStatusResponse:
    if not actor.allows("import.read", organization_id):
        raise ApiError(
            404, "gmes_not_found", "Organização não encontrada no escopo autorizado."
        )
    try:
        data = _repo().get_sync_status(organization_id)
        data["can_manage"] = _can_manage(actor, organization_id)
        return GmesSyncStatusResponse.model_validate(data)
    except GmesError as exc:
        raise _translate_error(exc) from None


@router.put(
    "/synchronizations/{organization_id}",
    response_model=GmesSyncStatusResponse,
    responses=ERRORS,
)
def put_gmes_sync_settings(
    organization_id: UUID,
    body: GmesSyncSettingsInput,
    actor: Annotated[ActorContext, Depends(require_permission("gmes.manage"))],
) -> GmesSyncStatusResponse:
    if not _can_manage(actor, organization_id):
        raise ApiError(
            403,
            "forbidden",
            "Permissão insuficiente para configurar sincronização GMES/OQC.",
        )
    try:
        data = _repo().upsert_sync_settings(
            actor=actor,
            organization_id=organization_id,
            enabled=body.enabled,
            timezone_name=body.timezone,
            daily_time=body.daily_time,
        )
        data["can_manage"] = True
        return GmesSyncStatusResponse.model_validate(data)
    except GmesError as exc:
        raise _translate_error(exc) from None


@router.post(
    "/synchronizations/{organization_id}/run",
    status_code=202,
    response_model=GmesCollectionResponse,
    responses=ERRORS,
)
def run_gmes_sync_now(
    organization_id: UUID,
    actor: Annotated[ActorContext, Depends(require_permission("gmes.manage"))],
) -> GmesCollectionResponse:
    if not (
        actor.allows("gmes.manage", organization_id)
        and actor.allows("import.create", organization_id)
        and actor.allows("import.read", organization_id)
    ):
        raise ApiError(
            403,
            "forbidden",
            "Permissão insuficiente para acionar sincronização GMES/OQC.",
        )
    if not GmesRpaConfig.from_environment().enabled:
        raise ApiError(
            503,
            "gmes_rpa_disabled",
            "Coletor RPA GMES/OQC desabilitado nesta implantação.",
        )
    try:
        data = _repo().trigger_sync_run(
            actor=actor, organization_id=organization_id, executor="gmes-worker:hybrid"
        )
        return GmesCollectionResponse.model_validate(data)
    except GmesError as exc:
        raise _translate_error(exc) from None


@router.post(
    "/rpa/trigger",
    status_code=202,
    response_model=GmesCollectionResponse,
    responses=ERRORS,
)
def trigger_gmes_rpa(
    body: GmesTriggerRequest,
    actor: Annotated[ActorContext, Depends(require_permission("import.create"))],
) -> GmesCollectionResponse:
    if not actor.allows("import.create", body.organization_id):
        raise ApiError(
            403, "forbidden", "Permissão insuficiente para acionar coleta RPA GMES/OQC."
        )
    if not GmesRpaConfig.from_environment().enabled:
        raise ApiError(
            503,
            "gmes_rpa_disabled",
            "Coletor RPA GMES/OQC desabilitado nesta implantação.",
        )
    try:
        data = _repo().trigger_sync_run(
            actor=actor,
            organization_id=body.organization_id,
            executor="gmes-worker:hybrid",
            from_date=body.from_date,
            to_date=body.to_date,
        )
        return GmesCollectionResponse.model_validate(data)
    except GmesError as exc:
        raise _translate_error(exc) from None


@router.get(
    "/collections", response_model=list[GmesCollectionResponse], responses=ERRORS
)
def list_gmes_collections(
    actor: Annotated[ActorContext, Depends(require_permission("import.read"))],
    authorization_repository: AuthorizationRepo,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[GmesCollectionResponse]:
    org_ids = _authorized_org_ids(actor, authorization_repository, "import.read")
    rows = _repo().list_collections(
        organization_ids=org_ids, limit=limit, offset=offset
    )
    return [GmesCollectionResponse.model_validate(r) for r in rows]


@router.get(
    "/collections/{collection_id}",
    response_model=GmesCollectionResponse,
    responses=ERRORS,
)
def get_gmes_collection(
    collection_id: UUID,
    actor: Annotated[ActorContext, Depends(require_permission("import.read"))],
    authorization_repository: AuthorizationRepo,
) -> GmesCollectionResponse:
    org_ids = _authorized_org_ids(actor, authorization_repository, "import.read")
    try:
        return GmesCollectionResponse.model_validate(
            _repo().get_collection(collection_id, organization_ids=org_ids)
        )
    except GmesError as exc:
        raise _translate_error(exc) from None


@router.get(
    "/collections/{collection_id}/production-facts",
    response_model=GmesProductionFactPage,
    responses=ERRORS,
)
def list_gmes_production_facts(
    collection_id: UUID,
    actor: Annotated[ActorContext, Depends(require_permission("business.read"))],
    authorization_repository: AuthorizationRepo,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
    matched_only: Annotated[bool, Query()] = False,
) -> GmesProductionFactPage:
    org_ids = _authorized_org_ids(actor, authorization_repository, "business.read")
    try:
        return GmesProductionFactPage.model_validate(
            _repo().list_production_facts(
                collection_id=collection_id,
                organization_ids=org_ids,
                page=page,
                page_size=page_size,
                matched_only=matched_only,
            )
        )
    except GmesError as exc:
        raise _translate_error(exc) from None


@router.post(
    "/collections/{collection_id}/cancel",
    status_code=200,
    response_model=GmesCollectionResponse,
    responses=ERRORS,
)
def cancel_gmes_collection(
    collection_id: UUID,
    actor: Annotated[ActorContext, Depends(require_permission("import.create"))],
) -> GmesCollectionResponse:
    try:
        return GmesCollectionResponse.model_validate(
            _repo().cancel_collection(actor=actor, collection_id=collection_id)
        )
    except GmesError as exc:
        raise _translate_error(exc) from None


@router.post(
    "/collections/{collection_id}/resume",
    status_code=202,
    response_model=GmesCollectionResponse,
    responses=ERRORS,
)
def resume_gmes_collection(
    collection_id: UUID,
    actor: Annotated[ActorContext, Depends(require_permission("import.create"))],
) -> GmesCollectionResponse:
    try:
        return GmesCollectionResponse.model_validate(
            _repo().resume_collection(actor=actor, collection_id=collection_id)
        )
    except GmesError as exc:
        raise _translate_error(exc) from None


@router.post(
    "/collections/{collection_id}/replay",
    status_code=201,
    response_model=GmesCollectionResponse,
    responses=ERRORS,
)
def replay_gmes_collection(
    collection_id: UUID,
    body: GmesReplayRequest,
    actor: Annotated[ActorContext, Depends(require_permission("execution.reprocess"))],
) -> GmesCollectionResponse:
    try:
        data = _repo().replay_collection(
            actor=actor,
            source_collection_id=collection_id,
            idempotency_key=body.idempotency_key,
            storage_root=_storage_root(),
        )
        return GmesCollectionResponse.model_validate(data)
    except GmesError as exc:
        raise _translate_error(exc) from None
