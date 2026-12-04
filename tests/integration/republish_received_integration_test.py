"""list_received: o filtro de status e idade que só o banco garante (CA3)."""

import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from agrovigilance.domain.field_event import FieldEvent, idempotency_key
from agrovigilance.domain.weather_reading import WeatherReading
from agrovigilance.infrastructure.database.raw.field_events.repository import FieldEventRepository
from agrovigilance.infrastructure.database.raw.open_meteo_events.repository import (
    OpenMeteoEventRepository,
)

pytestmark = pytest.mark.integration

AGE = timedelta(minutes=15)


def _field_event(tenant):
    body = {
        "tenant_id": tenant,
        "field_id": "f1",
        "type": "pulverizacao_agendada",
        "occurred_at": "2026-11-25T10:00:00-03:00",
        "source_event_id": uuid.uuid4().hex,
        "scheduled_for": "2026-11-26T07:00:00-03:00",
        "product": "Opera",
        "equipment": "trator",
    }
    return FieldEvent.model_validate(body), body


def _insert_field(conn, tenant):
    event, body = _field_event(tenant)
    return FieldEventRepository(conn).insert(idempotency_key(event), event, body)


def _insert_weather(conn, tenant):
    hour = datetime(2026, 11, 26, 15, tzinfo=UTC) + timedelta(hours=uuid.uuid4().int % 10000)
    reading = WeatherReading(tenant, "f1", hour, datetime.now(UTC), {"h": 1})
    return OpenMeteoEventRepository(conn).insert(uuid.uuid4().hex, reading)


@pytest.mark.parametrize(
    ("table", "insert", "repo"),
    [
        ("field_events", _insert_field, FieldEventRepository),
        ("open_meteo_events", _insert_weather, OpenMeteoEventRepository),
    ],
)
def test_ca3_list_received_returns_only_old_received_oldest_first(db, tenant, table, insert, repo):
    with psycopg.connect(db, autocommit=True) as conn:
        ids = {name: insert(conn, tenant) for name in ("old", "older", "new", "done", "rejected")}
        ages = {"old": 30, "older": 600, "new": 5, "done": 600, "rejected": 600}
        for name, minutes in ages.items():
            conn.execute(
                f"UPDATE raw.{table} SET ingested_at = now() - %s * interval '1 minute' WHERE id = %s",
                (minutes, ids[name]),
            )
        conn.execute(f"UPDATE raw.{table} SET status = 'processed' WHERE id = %s", (ids["done"],))
        conn.execute(
            f"UPDATE raw.{table} SET status = 'rejected' WHERE id = %s", (ids["rejected"],)
        )

        found = repo(conn).list_received(AGE)

    assert [e.id for e in found] == [ids["older"], ids["old"]]
    assert found[0].tenant_id == tenant and found[0].field_id == "f1"
    assert found[0].ingested_at < found[1].ingested_at


@pytest.mark.parametrize("repo", [FieldEventRepository, OpenMeteoEventRepository])
def test_ca3_list_received_on_empty_table_is_empty(db, tenant, repo):
    with psycopg.connect(db, autocommit=True) as conn:
        assert repo(conn).list_received(AGE) == []


def test_ca3_list_received_honours_the_given_age(db, tenant):
    with psycopg.connect(db, autocommit=True) as conn:
        event_id = _insert_field(conn, tenant)
        conn.execute(
            "UPDATE raw.field_events SET ingested_at = now() - interval '30 minutes' WHERE id = %s",
            (event_id,),
        )
        repo = FieldEventRepository(conn)

        assert [e.id for e in repo.list_received(timedelta(minutes=15))] == [event_id]
        assert repo.list_received(timedelta(minutes=45)) == []


def test_list_received_does_not_write_the_raw(db, tenant):
    with psycopg.connect(db, autocommit=True) as conn:
        event_id = _insert_field(conn, tenant)
        conn.execute("UPDATE raw.field_events SET ingested_at = now() - interval '1 day'")
        before = conn.execute("SELECT * FROM raw.field_events").fetchall()

        FieldEventRepository(conn).list_received(AGE)

        assert conn.execute("SELECT * FROM raw.field_events").fetchall() == before
        assert before[0][0] == event_id
