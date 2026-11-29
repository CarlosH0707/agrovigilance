"""Anti-spam no banco (ADR-0028): decisão atômica, alerta com os motivos e fluxo do worker."""

from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from agrovigilance.application import check_spraying_alert
from agrovigilance.domain.alert_policy import should_alert
from agrovigilance.domain.spraying_profile import Bound, BoundKind, Severity
from agrovigilance.domain.spraying_window import Assessment, Level, Violation
from agrovigilance.infrastructure.database.core.alerts.repository import AlertRepository
from agrovigilance.infrastructure.database.core.fields.repository import FieldRepository
from agrovigilance.infrastructure.database.read.field_snapshot.repository import (
    FieldSnapshotRepository,
)

pytestmark = pytest.mark.integration

NOW = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
SCHEDULED = NOW + timedelta(hours=5)
WIND = Bound(BoundKind.MAX, 10, None, reason="deriva", source="Antuniassi")
TOO_WINDY = Violation(SCHEDULED, "wind_max_kmh", 14.2, WIND, Severity.BLOCKING)


@pytest.fixture
def conn(tenant, db):
    with psycopg.connect(db, autocommit=True) as conn:
        yield conn


def record(conn, tenant, assessment, now=NOW):
    return AlertRepository(conn).record_if(
        tenant, "f1", assessment, now, lambda last: should_alert(assessment, last, now)
    )


def alerts(conn):
    return conn.execute(
        "SELECT level, suggested_start, created_at FROM core.alerts ORDER BY created_at"
    ).fetchall()


def test_alert_is_saved_with_its_reasons_and_not_repeated(conn, tenant):
    postpone = Assessment(Level.POSTPONE, SCHEDULED, (TOO_WINDY,), SCHEDULED + timedelta(hours=3))

    assert record(conn, tenant, postpone)
    assert not record(conn, tenant, postpone, NOW + timedelta(minutes=10))

    assert alerts(conn) == [("postpone", SCHEDULED + timedelta(hours=3), NOW)]
    assert conn.execute(
        "SELECT condition, value, bound_kind, bound_ideal, bound_tolerable, severity, reason"
        " FROM core.alert_violations"
    ).fetchall() == [("wind_max_kmh", 14.2, "max", 10, None, "blocking", "deriva")]


def test_each_schedule_has_its_own_history(conn, tenant):
    assert record(conn, tenant, Assessment(Level.OK, SCHEDULED, ()))
    assert record(conn, tenant, Assessment(Level.OK, SCHEDULED + timedelta(hours=1), ()))
    assert len(alerts(conn)) == 2


def test_alert_without_all_its_reasons_is_not_saved(conn, tenant):
    # Mesma hora e condição duas vezes quebra a PK das violações: o alerta não pode ficar sozinho.
    broken = Assessment(Level.NO_WINDOW, SCHEDULED, (TOO_WINDY, TOO_WINDY))
    with pytest.raises(psycopg.errors.UniqueViolation):
        record(conn, tenant, broken)
    assert alerts(conn) == []


def test_postpone_needs_a_suggestion(conn, tenant):
    with pytest.raises(psycopg.errors.CheckViolation):
        record(conn, tenant, Assessment(Level.POSTPONE, SCHEDULED, (TOO_WINDY,)))


def add_schedule_and_forecast(conn, tenant, temperature):
    for hour in range(48):
        raw_id = conn.execute(
            "INSERT INTO raw.open_meteo_events (idempotency_key, tenant_id, field_id,"
            " occurred_at, payload) VALUES (gen_random_uuid()::text, %s, 'f1', now(), '{}')"
            " RETURNING id",
            (tenant,),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO core.weather_forecasts (raw_event_id, tenant_id, field_id, target_hour,"
            " fetched_at, temperature_c, relative_humidity_pct, precipitation_probability_pct,"
            " wind_speed_kmh) VALUES (%s, %s, 'f1', %s, %s, %s, 70, 0, 8)",
            (raw_id, tenant, NOW + timedelta(hours=hour), NOW, temperature),
        )
    raw_id = conn.execute(
        "INSERT INTO raw.field_events (idempotency_key, tenant_id, field_id, occurred_at, payload)"
        " VALUES (gen_random_uuid()::text, %s, 'f1', now(), '{}') RETURNING id",
        (tenant,),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO core.field_operations (raw_event_id, tenant_id, field_id, type, occurred_at,"
        " scheduled_for, equipment) VALUES (%s, %s, 'f1', 'pulverizacao_agendada', now(), %s,"
        " 'trator')",
        (raw_id, tenant, SCHEDULED),
    )
    FieldSnapshotRepository(conn).refresh(tenant, "f1")


def check(conn, tenant):
    return check_spraying_alert.check(
        tenant,
        "f1",
        snapshots=FieldSnapshotRepository(conn),
        fields=FieldRepository(conn),
        alerts=AlertRepository(conn),
        now=lambda: NOW,
    )


def test_worker_flow_reads_snapshot_and_producer_tolerance(conn, tenant):
    # 33 °C passa do ideal (30); o produtor tolera até 35, então é atenção, não adiar.
    conn.execute(
        "INSERT INTO core.producer_crops (producer_id, crop, temperature_tolerable_max_c)"
        " VALUES (%s, 'cafe', 35)",
        (tenant,),
    )
    add_schedule_and_forecast(conn, tenant, temperature=33)

    assert check(conn, tenant).level is Level.ATTENTION
    assert check(conn, tenant) is None  # reentrega: nada novo
    assert [level for level, *_ in alerts(conn)] == ["attention"]
