"""Contrato republicação → worker: a mensagem republicada é aceita pelo `handle` real (CA8) e republicar não duplica (CA7)."""

import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from agrovigilance.application import ingest_field_event, ingest_weather
from agrovigilance.application.process_event import handle
from agrovigilance.application.republish_received import find_received, republish
from agrovigilance.domain.field_event import FieldEvent
from agrovigilance.domain.weather_reading import WeatherReading
from agrovigilance.entrypoints.worker import handlers_for
from agrovigilance.infrastructure.database.raw.field_events.repository import FieldEventRepository
from agrovigilance.infrastructure.database.raw.open_meteo_events.repository import (
    OpenMeteoEventRepository,
)
from tests.fixtures.alerts import SCHEDULED
from tests.fixtures.open_meteo import NoopPublisher

pytestmark = pytest.mark.integration

HOURS = 12  # a previsão precisa cobrir a janela inteira para o alerta sair


def _weather(hour):
    return {
        "utc_offset_seconds": 0,
        "hourly_units": {
            "temperature_2m": "°C",
            "relative_humidity_2m": "%",
            "precipitation_probability": "%",
            "wind_speed_10m": "km/h",
        },
        "hourly": {
            "time": hour.strftime("%Y-%m-%dT%H:%M"),
            "temperature_2m": 28.4,
            "relative_humidity_2m": 61,
            "precipitation_probability": 10,
            "wind_speed_10m": 14.2,  # acima do limite de deriva: gera alerta
        },
    }


class _Capture:
    def __init__(self):
        self.messages = []

    def publish(self, message):
        self.messages.append(message)


def _stuck_events(conn, tenant):
    """Um apontamento e uma hora gravados no raw sem publicar, `received` há 1 dia."""
    body = {
        "tenant_id": tenant,
        "field_id": "f1",
        "type": "pulverizacao_agendada",
        "occurred_at": "2026-11-25T10:00:00-03:00",
        "source_event_id": uuid.uuid4().hex,
        "scheduled_for": SCHEDULED.isoformat(),
        "product": "Opera",
        "equipment": "trator",
    }
    ingest_field_event.ingest(
        FieldEvent.model_validate(body), body, FieldEventRepository(conn), NoopPublisher()
    )
    hours = [SCHEDULED + timedelta(hours=h) for h in range(HOURS)]
    readings = [WeatherReading(tenant, "f1", h, datetime.now(UTC), _weather(h)) for h in hours]
    ingest_weather.ingest(readings, OpenMeteoEventRepository(conn), NoopPublisher())
    for table in ("field_events", "open_meteo_events"):
        conn.execute(f"UPDATE raw.{table} SET ingested_at = now() - interval '1 day'")  # noqa: S608 — tabela fixa do teste


def _sources(conn):
    return {
        "field_events": FieldEventRepository(conn),
        "open_meteo_events": OpenMeteoEventRepository(conn),
    }


def _state(conn):
    return {
        "forecasts": conn.execute("SELECT count(*) FROM core.weather_forecasts").fetchone()[0],
        "operations": conn.execute("SELECT count(*) FROM core.field_operations").fetchone()[0],
        "snapshot": conn.execute(
            "SELECT to_jsonb(s) - 'updated_at' FROM read.field_snapshot s ORDER BY tenant_id, field_id"
        ).fetchall(),
        "alerts": conn.execute("SELECT count(*) FROM core.alerts").fetchone()[0],
        "status": conn.execute(
            "SELECT status FROM raw.field_events UNION ALL SELECT status FROM raw.open_meteo_events"
        ).fetchall(),
    }


def test_ca8_republished_message_is_accepted_by_the_real_handle_for_both_sources(db, tenant):
    with psycopg.connect(db, autocommit=True) as conn:
        _stuck_events(conn, tenant)
        publisher = _Capture()
        counts = republish(find_received(_sources(conn), timedelta(minutes=15)), publisher)
        assert counts == {"field_events": 1, "open_meteo_events": HOURS}

        statuses = [handle(m.model_dump_json(), handlers_for(conn)) for m in publisher.messages]

        assert statuses == ["processed"] * 2  # o apontamento e a coleta agrupada (ADR-0034)
        state = _state(conn)
        assert find_received(_sources(conn), timedelta(0)) == []
    assert state["forecasts"] == HOURS and state["operations"] == 1
    [(snapshot,)] = state["snapshot"]
    assert datetime.fromisoformat(snapshot["scheduled_spraying_for"]) == SCHEDULED
    assert state["status"] == [("processed",)] * (1 + HOURS)
    assert [s.source for s in publisher.messages].count("field_events") == 1


def test_ca7_republishing_twice_duplicates_nothing(db, tenant):
    with psycopg.connect(db, autocommit=True) as conn:
        _stuck_events(conn, tenant)
        handlers = handlers_for(conn)
        first = _Capture()
        republish(find_received(_sources(conn), timedelta(minutes=15)), first)
        for message in first.messages:
            handle(message.model_dump_json(), handlers)
        after_first = _state(conn)

        # Segunda varredura sem nada preso e uma mensagem republicada à força (a original ainda na fila).
        assert find_received(_sources(conn), timedelta(minutes=15)) == []
        for message in first.messages:
            handle(message.model_dump_json(), handlers)

        assert _state(conn) == after_first
    assert after_first["forecasts"] == HOURS
    assert after_first["operations"] == 1
    assert after_first["alerts"] == 1
    [(snapshot,)] = after_first["snapshot"]
    assert datetime.fromisoformat(snapshot["scheduled_spraying_for"]) == SCHEDULED
