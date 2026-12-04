"""Contrato fila → core: a SQS Standard entrega duas vezes e o worker aguenta (ADR-0003, ADR-0019)."""

import uuid
from datetime import UTC, datetime

import psycopg
import pytest

from agrovigilance.application import ingest_weather
from agrovigilance.entrypoints.worker import handlers_for
from agrovigilance.infrastructure.database.raw.open_meteo_events.repository import (
    OpenMeteoEventRepository,
)
from agrovigilance.infrastructure.open_meteo import client
from tests.fixtures.open_meteo import HOURS, NoopPublisher, api_response


@pytest.mark.integration
def test_weather_redelivery_is_harmless(db, tenant):
    """ADR-0019: o mesmo `event_id` duas vezes não levanta, não duplica o core e o raw fica `processed`."""
    [reading] = client.parse_forecast(api_response(HOURS[:1]), tenant, "f1", datetime.now(UTC))
    with psycopg.connect(db, autocommit=True) as conn:
        [event_id] = ingest_weather.ingest(
            [reading], OpenMeteoEventRepository(conn), NoopPublisher()
        )
        handler = handlers_for(conn)["open_meteo_events"]

        handler([event_id])
        handler([event_id])

        rows = conn.execute("SELECT count(*) FROM core.weather_forecasts").fetchone()[0]
        status = conn.execute("SELECT status FROM raw.open_meteo_events").fetchone()[0]
    assert rows == 1
    assert status == "processed"


def _collection(conn, tenant):
    readings = client.parse_forecast(api_response(), tenant, "f1", datetime.now(UTC))
    return ingest_weather.ingest(readings, OpenMeteoEventRepository(conn), NoopPublisher())


def _state(conn):
    return {
        "core": conn.execute(
            "SELECT raw_event_id, target_hour, fetched_at FROM core.weather_forecasts ORDER BY 1"
        ).fetchall(),
        "snapshot": conn.execute(
            "SELECT to_jsonb(s) - 'updated_at' FROM read.field_snapshot s"
        ).fetchall(),
        "alerts": conn.execute("SELECT count(*) FROM core.alerts").fetchone()[0],
        "status": conn.execute("SELECT status FROM raw.open_meteo_events").fetchall(),
    }


@pytest.mark.integration
def test_ca3_collection_message_fills_core_snapshot_and_marks_every_raw_row(db, tenant):
    with psycopg.connect(db, autocommit=True) as conn:
        ids = _collection(conn, tenant)

        status = handlers_for(conn)["open_meteo_events"](ids)

        state = _state(conn)
    assert status == "processed"
    assert sorted(r[0] for r in state["core"]) == sorted(ids)
    assert len(state["snapshot"]) == 1
    assert state["status"] == [("processed",)] * len(HOURS)


@pytest.mark.integration
@pytest.mark.parametrize("defect", ["missing_id", "invalid_hour"])
def test_ca4_a_bad_hour_leaves_core_snapshot_alerts_and_raw_untouched(db, tenant, defect):
    with psycopg.connect(db, autocommit=True) as conn:
        ids = _collection(conn, tenant)
        before = _state(conn)
        if defect == "missing_id":
            ids = [*ids, uuid.uuid4()]
        else:
            conn.execute(
                "UPDATE raw.open_meteo_events SET payload = payload - 'hourly_units' WHERE id = %s",
                (ids[-1],),
            )

        with pytest.raises(LookupError if defect == "missing_id" else ValueError):
            handlers_for(conn)["open_meteo_events"](ids)

        after = _state(conn)
    assert after == before
    assert after["core"] == [] and after["snapshot"] == []
    assert after["status"] == [("received",)] * len(HOURS)


@pytest.mark.integration
def test_ca5_collection_redelivery_keeps_core_snapshot_and_alerts(db, tenant):
    with psycopg.connect(db, autocommit=True) as conn:
        ids = _collection(conn, tenant)
        handler = handlers_for(conn)["open_meteo_events"]
        handler(ids)
        first = _state(conn)

        assert handler(ids) == "processed"

        assert _state(conn) == first
    assert len(first["core"]) == len(HOURS)
    assert first["status"] == [("processed",)] * len(HOURS)
