"""Caso de uso: republicar eventos que ficaram `received` sem chegar ao worker (ADR-0033)."""

from collections.abc import Mapping
from datetime import timedelta
from typing import Protocol

from agrovigilance.application.ingest_field_event import Publisher
from agrovigilance.domain.raw_event import RawEvent

SOURCES = ("field_events", "open_meteo_events")


class ReceivedEvents(Protocol):
    def list_received(self, older_than: timedelta) -> list[RawEvent]: ...


def find_received(
    sources: Mapping[str, ReceivedEvents], older_than: timedelta
) -> list[tuple[str, RawEvent]]:
    return [
        (name, event)
        for name, source in sources.items()
        for event in source.list_received(older_than)
    ]


def republish(found: list[tuple[str, RawEvent]], publisher: Publisher) -> dict[str, int]:
    """Mesma mensagem fina da ingestão; o worker é idempotente, então duplicata é inofensiva."""
    counts = dict.fromkeys(SOURCES, 0)
    for source, event in found:
        publisher.publish(
            {
                "source": source,
                "event_id": str(event.id),
                "tenant_id": event.tenant_id,
                "field_id": event.field_id,
            }
        )
        counts[source] += 1
    return counts
