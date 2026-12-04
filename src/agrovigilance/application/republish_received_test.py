import uuid
from datetime import UTC, datetime, timedelta

from agrovigilance.application.republish_received import find_received, republish
from agrovigilance.domain.raw_event import RawEvent

AGE = timedelta(minutes=15)
T0 = datetime(2026, 11, 25, 12, tzinfo=UTC)


def raw(tenant="t1", field="f1"):
    return RawEvent(uuid.uuid4(), tenant, field, T0, T0, {})


class FakeSource:
    def __init__(self, events):
        self.events, self.asked = events, []

    def list_received(self, older_than):
        self.asked.append(older_than)
        return self.events


class FakePublisher:
    def __init__(self):
        self.messages = []

    def publish(self, message):
        self.messages.append(message)


def test_find_received_tags_each_event_with_its_source_and_passes_the_age():
    a, b = raw(), raw("t2", "f2")
    sources = {"field_events": FakeSource([a]), "open_meteo_events": FakeSource([b])}

    found = find_received(sources, AGE)

    assert sorted(found, key=lambda pair: pair[0]) == [
        ("field_events", a),
        ("open_meteo_events", b),
    ]
    assert [s.asked for s in sources.values()] == [[AGE], [AGE]]


def test_ca5_find_received_with_nothing_stuck_is_empty():
    sources = {"field_events": FakeSource([]), "open_meteo_events": FakeSource([])}

    assert find_received(sources, AGE) == []


def test_ca1_ca2_republish_sends_the_thin_message_of_the_ingestion():
    a, b = raw("t1", "f1"), raw("t2", "f2")
    publisher = FakePublisher()

    counts = republish([("field_events", a), ("open_meteo_events", b)], publisher)

    assert publisher.messages == [
        {"source": "field_events", "event_id": str(a.id), "tenant_id": "t1", "field_id": "f1"},
        {"source": "open_meteo_events", "event_id": str(b.id), "tenant_id": "t2", "field_id": "f2"},
    ]
    assert counts == {"field_events": 1, "open_meteo_events": 1}


def test_ca5_republish_counts_per_source_and_both_sources_always_appear():
    publisher = FakePublisher()

    assert republish([], publisher) == {"field_events": 0, "open_meteo_events": 0}
    assert publisher.messages == []

    found = [("field_events", raw()), ("field_events", raw()), ("field_events", raw())]
    assert republish(found, FakePublisher()) == {"field_events": 3, "open_meteo_events": 0}
