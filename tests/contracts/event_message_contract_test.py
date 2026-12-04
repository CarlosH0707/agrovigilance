"""Contrato produtores → worker (CA4, CA5): o corpo que cada produtor publica é aceito pelo `handle` real.

Código real dos dois lados (ingestões, republicação, EventsPublisher, handle, handlers_for); só o
banco e a SQS são falsos. A versão com banco e fila de verdade está em tests/integration/.
"""

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from agrovigilance.application import ingest_field_event, ingest_weather
from agrovigilance.application.process_event import handle
from agrovigilance.application.republish_received import republish
from agrovigilance.domain.event_message import Source
from agrovigilance.domain.field_event import FieldEvent
from agrovigilance.domain.raw_event import RawEvent, RawStatus
from agrovigilance.domain.weather_reading import WeatherReading
from agrovigilance.infrastructure.queues.events.publisher import EventsPublisher

TENANT = "7b0e1f3a-5c2d-4e8b-9a61-3f4d2c1b0a99"
NOW = datetime(2026, 11, 25, 12, tzinfo=UTC)


class _SQS:
    def __init__(self):
        self.bodies = []

    def send_message(self, QueueUrl, MessageBody):
        self.bodies.append(MessageBody)


class _Store:
    def insert(self, *args):
        return uuid.uuid4()


def _recording_handlers():
    seen = []
    return seen, {
        Source.FIELD_EVENTS: lambda event_id: (
            seen.append(("field", event_id)) or RawStatus.PROCESSED
        ),
        Source.OPEN_METEO_EVENTS: lambda ids: (
            seen.append(("weather", list(ids))) or RawStatus.PROCESSED
        ),
    }


def _bodies_from_producers():
    sqs = _SQS()
    publisher = EventsPublisher(sqs, "http://sqs/q")
    body = {
        "tenant_id": TENANT,
        "field_id": "f1",
        "type": "pulverizacao_agendada",
        "occurred_at": "2026-11-25T10:00:00Z",
    }
    field_id = ingest_field_event.ingest(FieldEvent.model_validate(body), body, _Store(), publisher)
    readings = [WeatherReading(TENANT, "f1", NOW + timedelta(hours=h), NOW, {}) for h in range(3)]
    weather_ids = ingest_weather.ingest(readings, _Store(), publisher)
    raws = [RawEvent(uuid.uuid4(), TENANT, "f1", NOW, NOW, {}) for _ in range(2)]
    republish([(Source.FIELD_EVENTS, raws[0]), (Source.OPEN_METEO_EVENTS, raws[1])], publisher)
    return sqs.bodies, field_id, weather_ids, raws


def test_ca4_every_message_a_producer_publishes_is_accepted_by_the_worker():
    bodies, field_id, weather_ids, raws = _bodies_from_producers()
    seen, handlers = _recording_handlers()

    statuses = [handle(body, handlers) for body in bodies]

    assert len(bodies) == 4  # API, coleta, republicação de cada fonte
    assert statuses == [RawStatus.PROCESSED] * 4
    assert seen == [
        ("field", field_id),
        ("weather", weather_ids),
        ("field", raws[0].id),
        ("weather", [raws[1].id]),
    ]


@pytest.mark.parametrize("source", list(Source))
def test_ca4_republish_covers_every_source(source):
    sqs = _SQS()

    counts = republish(
        [(source, RawEvent(uuid.uuid4(), TENANT, "f1", NOW, NOW, {}))], EventsPublisher(sqs, "q")
    )

    assert counts[source] == 1 and len(sqs.bodies) == 1
    assert json.loads(sqs.bodies[0])["source"] == source.value


def test_ca5_body_in_the_format_of_main_reaches_the_new_worker():
    one, ids = uuid.uuid4(), [uuid.uuid4(), uuid.uuid4()]
    old = [
        json.dumps(
            {"source": "field_events", "event_id": str(one), "tenant_id": "t1", "field_id": "f1"}
        ),
        json.dumps(
            {
                "source": "open_meteo_events",
                "event_ids": [str(i) for i in ids],
                "tenant_id": "t1",
                "field_id": "f1",
            }
        ),
    ]
    seen, handlers = _recording_handlers()

    for body in old:
        handle(body, handlers)

    assert seen == [("field", one), ("weather", ids)]


def test_ca5_published_json_has_exactly_the_keys_of_main():
    bodies, *_ = _bodies_from_producers()

    keys = [set(json.loads(b)) for b in bodies]

    assert keys == [
        {"source", "event_id", "tenant_id", "field_id"},
        {"source", "event_ids", "tenant_id", "field_id"},
        {"source", "event_id", "tenant_id", "field_id"},
        {"source", "event_ids", "tenant_id", "field_id"},
    ]
