"""Contrato política de alerta ↔ repositório: o anti-spam decide com o que o banco devolve (ADR-0028)."""

import threading
import time
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from agrovigilance.domain.alert_policy import should_alert
from agrovigilance.domain.spraying_window import Assessment, Level
from agrovigilance.infrastructure.database.core.alerts.repository import AlertRepository

pytestmark = pytest.mark.integration

T0 = datetime.now(UTC).replace(second=0, microsecond=0)
SCHEDULED = T0 + timedelta(hours=5)
TIMEOUT = 10.0


def record(conn, tenant, assessment, now, decide=None):
    return AlertRepository(conn).record_if(
        tenant,
        "f1",
        assessment,
        now,
        decide or (lambda last: should_alert(assessment, last, now)),
    )


def test_antispam_compares_with_the_latest_alert(db, tenant):
    """ADR-0028: OK, ATTENTION, e ATTENTION de novo: o último é ATTENTION, então não repete."""
    ok = Assessment(Level.OK, SCHEDULED, ())
    attention = Assessment(Level.ATTENTION, SCHEDULED, ())
    with psycopg.connect(db, autocommit=True) as conn:
        assert record(conn, tenant, ok, T0)
        assert record(conn, tenant, attention, T0 + timedelta(minutes=10))

        assert not record(conn, tenant, attention, T0 + timedelta(minutes=20))

        assert conn.execute("SELECT count(*) FROM core.alerts").fetchone()[0] == 2


def _wait_until(condition, what):
    deadline = time.monotonic() + TIMEOUT
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError(f"timeout esperando {what}")
        time.sleep(0.02)  # só o intervalo entre consultas ao estado do Postgres


def test_two_workers_record_one_alert(db, tenant):
    """ADR-0028: B só decide depois que A solta o lock do talhão; um alerta só."""
    ok = Assessment(Level.OK, SCHEDULED, ())
    inside_decide, release = threading.Event(), threading.Event()
    results = {}

    def decide_a(last):
        inside_decide.set()
        assert release.wait(TIMEOUT), "A nunca foi liberado"
        return should_alert(ok, last, T0)

    def worker(name, decide):
        with psycopg.connect(db, autocommit=True) as conn:
            results[name] = record(conn, tenant, ok, T0, decide)

    with psycopg.connect(db, autocommit=True) as watcher:
        a = threading.Thread(target=worker, args=("a", decide_a))
        b = threading.Thread(target=worker, args=("b", None))
        try:
            a.start()
            assert inside_decide.wait(TIMEOUT), "A não chegou ao decide"
            b.start()
            _wait_until(
                lambda: (
                    not b.is_alive()  # sem o lock, B termina e o assert final acusa
                    or (
                        watcher.execute(
                            "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
                            " AND database = (SELECT oid FROM pg_database"
                            " WHERE datname = current_database())"
                        ).fetchone()[0]
                        == 1
                    )
                ),
                "B esperando o lock",
            )
        finally:
            release.set()
            a.join(TIMEOUT)
            if b.ident is not None:
                b.join(TIMEOUT)
        assert not a.is_alive()
        assert not b.is_alive()
        count = watcher.execute("SELECT count(*) FROM core.alerts").fetchone()[0]

    assert results == {"a": True, "b": False}
    assert count == 1
