"""Contrato poller → worker: o que a coleta grava no raw é o que o worker lê e aceita (ADR-0018, ADR-0019)."""

import uuid
from datetime import UTC, datetime

import psycopg
import pytest

from agrovigilance.application import ingest_weather
from agrovigilance.application.process_event import process_weather
from agrovigilance.domain.raw_event import RawEvent
from agrovigilance.entrypoints.worker import handlers_for
from agrovigilance.infrastructure.database.raw.open_meteo_events.repository import (
    OpenMeteoEventRepository,
)
from agrovigilance.infrastructure.open_meteo import client
from tests.fixtures.open_meteo import HOURS, NoopPublisher, api_response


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
