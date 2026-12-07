"""CHECK do status do raw (V0012, CA3): só os valores de RawStatus entram nas duas tabelas."""

import psycopg
import pytest
from psycopg import errors

from agrovigilance.domain.raw_event import RawStatus
from scripts.migrate import migrate
from tests.integration.migrations_helper import migrate_up_to

pytestmark = pytest.mark.integration

TABLES = ["raw.field_events", "raw.open_meteo_events"]
V0012 = "V0012__check_raw_status.sql"


def _insert(conn, table, key, status=None):
    column, value = ("", "") if status is None else (", status", ", %(status)s")
    conn.execute(
        f"INSERT INTO {table} (idempotency_key, tenant_id, field_id, occurred_at, payload{column})"
        f" VALUES (%(key)s, 't1', 'f1', now(), '{{}}'{value})",
        {"key": key, "status": status},
    )


@pytest.mark.parametrize("table", TABLES)
def test_ca3_update_to_a_status_outside_the_list_is_refused(db, table):
    migrate(db)
    with psycopg.connect(db, autocommit=True) as conn:
        _insert(conn, table, "k1")

        with pytest.raises(errors.CheckViolation):
            conn.execute(f"UPDATE {table} SET status = 'procesed'")
        assert conn.execute(f"SELECT status FROM {table}").fetchall() == [("received",)]


@pytest.mark.parametrize("table", TABLES)
def test_ca3_insert_with_a_status_outside_the_list_is_refused(db, table):
    migrate(db)
    with psycopg.connect(db, autocommit=True) as conn, pytest.raises(errors.CheckViolation):
        _insert(conn, table, "k1", "done")


@pytest.mark.parametrize("table", TABLES)
def test_ca3_every_raw_status_is_accepted(db, table):
    migrate(db)
    with psycopg.connect(db, autocommit=True) as conn:
        for status in RawStatus:
            _insert(conn, table, f"k-{status.value}", status.value)
            conn.execute(
                f"UPDATE {table} SET status = %s WHERE idempotency_key = %s",
                (status.value, f"k-{status.value}"),
            )
        got = conn.execute(f"SELECT status FROM {table}").fetchall()
    assert sorted(s for (s,) in got) == sorted(s.value for s in RawStatus)


def test_ca3_v0012_applies_over_a_database_with_rows_in_every_status(db, tmp_path):
    assert V0012 not in migrate_up_to(db, 11, tmp_path)  # banco no estado anterior
    with psycopg.connect(db, autocommit=True) as conn:
        for table in TABLES:
            for status in RawStatus:
                _insert(conn, table, f"k-{status.value}", status.value)

    assert migrate(db)[0] == V0012

    with psycopg.connect(db, autocommit=True) as conn:
        for table in TABLES:
            rows = conn.execute(f"SELECT status FROM {table}").fetchall()
            assert sorted(s for (s,) in rows) == sorted(s.value for s in RawStatus)
