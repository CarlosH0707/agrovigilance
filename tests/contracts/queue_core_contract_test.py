"""Contrato fila → core: a SQS Standard entrega duas vezes e o worker aguenta (ADR-0003, ADR-0019)."""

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

        handler(event_id)
        handler(event_id)

        rows = conn.execute("SELECT count(*) FROM core.weather_forecasts").fetchone()[0]
        status = conn.execute("SELECT status FROM raw.open_meteo_events").fetchone()[0]
    assert rows == 1
    assert status == "processed"
