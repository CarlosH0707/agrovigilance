from unittest.mock import MagicMock

from agrovigilance.domain.event_message import Source
from agrovigilance.domain.raw_event import RawStatus
from agrovigilance.entrypoints.worker import handlers_for, process_messages
from agrovigilance.infrastructure.queues.events.consumer import ReceivedMessage

OK = '{"source": "field_events", "event_id": "019ab000-0000-7000-8000-000000000001", "tenant_id": "t1", "field_id": "f1"}'
BOOM = (
    '{"source": "open_meteo_events", "event_ids": ["019ab000-0000-7000-8000-000000000002"],'
    ' "tenant_id": "t1", "field_id": "f1"}'
)
OLD_WEATHER = (
    '{"source": "open_meteo_events", "event_id": "019ab000-0000-7000-8000-000000000003",'
    ' "tenant_id": "t1", "field_id": "f1"}'
)


class FakeConsumer:
    def __init__(self):
        self.deleted = []

    def delete(self, message):
        self.deleted.append(message.receipt_handle)


def failing(_event_ids):
    raise RuntimeError("banco fora")


def test_deletes_only_what_succeeded():
    consumer = FakeConsumer()
    messages = [
        ReceivedMessage(OK, "r-ok"),
        ReceivedMessage(BOOM, "r-boom"),
        ReceivedMessage("lixo", "r-lixo"),
    ]
    handlers = {
        Source.FIELD_EVENTS: lambda _: RawStatus.PROCESSED,
        Source.OPEN_METEO_EVENTS: failing,
    }

    assert process_messages(messages, handlers, consumer) == 1
    assert consumer.deleted == ["r-ok"]  # as outras voltam para a fila e contam para a DLQ


def test_ca7_old_weather_message_is_not_deleted_and_never_reaches_the_handler():
    consumer, called = FakeConsumer(), []
    handlers = {
        Source.FIELD_EVENTS: lambda _: RawStatus.PROCESSED,
        Source.OPEN_METEO_EVENTS: lambda ids: called.append(ids) or RawStatus.PROCESSED,
    }

    done = process_messages([ReceivedMessage(OLD_WEATHER, "r-old")], handlers, consumer)

    assert done == 0
    assert consumer.deleted == [] and called == []


def test_ca4_every_source_has_a_handler():
    assert set(handlers_for(MagicMock())) == set(Source)
