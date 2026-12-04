"""Mensagem fina da fila de eventos: um tipo só para quem publica e para quem consome (ADR-0003, ADR-0034)."""

from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class Source(StrEnum):
    FIELD_EVENTS = "field_events"
    OPEN_METEO_EVENTS = "open_meteo_events"


class WeatherMessage(BaseModel):
    """Uma coleta de um talhão: as horas novas, na ordem da coleta (ADR-0034)."""

    model_config = ConfigDict(frozen=True)

    source: Literal[Source.OPEN_METEO_EVENTS] = Source.OPEN_METEO_EVENTS
    event_ids: Annotated[list[UUID], Field(min_length=1)]
    tenant_id: str
    field_id: str


class FieldEventMessage(BaseModel):
    model_config = ConfigDict(frozen=True)

    source: Literal[Source.FIELD_EVENTS] = Source.FIELD_EVENTS
    event_id: UUID
    tenant_id: str
    field_id: str


EventMessage = Annotated[WeatherMessage | FieldEventMessage, Field(discriminator="source")]
_MESSAGE: TypeAdapter[WeatherMessage | FieldEventMessage] = TypeAdapter(EventMessage)


def parse(body: str) -> WeatherMessage | FieldEventMessage:
    """Valida o corpo JSON da fila; `ValidationError` se não for uma mensagem conhecida."""
    return _MESSAGE.validate_json(body)
