"""Contrato poller → worker: o que a coleta grava no raw é o que o worker lê e aceita (ADR-0018, ADR-0019)."""

import uuid
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import psycopg
import pytest

from agrovigilance.application import ingest_weather
from agrovigilance.application.process_event import process_weather
from agrovigilance.domain.field import Field
from agrovigilance.domain.raw_event import RawEvent
from agrovigilance.domain.weather_forecast import from_raw
from agrovigilance.entrypoints.worker import handlers_for
from agrovigilance.infrastructure.database.raw.open_meteo_events.repository import (
    OpenMeteoEventRepository,
)
from agrovigilance.infrastructure.open_meteo import client
from tests.fixtures.open_meteo import HOURS, NoopPublisher, api_response


class _Store:
    def __init__(self):
        self.rows = []

    def insert(self, key, reading):
        self.rows.append(reading)
        return uuid.uuid4()


class _Publisher:
    def __init__(self):
        self.messages = []

    def publish(self, message):
        self.messages.append(message)


def _field(field_id):
    return Field("p1", field_id, field_id, "cafe", None, -19.0, -40.0, "ES", ZoneInfo("UTC"), None)


class _Spy:
    """Raw, core e snapshot falsos em memória; o que importa (from_raw e process_weather) é real."""

    def __init__(self, reading, occurred_at=None, ingested_at=None):
        self.reading, self.core, self.status = reading, [], None
        self.occurred_at = occurred_at or reading.target_hour
        self.ingested_at = ingested_at or reading.fetched_at

    def get(self, event_id):
        r = self.reading
        return RawEvent(
            event_id, r.tenant_id, r.field_id, self.occurred_at, self.ingested_at, r.payload
        )

    def set_status(self, event_id, status):
        self.status = status

    def insert(self, item):
        self.core.append(item)

    def refresh(self, *_):
        pass


def _readings():
    return client.parse_forecast(api_response(), "t1", "f1", datetime.now(UTC))


def test_fetched_at_is_the_ingestion_time_without_docker():
    """ADR-0018: `fetched_at` é a hora da coleta (`ingested_at`), não a hora prevista (`occurred_at`)."""
    ingested = datetime(2026, 1, 1, 12, tzinfo=UTC)
    spy = _Spy(_readings()[0], occurred_at=datetime(2026, 1, 1, tzinfo=UTC), ingested_at=ingested)

    process_weather(uuid.uuid4(), spy, spy, spy, lambda *_: None)

    assert spy.core[0].fetched_at == ingested
    assert spy.status == "processed"


def test_poller_output_is_accepted_by_the_worker_without_docker():
    """ADR-0019: a resposta montada de `client.HOURLY` passa pela conversão do worker, hora a hora."""
    spies = [_Spy(reading) for reading in _readings()]

    for spy in spies:
        process_weather(uuid.uuid4(), spy, spy, spy, lambda *_: None)

    assert [s.status for s in spies] == ["processed"] * len(HOURS)
    assert all(len(s.core) == 1 for s in spies)


def _drop(d, key):
    return {k: v for k, v in d.items() if k != key}


def _invalid_responses():
    """Respostas fora do formato (CA1-CA4); coleta e worker precisam concordar em todas."""
    ok = api_response()
    hourly, units = ok["hourly"], ok["hourly_units"]
    cases = {
        "offset_missing": _drop(ok, "utc_offset_seconds"),
        "offset_not_utc": {**ok, "utc_offset_seconds": -10800},
        "units_missing": _drop(ok, "hourly_units"),
        "unit_other": {**ok, "hourly_units": {**units, "wind_speed_10m": "m/s"}},
        "value_nan": {**ok, "hourly": {**hourly, "temperature_2m": [1.0, float("nan"), 3.0]}},
        "value_string": {**ok, "hourly": {**hourly, "temperature_2m": [1.0, "abc", 3.0]}},
        "value_bool": {**ok, "hourly": {**hourly, "wind_speed_10m": [1.0, True, 3.0]}},
        "time_with_offset": {**ok, "hourly": {**hourly, "time": [*HOURS[:2], "2026-01-01T02:00Z"]}},
    }
    for name in client.HOURLY:
        cases[f"variable_missing_{name}"] = {**ok, "hourly": _drop(hourly, name)}
    return cases


_METADATA_DEFECTS = {"offset_missing", "offset_not_utc", "units_missing", "unit_other"}


def _worker_payloads(response):
    """Como a coleta grava cada hora (resposta como veio, `hourly` recortado), sem passar por ela."""
    hourly = response["hourly"]
    meta = _drop(response, "hourly")
    return [
        {**meta, "hourly": {k: v[i] for k, v in hourly.items() if i < len(v)}}
        for i in range(len(hourly["time"]))
    ]


@pytest.mark.parametrize("name", list(_invalid_responses()))
def test_collection_and_worker_refuse_the_same_invalid_responses(name):
    """Uma regra, um dono: o que a coleta recusa o worker também recusaria (e vice-versa)."""
    response = _invalid_responses()[name]

    with pytest.raises(ValueError):
        client.parse_forecast(response, "t1", "f1", datetime.now(UTC))

    # Defeito de metadado reprova todas as horas; defeito de valor/hora, ao menos a hora ruim.
    refused = 0
    for payload in _worker_payloads(response):
        try:
            from_raw(uuid.uuid4(), "t1", "f1", datetime.now(UTC), payload)
        except ValueError:
            refused += 1
    if name in _METADATA_DEFECTS:
        assert refused == len(HOURS)
    else:
        assert refused >= 1


def test_ca6_invalid_response_through_collect_leaves_raw_and_queue_empty_and_others_run():
    """Coleta real (collect + parse_forecast): talhão com resposta inválida não grava nem publica."""
    bad = _invalid_responses()["value_string"]
    store, publisher = _Store(), _Publisher()
    fields = [_field("a"), _field("b")]

    def source(f, fetched_at):
        response = bad if f.field_id == "a" else api_response()
        return client.parse_forecast(response, f.producer_id, f.field_id, fetched_at)

    results = ingest_weather.collect(fields, source, store, publisher, datetime.now(UTC))

    assert isinstance(results[("p1", "a")], ValueError)
    assert len(results[("p1", "b")]) == len(HOURS)
    assert {m["field_id"] for m in publisher.messages} == {"b"}
    assert {r.field_id for r in store.rows} == {"b"}


def test_valid_response_is_accepted_by_collection_and_every_hour_by_worker():
    response = api_response()

    assert len(client.parse_forecast(response, "t1", "f1", datetime.now(UTC))) == len(HOURS)
    for payload in _worker_payloads(response):
        from_raw(uuid.uuid4(), "t1", "f1", datetime.now(UTC), payload)


@pytest.mark.integration
def test_fetched_at_comes_from_the_collection(db, tenant):
    """ADR-0018: o handler real grava `core.weather_forecasts.fetched_at == raw.ingested_at`."""
    readings = client.parse_forecast(api_response(), tenant, "f1", datetime.now(UTC))[:1]
    with psycopg.connect(db, autocommit=True) as conn:
        [event_id] = ingest_weather.ingest(
            readings, OpenMeteoEventRepository(conn), NoopPublisher()
        )

        handlers_for(conn)["open_meteo_events"](event_id)

        [(occurred_at, ingested_at)] = conn.execute(
            "SELECT occurred_at, ingested_at FROM raw.open_meteo_events"
        ).fetchall()
        [(fetched_at,)] = conn.execute("SELECT fetched_at FROM core.weather_forecasts").fetchall()
    assert occurred_at != ingested_at
    assert fetched_at == ingested_at


@pytest.mark.integration
def test_everything_the_poller_stores_the_worker_accepts(db, tenant):
    """ADR-0019: poller (parse_forecast + ingest) e worker reais, todas as horas chegam a core."""
    readings = client.parse_forecast(api_response(), tenant, "f1", datetime.now(UTC))
    with psycopg.connect(db, autocommit=True) as conn:
        ids = ingest_weather.ingest(readings, OpenMeteoEventRepository(conn), NoopPublisher())

        statuses = [handlers_for(conn)["open_meteo_events"](event_id) for event_id in ids]

        stored = conn.execute("SELECT count(*) FROM core.weather_forecasts").fetchone()[0]
        raw_status = conn.execute("SELECT DISTINCT status FROM raw.open_meteo_events").fetchall()
    assert statuses == ["processed"] * len(HOURS)
    assert stored == len(HOURS)
    assert raw_status == [("processed",)]
