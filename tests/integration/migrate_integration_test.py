import shutil

import psycopg
import pytest

from scripts.migrate import MIGRATIONS_DIR, MigrationError, migrate
from tests.integration.migrations_helper import migrate_up_to

pytestmark = pytest.mark.integration

V0013 = "V0013__drop_last_operation_from_field_snapshot.sql"
ALL = [
    "V0001__create_schemas.sql",
    "V0002__create_raw_open_meteo_events.sql",
    "V0003__create_raw_field_events.sql",
    "V0004__create_core_weather_forecasts.sql",
    "V0005__create_core_field_operations.sql",
    "V0006__create_read_field_snapshot.sql",
    "V0007__create_core_cadastro.sql",
    "V0008__add_product_and_equipment_to_operations.sql",
    "V0009__create_core_alerts.sql",
    "V0010__index_core_by_field_drop_unused_raw.sql",
    "V0011__unique_field_events_key_per_tenant.sql",
    "V0012__check_raw_status.sql",
    V0013,
    "V0014__check_farm_timezone_is_iana.sql",
    "V0015__alert_delivery.sql",
    "V0016__alert_deliveries.sql",
]


def test_applies_everything_once(db):
    assert migrate(db) == ALL
    assert migrate(db) == []

    with psycopg.connect(db) as conn:
        schemas = {r[0] for r in conn.execute("SELECT nspname FROM pg_namespace")}
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT table_schema || '.' || table_name FROM information_schema.tables"
            )
        }
    assert {"raw", "core", "read"} <= schemas
    assert {
        "raw.open_meteo_events",
        "raw.field_events",
        "core.weather_forecasts",
        "core.field_operations",
        "read.field_snapshot",
        "core.producers",
        "core.producer_contacts",
        "core.producer_crops",
        "core.farms",
        "core.fields",
    } <= tables


@pytest.mark.parametrize("table", ["raw.open_meteo_events", "raw.field_events"])
def test_duplicate_idempotency_key_inserts_once(db, table):
    migrate(db)
    insert = f"""
        INSERT INTO {table} (idempotency_key, tenant_id, field_id, occurred_at, payload)
        VALUES ('k1', 't1', 'f1', now(), '{{}}')
        ON CONFLICT DO NOTHING
        RETURNING id
    """
    with psycopg.connect(db) as conn:
        assert conn.execute(insert).fetchone() is not None
        assert conn.execute(insert).fetchone() is None
        assert conn.execute(f"SELECT count(*) FROM {table}").fetchone() == (1,)


def test_refuses_edited_migration(db, tmp_path):
    shutil.copytree(MIGRATIONS_DIR, tmp_path, dirs_exist_ok=True)
    migrate(db, tmp_path)
    first = tmp_path / ALL[0]
    first.write_text(first.read_text() + "\nCREATE SCHEMA extra;\n")

    with pytest.raises(MigrationError, match="mudou depois de aplicada"):
        migrate(db, tmp_path)

    with psycopg.connect(db) as conn:
        assert conn.execute("SELECT 1 FROM pg_namespace WHERE nspname = 'extra'").fetchone() is None


def snapshot_columns(conn):
    return {
        r[0]
        for r in conn.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_schema = 'read' AND table_name = 'field_snapshot'"
        )
    }


def test_ca1_snapshot_has_no_last_operation_columns_after_migrate(db):
    migrate(db)
    with psycopg.connect(db) as conn:
        columns = snapshot_columns(conn)
    assert not {"last_operation_type", "last_operation_at"} & columns
    assert {"tenant_id", "field_id", "forecast", "scheduled_spraying_for", "updated_at"} <= columns


def test_ca1_database_already_at_v0012_keeps_the_other_columns_of_its_rows(db, tmp_path):
    assert migrate_up_to(db, 12, tmp_path) == ALL[: ALL.index(V0013)]
    with psycopg.connect(db, autocommit=True) as conn:
        assert "last_operation_type" in snapshot_columns(conn)
        conn.execute(
            "INSERT INTO read.field_snapshot (tenant_id, field_id, forecast,"
            " scheduled_spraying_for, scheduled_product, scheduled_product_class,"
            " scheduled_equipment, last_operation_type, last_operation_at)"
            " VALUES ('t1', 'f1', '[{\"wind_speed_kmh\": 5}]', '2026-12-01T10:00:00Z',"
            " 'opera', 'fungicida', 'trator', 'pulverizacao_concluida', now())"
        )
        before = conn.execute(
            "SELECT tenant_id, field_id, forecast, scheduled_spraying_for, scheduled_product,"
            " scheduled_product_class, scheduled_equipment, updated_at FROM read.field_snapshot"
        ).fetchall()

        assert migrate(db)[0] == V0013  # a V0013 sobre um banco que já tinha linhas

        assert not {"last_operation_type", "last_operation_at"} & snapshot_columns(conn)
        after = conn.execute(
            "SELECT tenant_id, field_id, forecast, scheduled_spraying_for, scheduled_product,"
            " scheduled_product_class, scheduled_equipment, updated_at FROM read.field_snapshot"
        ).fetchall()
    assert len(before) == 1
    assert after == before
