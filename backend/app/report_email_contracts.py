"""Versioned foundation for report routines; no scheduler or network effects."""

from datetime import UTC, datetime, time, timedelta
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.authorization import ActorContext
from app.email_config import normalize_smtp_mailbox
from app.errors import ApiError
from app.reports import REPORT_ALLOWED_FILTERS, REPORT_ALLOWED_STATES, ReportFilters

SCHEMA_VERSION = "report-email-routine@1.0.0"
REQUIRED_PERMISSIONS = (
    "report.schedule.manage",
    "report.read",
    "report.generate",
    "report.export",
)


def normalize_recipients(values) -> tuple[str, ...]:
    if not isinstance(values, list | tuple) or not values or len(values) > 20:
        raise ValueError("Informe de 1 a 20 destinatários")
    return tuple(dict.fromkeys(normalize_smtp_mailbox(value) for value in values))


class ReportEmailSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    report_type: Literal["workorder_consolidated", "oqc_summary"]
    filters: ReportFilters = Field(default_factory=ReportFilters)

    @model_validator(mode="after")
    def applicable_filters(self):
        fields = self.filters.model_dump(exclude_none=True)
        # Date bounds belong to the reserved occurrence, never to user filters.
        if any(
            key not in REPORT_ALLOWED_FILTERS[self.report_type]
            or key.startswith("date_")
            for key in fields
        ):
            raise ValueError("Filtro incompatível com o relatório periódico")
        if (
            self.filters.state
            and self.filters.state not in REPORT_ALLOWED_STATES[self.report_type]
        ):
            raise ValueError("Estado incompatível com o relatório")
        if self.report_type == "workorder_consolidated" and (
            self.filters.lot_number or self.filters.priority
        ):
            raise ValueError("Filtro incompatível com Workorders")
        return self


class ReportEmailRoutine(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal["report-email-routine@1.0.0"] = SCHEMA_VERSION
    name: str = Field(min_length=1, max_length=120)
    organization_id: UUID
    enabled: bool = False
    timezone: str = Field(default="America/Manaus", max_length=100)
    daily_time: str = Field(default="08:00", pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    frequency: Literal["daily", "weekly"] = "daily"
    weekdays: tuple[int, ...] = ()
    lookback_days: int = Field(default=7, ge=1, le=366, strict=True)
    stale_after_hours: int = Field(default=48, ge=1, le=168, strict=True)
    reports: tuple[ReportEmailSelection, ...] = Field(min_length=1, max_length=2)
    export_format: Literal["csv", "json"] = "csv"
    to: tuple[str, ...] = Field(repr=False)
    cc: tuple[str, ...] = Field(repr=False)
    empty_policy: Literal["skip", "send_empty"] = "skip"
    incomplete_policy: Literal["block", "send_with_warning"] = "block"

    @field_validator("name")
    @classmethod
    def nonempty_name(cls, value):
        if not value.strip() or any(ord(c) < 32 for c in value):
            raise ValueError("Nome inválido")
        return value.strip()

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value):
        try:
            ZoneInfo(value)
        except (ValueError, KeyError):
            raise ValueError("Fuso horário inválido") from None
        return value

    @field_validator("to", "cc", mode="before")
    @classmethod
    def valid_recipients(cls, value):
        return normalize_recipients(value)

    @field_validator("weekdays", mode="before")
    @classmethod
    def valid_weekdays(cls, value):
        if not isinstance(value, list | tuple) or any(
            type(day) is not int or not 0 <= day <= 6 for day in value
        ):
            raise ValueError("Dias da semana inválidos")
        return tuple(sorted(set(value)))

    @model_validator(mode="after")
    def consistent_configuration(self):
        if (self.frequency == "weekly") != bool(self.weekdays):
            raise ValueError(
                "Dias da semana são exclusivos e obrigatórios para frequência semanal"
            )
        cc = tuple(item for item in self.cc if item not in self.to)
        if not cc or len(self.to) + len(cc) > 20:
            raise ValueError("CC distinto obrigatório; máximo de 20 destinatários")
        object.__setattr__(self, "cc", cc)
        if len({item.report_type for item in self.reports}) != len(self.reports):
            raise ValueError("Tipo de relatório duplicado")
        return self


def report_window(
    reference: datetime, days: int, timezone: str
) -> tuple[datetime, datetime]:
    if reference.tzinfo is None or type(days) is not int or not 1 <= days <= 366:
        raise ValueError("Referência ou janela inválida")
    tz = ZoneInfo(timezone)
    local_day = reference.astimezone(tz).date()
    return (
        datetime.combine(local_day - timedelta(days=days), time.min, tz).astimezone(
            UTC
        ),
        datetime.combine(local_day, time.min, tz).astimezone(UTC),
    )


def _resolve_local_instant(day, target_time: time, tz: ZoneInfo) -> datetime:
    """Resolve a local wall time to UTC, mapping DST gaps to the first valid instant."""
    naive = datetime.combine(day, target_time)
    cand0 = naive.replace(tzinfo=tz, fold=0)
    utc0 = cand0.astimezone(UTC)
    roundtrip = utc0.astimezone(tz)
    if roundtrip.replace(tzinfo=None) == naive:
        return utc0
    # Non-existent local time (spring-forward gap): binary search exact transition.
    cand1 = naive.replace(tzinfo=tz, fold=1)
    lo = int(cand1.astimezone(UTC).timestamp())
    hi = int(utc0.timestamp())
    base_offset = cand0.utcoffset()
    while lo < hi:
        mid = (lo + hi) // 2
        if (
            datetime.fromtimestamp(mid, tz=UTC).astimezone(tz).utcoffset()
            == base_offset
        ):
            lo = mid + 1
        else:
            hi = mid
    return datetime.fromtimestamp(lo, tz=UTC)


def compute_next_routine_run_at(
    definition: ReportEmailRoutine, now: datetime | None = None
) -> datetime | None:
    if not definition.enabled:
        return None
    reference = (now or datetime.now(UTC)).astimezone(UTC)
    tz = ZoneInfo(definition.timezone)
    local = reference.astimezone(tz)
    hour, minute = (int(part) for part in definition.daily_time.split(":", 1))
    target_time = time(hour, minute)
    for offset in range(0, 9):
        day = local.date() + timedelta(days=offset)
        if (
            definition.frequency == "weekly"
            and day.weekday() not in definition.weekdays
        ):
            continue
        candidate = _resolve_local_instant(day, target_time, tz)
        if candidate > reference:
            return candidate
    raise ValueError("Não foi possível calcular a próxima execução da rotina")


def require_report_email_access(actor: ActorContext, organization_id: UUID) -> None:
    if not all(actor.allows(key, organization_id) for key in REQUIRED_PERMISSIONS):
        raise ApiError(404, "report_email_routine_not_found", "Rotina não encontrada")
