"""O notifier como processo (CA1, CA3, CA14) e o `agv alerts send` (CA13), contra Postgres real.

Usam o relógio de verdade; por isso a fazenda ganha um fuso em que agora é meio-dia (fora do silêncio).
"""

import os
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from psycopg.conninfo import conninfo_to_dict

from agrovigilance.domain.spraying_window import Assessment, Level
from agrovigilance.infrastructure.database.core.alerts.repository import AlertRepository
from scripts import agv

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
PHONE = "+5527999990000"
NOW = datetime.now(UTC)
SCHEDULED = NOW + timedelta(days=2)


def noon_zone():
    """Fuso IANA fixo (Etc/GMT±N) em que agora são ~12h, longe das bordas do silêncio."""
    offset = (12 - datetime.now(UTC).hour) % 24
    if offset > 12:
        offset -= 24
    return f"Etc/GMT{-offset:+d}" if offset else "UTC"


@pytest.fixture
def farm_at_noon(conn, tenant):
    conn.execute("UPDATE core.farms SET timezone = %s", (noon_zone(),))
    conn.execute(
        "INSERT INTO core.producer_contacts (producer_id, name, phone) VALUES (%s, 'Pai', %s)",
        (tenant, PHONE),
    )
    return tenant


def record(conn, tenant, level, offset_minutes=0, scheduled=SCHEDULED):
    conn.execute(  # o agendamento fica aberto no snapshot (CA16)
        "INSERT INTO read.field_snapshot (tenant_id, field_id, scheduled_spraying_for)"
        " VALUES (%s, 'f1', %s)"
        " ON CONFLICT (tenant_id, field_id) DO UPDATE SET scheduled_spraying_for = EXCLUDED.scheduled_spraying_for",
        (tenant, scheduled),
    )
    return AlertRepository(conn).record_if(
        tenant,
        "f1",
        Assessment(level, scheduled, ()),
        NOW + timedelta(minutes=offset_minutes),
        lambda last: True,
    )


def sent_count(conn):
    return conn.execute("SELECT count(*) FROM core.alerts WHERE sent_at IS NOT NULL").fetchone()[0]


def wait_for(predicate, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def env_for(db):
    env = {k: v for k, v in os.environ.items() if not k.startswith("POSTGRES_")}
    for key, value in conninfo_to_dict(db).items():
        env[f"POSTGRES_{'DB' if key == 'dbname' else key.upper()}"] = str(value)
    return {**env, "PYTHONUNBUFFERED": "1"}


def test_ca1_ca3_ca14_notifier_process_sweeps_on_start_wakes_on_notify_and_stops_on_sigterm(
    db, conn, farm_at_noon
):
    record(conn, farm_at_noon, Level.OK)  # gravado com o notifier fora: aviso perdido

    proc = subprocess.Popen(  # comando fixo do próprio teste
        [sys.executable, "-m", "agrovigilance.entrypoints.notifier"],
        cwd=ROOT,
        env=env_for(db),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert wait_for(lambda: sent_count(conn) == 1, 20), "a passada da subida não enviou"  # CA3

        start = time.monotonic()
        record(conn, farm_at_noon, Level.ATTENTION, 1, SCHEDULED + timedelta(hours=1))
        assert wait_for(lambda: sent_count(conn) == 2, 2), "o aviso não acordou o notifier"  # CA1
        assert time.monotonic() - start < 2.5
    finally:
        proc.send_signal(signal.SIGTERM)
        try:
            out, err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            pytest.fail("SIGTERM não encerrou o notifier em 10 s")

    assert proc.returncode == 0, err  # CA14: encerra limpo
    assert out.count(PHONE) == 2  # o console imprimiu os dois alertas


def test_ca13_cli_alerts_send_one_pass_and_prints_sent_held_and_skipped(
    db, conn, farm_at_noon, monkeypatch, capsys
):
    for key, value in env_for(db).items():
        if key.startswith("POSTGRES_"):
            monkeypatch.setenv(key, value)
    record(conn, farm_at_noon, Level.OK, 0)  # superado pelo seguinte
    record(conn, farm_at_noon, Level.NO_WINDOW, 1)

    code = agv.main(["alerts", "send"])

    out = capsys.readouterr().out
    assert code == 0
    assert "enviados: 1" in out
    assert "superseded=1" in out and "unchanged=0" in out and "expired=0" in out
    assert "silencio=0" in out and "sem_contato=0" in out and "falha=0" in out
    assert PHONE in out  # o ConsoleChannel imprimiu o alerta
    assert conn.execute(
        "SELECT level, sent_at IS NOT NULL, skip_reason FROM core.alerts ORDER BY created_at"
    ).fetchall() == [("ok", False, "superseded"), ("no_window", True, None)]


def test_ca13_cli_counts_what_it_held_without_contact(db, conn, tenant, monkeypatch, capsys):
    for key, value in env_for(db).items():
        if key.startswith("POSTGRES_"):
            monkeypatch.setenv(key, value)
    conn.execute("UPDATE core.farms SET timezone = %s", (noon_zone(),))
    record(conn, tenant, Level.OK)

    assert agv.main(["alerts", "send"]) == 0

    out = capsys.readouterr().out
    assert "enviados: 0" in out and "sem_contato=1" in out
    assert conn.execute("SELECT sent_at FROM core.alerts").fetchone() == (None,)
