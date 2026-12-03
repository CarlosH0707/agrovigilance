"""Contrato snapshot → alerta: o caso de uso lê `read.field_snapshot` e a tolerância do produtor (ADR-0022, ADR-0024, ADR-0028)."""

from datetime import timedelta

import pytest

from agrovigilance.application import check_spraying_alert
from agrovigilance.domain.spraying_window import Level
from agrovigilance.infrastructure.database.core.alerts.repository import AlertRepository
from agrovigilance.infrastructure.database.core.fields.repository import FieldRepository
from agrovigilance.infrastructure.database.read.field_snapshot.repository import (
    FieldSnapshotRepository,
)
from tests.fixtures.alerts import NOW, SCHEDULED, alerts

pytestmark = pytest.mark.integration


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
