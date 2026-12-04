"""Caso de uso: republicar eventos que ficaram `received` sem chegar ao worker (ADR-0033)."""

from collections.abc import Mapping
from datetime import timedelta
from typing import Protocol

from agrovigilance.application.ingest_field_event import Publisher
from agrovigilance.domain.event_message import FieldEventMessage, Source, WeatherMessage
from agrovigilance.domain.raw_event import RawEvent

BATCH = 1000  # ids por mensagem de clima, longe do limite de 256 KiB da SQS (ADR-0034)


class ReceivedEvents(Protocol):
    def list_received(self, older_than: timedelta) -> list[RawEvent]: ...


def find_received(
    sources: Mapping[Source, ReceivedEvents], older_than: timedelta
) -> list[tuple[Source, RawEvent]]:
    return [
        (name, event)
        for name, source in sources.items()
        for event in source.list_received(older_than)
    ]


def republish(found: list[tuple[Source, RawEvent]], publisher: Publisher) -> dict[Source, int]:
    """Mesma mensagem fina da ingestão; o worker é idempotente, então duplicata é inofensiva."""
    counts: dict[Source, int] = dict.fromkeys(Source, 0)
    weather: dict[tuple[str, str], list[RawEvent]] = {}
    for source, event in found:
        counts[source] += 1
        if source == Source.OPEN_METEO_EVENTS:
            weather.setdefault((event.tenant_id, event.field_id), []).append(event)
            continue
        publisher.publish(
            FieldEventMessage(event_id=event.id, tenant_id=event.tenant_id, field_id=event.field_id)
        )
    # shortcut: o lote de 1000 pode partir uma coleta só se houver mais de 5 coletas presas do talhão; o worker aceita.
    for (tenant_id, field_id), events in weather.items():
        for start in range(0, len(events), BATCH):
            publisher.publish(
                WeatherMessage(
                    event_ids=[e.id for e in events[start : start + BATCH]],
                    tenant_id=tenant_id,
                    field_id=field_id,
                )
            )
    return counts
