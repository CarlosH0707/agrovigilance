import json
import uuid
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from agrovigilance.application.ingest_weather import collect, ingest
from agrovigilance.domain.event_message import WeatherMessage
from agrovigilance.domain.field import Field
from agrovigilance.domain.weather_reading import WeatherReading

FETCHED = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)


def readings(fetched_at=FETCHED, hours=3):
    start = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
    return [
        WeatherReading("t1", "f1", start + timedelta(hours=h), fetched_at, {"h": h})
        for h in range(hours)
    ]


class FakeStore:
    def __init__(self):
        self.rows = {}

    def insert(self, key, reading):
        if key in self.rows:
            return None
        self.rows[key] = uuid.uuid4()
        return self.rows[key]


class FakePublisher:
    def __init__(self, store=None):
        self.messages, self.store, self.stored_when_published = [], store, []

    def publish(self, message):
        self.messages.append(message)
        if self.store is not None:
            self.stored_when_published.append(len(self.store.rows))


def test_each_new_hour_is_stored_and_published():
    store, publisher = FakeStore(), FakePublisher()

    new_ids = ingest(readings(), store, publisher)

    assert len(new_ids) == 3
    [message] = publisher.messages
    assert isinstance(message, WeatherMessage)
    # CA5: o corpo JSON mantém as chaves e valores da main.
    assert json.loads(message.model_dump_json()) == {
        "source": "open_meteo_events",
        "event_ids": [str(i) for i in new_ids],
        "tenant_id": "t1",
        "field_id": "f1",
    }


def test_same_fetch_hour_twice_publishes_nothing_new():
    store, publisher = FakeStore(), FakePublisher()
    ingest(readings(), store, publisher)

    assert ingest(readings(fetched_at=FETCHED + timedelta(minutes=30)), store, publisher) == []
    assert len(store.rows) == 3
    assert len(publisher.messages) == 1


def test_next_fetch_hour_is_a_new_version():
    store, publisher = FakeStore(), FakePublisher()
    ingest(readings(), store, publisher)

    assert len(ingest(readings(fetched_at=FETCHED + timedelta(hours=1)), store, publisher)) == 3
    assert len(publisher.messages) == 2


def field(field_id, producer_id="p1"):
    return Field(
        producer_id=producer_id,
        field_id=field_id,
        name=field_id,
        crop="cafe",
        area_ha=None,
        latitude=-19.0,
        longitude=-40.0,
        region="ES",
        timezone=ZoneInfo("America/Sao_Paulo"),
        temperature_tolerable_max_c=None,
    )


def test_collect_reads_each_field_with_its_own_ids():
    store, publisher = FakeStore(), FakePublisher()

    def source(f, fetched_at):
        start = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
        return [WeatherReading(f.producer_id, f.field_id, start, fetched_at, {})]

    results = collect([field("a"), field("b", "p2")], source, store, publisher, FETCHED)

    assert {k: len(v) for k, v in results.items()} == {("p1", "a"): 1, ("p2", "b"): 1}
    assert {(m.tenant_id, m.field_id) for m in publisher.messages} == {
        ("p1", "a"),
        ("p2", "b"),
    }


def test_collect_keeps_going_when_one_field_fails():
    store, publisher = FakeStore(), FakePublisher()

    def source(f, fetched_at):
        if f.field_id == "a":
            raise TimeoutError("Open-Meteo fora")
        return readings(fetched_at)

    results = collect([field("a"), field("b")], source, store, publisher, FETCHED)

    assert isinstance(results[("p1", "a")], TimeoutError)
    assert len(results[("p1", "b")]) == 3


def test_ca6_field_with_invalid_response_does_not_stop_the_others():
    store, publisher = FakeStore(), FakePublisher()

    def source(f, fetched_at):
        if f.field_id == "a":
            raise ValueError("resposta fora do formato")  # o que parse_forecast levanta
        return readings(fetched_at)

    results = collect([field("a"), field("b"), field("c")], source, store, publisher, FETCHED)

    assert isinstance(results[("p1", "a")], ValueError)
    assert len(results[("p1", "b")]) == 3
    assert len(results[("p1", "c")]) == 0  # mesmas horas de "b": já gravadas
    assert len(store.rows) == 3
    assert len(publisher.messages) == 1


def test_ca2_collection_publishes_one_message_with_ids_in_collection_order_after_all_inserts():
    store = FakeStore()
    publisher = FakePublisher(store)

    new_ids = ingest(readings(hours=5), store, publisher)

    [message] = publisher.messages
    assert message.event_ids == new_ids
    assert [store.rows[k] for k in store.rows] == new_ids  # a ordem da coleta é a da gravação
    assert publisher.stored_when_published == [5]


def test_ca2_recollection_in_the_same_bucket_publishes_nothing():
    store, publisher = FakeStore(), FakePublisher()
    ingest(readings(), store, publisher)
    publisher.messages.clear()

    assert ingest(readings(fetched_at=FETCHED + timedelta(minutes=30)), store, publisher) == []
    assert publisher.messages == []


def test_ca2_only_new_hours_go_in_the_message_of_a_partial_recollection():
    store, publisher = FakeStore(), FakePublisher()
    ingest(readings(hours=2), store, publisher)

    new_ids = ingest(readings(hours=4), store, publisher)

    assert len(new_ids) == 2
    assert publisher.messages[-1].event_ids == new_ids


def test_ca2_two_fields_publish_two_messages():
    store, publisher = FakeStore(), FakePublisher()

    def source(f, fetched_at):
        start = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)
        return [
            WeatherReading(f.producer_id, f.field_id, start + timedelta(hours=h), fetched_at, {})
            for h in range(3)
        ]

    collect([field("a"), field("b")], source, store, publisher, FETCHED)

    assert [(m.tenant_id, m.field_id, len(m.event_ids)) for m in publisher.messages] == [
        ("p1", "a", 3),
        ("p1", "b", 3),
    ]
