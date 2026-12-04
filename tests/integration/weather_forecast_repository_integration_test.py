"""`insert_all` do core de previsão: grava todas ou nenhuma, e repetir não faz nada (ADR-0034)."""

import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from agrovigilance.domain.weather_forecast import WeatherForecast
from agrovigilance.infrastructure.database.core.weather_forecasts.repository import (
    WeatherForecastRepository,
)
from scripts.migrate import migrate

pytestmark = pytest.mark.integration

T0 = datetime(2026, 11, 25, 12, tzinfo=UTC)


@pytest.fixture
def conn(db):
    migrate(db)
    with psycopg.connect(db, autocommit=True) as conn:  # autocommit: a transação é a do repositório
        yield conn


def _raw_id(conn, key):
    return conn.execute(
        "INSERT INTO raw.open_meteo_events (idempotency_key, tenant_id, field_id, occurred_at, payload)"
        " VALUES (%s, 't1', 'f1', now(), '{}') RETURNING id",
        (key,),
    ).fetchone()[0]


def _forecast(raw_id, hour):
    return WeatherForecast(
        raw_id, "t1", "f1", T0 + timedelta(hours=hour), T0, 20.0, 60.0, 10.0, 5.0
    )


def _count(conn):
    return conn.execute("SELECT count(*) FROM core.weather_forecasts").fetchone()[0]


def test_insert_all_stores_every_item_and_repeating_does_nothing(conn):
    items = [_forecast(_raw_id(conn, f"k{h}"), h) for h in range(5)]
    repo = WeatherForecastRepository(conn)

    repo.insert_all(items)
    repo.insert_all(items)

    assert _count(conn) == 5


def test_ca4_insert_all_is_all_or_nothing_when_one_item_violates_the_database(conn):
    good = [_forecast(_raw_id(conn, f"k{h}"), h) for h in range(3)]
    orphan = _forecast(uuid.uuid4(), 3)  # raw_event_id sem linha no raw: viola a FK

    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        WeatherForecastRepository(conn).insert_all([*good, orphan])

    assert _count(conn) == 0
