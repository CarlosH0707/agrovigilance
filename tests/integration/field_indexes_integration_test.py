"""Índices por talhão no core e limpeza do raw (V0010): o refresh do snapshot não varre tabela inteira."""

import re
import shutil
from importlib.resources import files

import psycopg
import pytest

from scripts.migrate import MIGRATIONS_DIR, migrate

pytestmark = pytest.mark.integration

REFRESH_SQL = (
    files("agrovigilance.infrastructure.database.read.field_snapshot") / "queries" / "refresh.sql"
).read_text()

FORECAST_IDX = "weather_forecasts_field_hour_idx"
OPERATION_IDX = "field_operations_field_occurred_idx"
DROPPED = [
    ("raw", "open_meteo_events_field_occurred_idx"),
    ("raw", "open_meteo_events_payload_idx"),
    ("raw", "field_events_field_occurred_idx"),
    ("raw", "field_events_payload_idx"),
]


def index_defs(conn, schema):
    return dict(
        conn.execute(
            "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = %s", (schema,)
        ).fetchall()
    )


@pytest.fixture
def conn(db):
    migrate(db)
    with psycopg.connect(db, autocommit=True) as conn:
        yield conn


def test_ca1_core_indexes_exist_with_expected_columns(conn):
    core = index_defs(conn, "core")
    assert FORECAST_IDX in core
    assert OPERATION_IDX in core
    forecast = re.sub(r"\s+", " ", core[FORECAST_IDX])
    operation = re.sub(r"\s+", " ", core[OPERATION_IDX])
    assert "(tenant_id, field_id, target_hour, fetched_at DESC)" in forecast
    assert "(tenant_id, field_id, occurred_at DESC)" in operation


@pytest.mark.parametrize(("schema", "name"), DROPPED)
def test_ca2_unused_raw_index_is_gone(conn, schema, name):
    assert name not in index_defs(conn, schema)


@pytest.mark.parametrize("table", ["open_meteo_events", "field_events"])
def test_ca2_raw_keeps_only_pk_and_unique_indexes(conn, table):
    kept = [d for n, d in index_defs(conn, "raw").items() if f"ON raw.{table} " in d]
    assert kept, "raw deve manter PK e UNIQUEs"
    assert all("UNIQUE" in d for d in kept), kept
    assert any("idempotency_key" in d for d in kept)


def test_ca2_core_keeps_unique_raw_event_id(conn):
    unique_cols = " ".join(d for d in index_defs(conn, "core").values() if "UNIQUE" in d)
    assert "raw_event_id" in unique_cols


def test_ca3_refresh_plan_has_no_seq_scan_on_core_tables(conn):
    conn.execute("SET enable_seqscan = off")
    rows = conn.execute("EXPLAIN " + REFRESH_SQL, {"tenant_id": "t1", "field_id": "f1"}).fetchall()
    plan = "\n".join(r[0] for r in rows)
    assert not re.search(r"Seq Scan on (weather_forecasts|field_operations)\b", plan), plan
    assert FORECAST_IDX in plan, plan
    assert OPERATION_IDX in plan, plan


def test_ca4_migrate_applies_v0010_on_db_already_at_v0009(db, tmp_path):
    shutil.copytree(MIGRATIONS_DIR, tmp_path, dirs_exist_ok=True)
    for f in tmp_path.glob("V00[1-9][0-9]__*.sql"):
        if f.name >= "V0010":
            f.unlink()
    migrate(db, tmp_path)

    applied = migrate(db)

    assert applied[0] == "V0010__index_core_by_field_drop_unused_raw.sql"
    with psycopg.connect(db) as c:
        assert FORECAST_IDX in index_defs(c, "core")
