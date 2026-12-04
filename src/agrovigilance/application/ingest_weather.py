"""Caso de uso: gravar cada hora da previsão uma vez e publicar só as novas (ADR-0002, ADR-0004)."""

from collections.abc import Iterable
from datetime import datetime
from typing import Protocol
from uuid import UUID

from agrovigilance.application.ingest_field_event import Publisher
from agrovigilance.domain.event_message import WeatherMessage
from agrovigilance.domain.field import Field
from agrovigilance.domain.weather_reading import WeatherReading, idempotency_key


class WeatherStore(Protocol):
    def insert(self, key: str, reading: WeatherReading) -> UUID | None:
        """Grava e devolve o id; `None` se a chave já existia. Commita antes de voltar."""


def ingest(
    readings: Iterable[WeatherReading], store: WeatherStore, publisher: Publisher
) -> list[UUID]:
    """Devolve os ids das horas novas e publica uma mensagem por coleta, depois de gravar todas (ADR-0034)."""
    new: list[tuple[UUID, WeatherReading]] = []
    for reading in readings:
        event_id = store.insert(idempotency_key(reading), reading)
        if event_id is not None:
            new.append((event_id, reading))
    if new:
        first = new[0][1]
        publisher.publish(
            WeatherMessage(
                event_ids=[event_id for event_id, _ in new],
                tenant_id=first.tenant_id,
                field_id=first.field_id,
            )
        )
    return [event_id for event_id, _ in new]


class ForecastSource(Protocol):
    def __call__(self, field: Field, fetched_at: datetime) -> list[WeatherReading]:
        """Busca a previsão do talhão e quebra em uma leitura por hora."""
        ...


def collect(
    fields: Iterable[Field],
    source: ForecastSource,
    store: WeatherStore,
    publisher: Publisher,
    fetched_at: datetime,
) -> dict[tuple[str, str], list[UUID] | Exception]:
    """Uma coleta por talhão (ADR-0026). A falha de um talhão não impede os outros."""
    results: dict[tuple[str, str], list[UUID] | Exception] = {}
    for field in fields:
        key = (field.producer_id, field.field_id)
        try:
            results[key] = ingest(source(field, fetched_at), store, publisher)
        except Exception as error:  # noqa: BLE001 — um talhão com problema não para os outros
            results[key] = error
    return results
