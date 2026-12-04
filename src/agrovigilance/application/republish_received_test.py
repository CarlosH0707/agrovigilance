import json
import uuid
from datetime import UTC, datetime, timedelta

from agrovigilance.application.republish_received import find_received, republish
from agrovigilance.domain.event_message import FieldEventMessage, Source, WeatherMessage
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

    assert [type(m) for m in publisher.messages] == [FieldEventMessage, WeatherMessage]
    assert [json.loads(m.model_dump_json()) for m in publisher.messages] == [
        {"source": "field_events", "event_id": str(a.id), "tenant_id": "t1", "field_id": "f1"},
        {
            "source": "open_meteo_events",
            "event_ids": [str(b.id)],
            "tenant_id": "t2",
            "field_id": "f2",
        },
    ]
    assert counts == {"field_events": 1, "open_meteo_events": 1}


def test_ca5_republish_counts_per_source_and_both_sources_always_appear():
    publisher = FakePublisher()

    assert republish([], publisher) == {"field_events": 0, "open_meteo_events": 0}
    assert publisher.messages == []

    found = [("field_events", raw()), ("field_events", raw()), ("field_events", raw())]
    assert republish(found, FakePublisher()) == {"field_events": 3, "open_meteo_events": 0}


def _weather(n, tenant="t1", field="f1"):
    return [("open_meteo_events", raw(tenant, field)) for _ in range(n)]


def _by_field(messages):
    grouped = {}
    for m in messages:
        assert isinstance(m, WeatherMessage) and m.source is Source.OPEN_METEO_EVENTS
        grouped.setdefault((m.tenant_id, m.field_id), []).extend(str(i) for i in m.event_ids)
    return grouped


def test_ca6_weather_is_grouped_by_tenant_and_field_keeping_the_given_order():
    a1, b1, a2, c1, a3 = (
        ("open_meteo_events", raw(t, f))
        for t, f in [("t1", "f1"), ("t1", "f2"), ("t1", "f1"), ("t2", "f1"), ("t1", "f1")]
    )
    publisher = FakePublisher()

    counts = republish([a1, b1, a2, c1, a3], publisher)

    assert len(publisher.messages) == 3  # um por (tenant, talhão); t2/f1 não se mistura com t1/f1
    assert _by_field(publisher.messages) == {
        ("t1", "f1"): [str(a1[1].id), str(a2[1].id), str(a3[1].id)],
        ("t1", "f2"): [str(b1[1].id)],
        ("t2", "f1"): [str(c1[1].id)],
    }
    assert counts == {"field_events": 0, "open_meteo_events": 5}  # a contagem é por evento


def test_ca6_weather_batches_have_at_most_1000_ids_and_lose_none():
    found = _weather(2500)
    publisher = FakePublisher()

    counts = republish(found, publisher)

    assert [len(m.event_ids) for m in publisher.messages] == [1000, 1000, 500]
    assert _by_field(publisher.messages) == {("t1", "f1"): [str(e.id) for _, e in found]}
    assert counts["open_meteo_events"] == 2500


def test_ca6_exactly_1000_ids_is_one_message():
    publisher = FakePublisher()

    republish(_weather(1000), publisher)

    assert [len(m.event_ids) for m in publisher.messages] == [1000]


def test_ca6_field_events_stay_one_message_per_event():
    found = [("field_events", raw()) for _ in range(3)]
    publisher = FakePublisher()

    counts = republish(found, publisher)

    assert [json.loads(m.model_dump_json()) for m in publisher.messages] == [
        {"source": "field_events", "event_id": str(e.id), "tenant_id": "t1", "field_id": "f1"}
        for _, e in found
    ]
    assert counts == {"field_events": 3, "open_meteo_events": 0}


def test_ca4_counts_are_keyed_by_every_source():
    assert set(republish([], FakePublisher())) == set(Source)
