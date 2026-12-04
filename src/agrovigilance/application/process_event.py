"""Caso de uso do worker: raw → canônico em core, uma mensagem por vez (ADR-0019, ADR-0021, ADR-0034).

Uma mensagem de clima é uma coleta inteira de um talhão: grava todas as horas numa transação.
Idempotente sem transação entre tabelas: se cair entre gravar o core e marcar o raw,
a mensagem volta, o INSERT no core não duplica (UNIQUE raw_event_id), o snapshot é
recalculado de novo (ADR-0022), o anti-spam não repete o alerta (ADR-0028) e o status é marcado.
"""

from collections.abc import Callable, Mapping, Sequence
from typing import Annotated, Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, Field, TypeAdapter

from agrovigilance.domain import field_operation, weather_forecast
from agrovigilance.domain.raw_event import RawEvent


class WeatherMessage(BaseModel):
    """Uma coleta de um talhão: as horas novas, na ordem da coleta (ADR-0034)."""

    source: Literal["open_meteo_events"]
    event_ids: Annotated[list[UUID], Field(min_length=1)]


class FieldEventMessage(BaseModel):
    source: Literal["field_events"]
    event_id: UUID


# O worker só precisa destes campos da mensagem fina; os outros são ignorados.
EventMessage = Annotated[WeatherMessage | FieldEventMessage, Field(discriminator="source")]
_MESSAGE: TypeAdapter[WeatherMessage | FieldEventMessage] = TypeAdapter(EventMessage)


class RawEvents(Protocol):
    def get(self, event_id: UUID) -> RawEvent | None: ...
    def set_status(self, event_id: UUID, status: str) -> None: ...


class CanonicalStore[T](Protocol):
    def insert(self, item: T) -> None:
        """Grava uma vez por `raw_event_id`; repetir não faz nada."""


class ForecastStore[T](Protocol):
    def insert_all(self, items: Sequence[T]) -> None:
        """Grava todos ou nenhum; repetir não faz nada."""


class Fields(Protocol):
    def exists(self, tenant_id: str, field_id: str) -> bool:
        """O talhão está cadastrado para esse produtor (ADR-0026)."""
        ...


class Snapshot(Protocol):
    def refresh(self, tenant_id: str, field_id: str) -> None:
        """Recalcula o read model do talhão a partir de core; repetir dá o mesmo resultado."""


Handler = Callable[..., str]  # clima recebe a lista de ids da coleta; apontamento, um id
# Depois do snapshot atualizado: avalia a janela e registra o alerta, se houver (ADR-0028).
CheckAlert = Callable[[str, str], object]


def handle(body: str, handlers: Mapping[str, Handler]) -> str:
    """Valida a mensagem e chama o handler da fonte; devolve o status gravado no raw."""
    message = _MESSAGE.validate_json(body)
    if isinstance(message, WeatherMessage):
        return handlers[message.source](message.event_ids)
    return handlers[message.source](message.event_id)


def _load(raw: RawEvents, event_id: UUID) -> RawEvent:
    row = raw.get(event_id)
    if row is None:
        # Mensagem publicada só após o commit (ADR-0004): sumir é bug, não dado inválido.
        raise LookupError(f"evento {event_id} não está no raw")
    return row


def process_weather(
    event_ids: Sequence[UUID],
    raw: RawEvents,
    core: ForecastStore[weather_forecast.WeatherForecast],
    snapshot: Snapshot,
    check_alert: CheckAlert,
) -> str:
    rows = [_load(raw, event_id) for event_id in event_ids]
    # Unidade ou fuso errado levanta ValueError antes de gravar qualquer hora: coleta é tudo ou nada.
    forecasts = [
        weather_forecast.from_raw(r.id, r.tenant_id, r.field_id, r.ingested_at, r.payload)
        for r in rows
    ]
    core.insert_all(forecasts)
    for tenant_id, field_id in dict.fromkeys((r.tenant_id, r.field_id) for r in rows):
        snapshot.refresh(tenant_id, field_id)
        check_alert(tenant_id, field_id)
    for event_id in event_ids:
        raw.set_status(event_id, "processed")
    return "processed"


def process_field_operation(
    event_id: UUID,
    raw: RawEvents,
    core: CanonicalStore[field_operation.FieldOperation],
    snapshot: Snapshot,
    fields: Fields,
    check_alert: CheckAlert,
) -> str:
    row = _load(raw, event_id)
    if not fields.exists(row.tenant_id, row.field_id):
        # Talhão que não existe não passa a existir tentando de novo (ADR-0027).
        raw.set_status(event_id, "rejected")
        return "rejected"
    try:
        op = field_operation.from_raw(
            row.id, row.tenant_id, row.field_id, row.occurred_at, row.payload
        )
    except field_operation.InvalidFieldOperation:
        # Dado inválido não melhora tentando de novo: marca e segue, sem DLQ.
        raw.set_status(event_id, "rejected")
        return "rejected"
    core.insert(op)
    snapshot.refresh(row.tenant_id, row.field_id)
    check_alert(row.tenant_id, row.field_id)
    raw.set_status(event_id, "processed")
    return "processed"
