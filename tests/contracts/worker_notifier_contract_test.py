"""Acordo worker <-> notifier (ADR-0030, ADR-0037): o `pg_notify` do `record_if` acorda o `serve`
do notifier; sem aviso, a varredura periódica ainda dispara. Código real dos dois lados."""

import threading
import time
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

from agrovigilance.domain.spraying_window import Assessment, Level
from agrovigilance.entrypoints.notifier import serve
from agrovigilance.infrastructure.database.core.alerts.repository import AlertRepository

pytestmark = pytest.mark.integration

NOW = datetime.now(UTC)
SCHEDULED = NOW + timedelta(days=2)


class Running:
    """`serve` numa thread, com `connect` e `sweep` reais/contados."""

    def __init__(self, db, sweep_seconds):
        self.passes, self.stop = [], threading.Event()
        self.thread = threading.Thread(
            target=serve,
            args=(
                lambda: psycopg.connect(db, autocommit=True),
                lambda: self.passes.append(time.monotonic()),
                self.stop,
            ),
            kwargs={"sweep_seconds": sweep_seconds, "retry_seconds": 0.1},
            daemon=True,
        )

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join(5)
        assert not self.thread.is_alive(), "o stop não encerrou o serve em 5 s"

    def wait_passes(self, n, timeout):
        deadline = time.monotonic() + timeout
        while len(self.passes) < n and time.monotonic() < deadline:
            time.sleep(0.02)
        return len(self.passes) >= n


def test_ca1_alert_recorded_by_the_worker_wakes_the_notifier_well_before_the_sweep(
    db, conn, tenant
):
    with Running(db, sweep_seconds=60) as notifier:
        assert notifier.wait_passes(1, 10)  # passada da subida
        time.sleep(0.3)  # deixa o notifier chegar na espera
        before = len(notifier.passes)

        AlertRepository(conn).record_if(
            tenant, "f1", Assessment(Level.OK, SCHEDULED, ()), NOW, lambda last: True
        )

        assert notifier.wait_passes(before + 1, 2)


def test_ca2_anti_spam_refusal_does_not_wake_the_notifier(db, conn, tenant):
    with Running(db, sweep_seconds=60) as notifier:
        assert notifier.wait_passes(1, 10)
        time.sleep(0.3)
        before = len(notifier.passes)

        AlertRepository(conn).record_if(
            tenant, "f1", Assessment(Level.OK, SCHEDULED, ()), NOW, lambda last: False
        )

        assert not notifier.wait_passes(before + 1, 1)


def test_ca3_without_any_notice_the_sweep_runs_every_sweep_seconds(db):
    with Running(db, sweep_seconds=0.3) as notifier:
        assert notifier.wait_passes(4, 6)  # a subida + varreduras periódicas, sem nenhum NOTIFY
        gaps = [b - a for a, b in zip(notifier.passes, notifier.passes[1:], strict=False)]
        assert min(gaps) >= 0.2  # periódica, não em laço apertado
