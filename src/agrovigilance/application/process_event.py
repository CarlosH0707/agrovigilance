"""Caso de uso do worker: raw → canônico em core, uma mensagem por vez (ADR-0019, ADR-0021).

Idempotente sem transação entre tabelas: se cair entre gravar o core e marcar o raw,
a mensagem volta, o INSERT no core não duplica (UNIQUE raw_event_id), o snapshot é
recalculado de novo (ADR-0022), o anti-spam não repete o alerta (ADR-0028) e o status é marcado.
"""

from collections.abc import Callable, Mapping
from typing import Literal, Protocol
from uuid import UUID

from pydantic import BaseModel

from agrovigilance.domain import field_operation, weather_forecast
from agrovigilance.domain.raw_event import RawEvent


class EventMessage(BaseModel):
    """O que o worker precisa da mensagem fina; os outros campos são ignorados."""

    source: Literal["open_meteo_events", "field_events"]
    event_id: UUID


class RawEvents(Protocol):
    def get(self, event_id: UUID) -> RawEvent | None: ...
    def set_status(self, event_id: UUID, status: str) -> None: ...


class CanonicalStore[T](Protocol):
    def insert(self, item: T) -> None:
        """Grava uma vez por `raw_event_id`; repetir não faz nada."""


class Fields(Protocol):
    def exists(self, tenant_id: str, field_id: str) -> bool:
        """O talhão está cadastrado para esse produtor (ADR-0026)."""


class Snapshot(Protocol):
    def refresh(self, tenant_id: str, field_id: str) -> None:
        """Recalcula o read model do talhão a partir de core; repetir dá o mesmo resultado."""


Handler = Callable[[UUID], str]
# Depois do snapshot atualizado: avalia a janela e registra o alerta, se houver (ADR-0028).
CheckAlert = Callable[[str, str], object]


def handle(body: str, handlers: Mapping[str, Handler]) -> str:
    """Valida a mensagem e chama o handler da fonte; devolve o status gravado no raw."""
    message = EventMessage.model_validate_json(body)
    return handlers[message.source](message.event_id)


def _load(raw: RawEvents, event_id: UUID) -> RawEvent:
    row = raw.get(event_id)
    if row is None:
        # Mensagem publicada só após o commit (ADR-0004): sumir é bug, não dado inválido.
        raise LookupError(f"evento {event_id} não está no raw")
    return row


def process_weather(
    event_id: UUID,
    raw: RawEvents,
    core: CanonicalStore[weather_forecast.WeatherForecast],
    snapshot: Snapshot,
    check_alert: CheckAlert,
) -> str:
    row = _load(raw, event_id)
    # Unidade ou fuso errado levanta ValueError: é bug na ingestão, então vai para a DLQ.
    core.insert(
        weather_forecast.from_raw(row.id, row.tenant_id, row.field_id, row.ingested_at, row.payload)
    )
    snapshot.refresh(row.tenant_id, row.field_id)
    check_alert(row.tenant_id, row.field_id)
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
