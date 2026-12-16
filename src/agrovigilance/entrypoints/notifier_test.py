"""Notifier (CA3, CA9, CA14): LISTEN + passada + espera; reconecta se o banco cair."""

import logging
import threading
from types import SimpleNamespace

import psycopg
import pytest

from agrovigilance.entrypoints.notifier import SWEEP_SECONDS, serve


def test_ca3_sweep_period_is_300_seconds():
    assert SWEEP_SECONDS == 300


class FakeListenConn:
    """Conexão de LISTEN falsa: `script` é o que cada espera devolve; sem script, pede para parar."""

    def __init__(self, events, stop, script=(), notifies_error=None):
        self.events, self.stop = events, stop
        self.script, self.notifies_error = list(script), notifies_error
        self.executed = []

    def execute(self, sql, *args):
        self.executed.append(str(sql))
        self.events.append("listen" if "listen" in str(sql).lower() else "sql")

    def notifies(self, timeout=None, **kwargs):
        self.events.append("wait")
        if self.notifies_error:
            raise self.notifies_error
        if not self.script:
            self.stop.set()
            return
        yield from self.script.pop(0)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def close(self):
        pass


NOTIFY = SimpleNamespace(channel="core_alerts", payload="019ab000-0000-7000-8000-000000000001")


def test_ca3_listens_before_the_first_pass_and_sweeps_on_start():
    events, stop = [], threading.Event()
    conn = FakeListenConn(events, stop)

    serve(
        lambda: conn,
        lambda: events.append("sweep"),
        stop,
        retry_seconds=0,
    )

    assert any("listen core_alerts" in s.lower() for s in conn.executed)
    assert events.index("listen") < events.index("sweep") < events.index("wait")


def test_ca1_a_notification_wakes_a_pass():
    events, stop, sweeps = [], threading.Event(), []

    def sweep():
        sweeps.append(1)
        if len(sweeps) == 2:  # 1ª: ao subir; 2ª: provocada pelo aviso
            stop.set()

    serve(lambda: FakeListenConn(events, stop, [[NOTIFY]]), sweep, stop, retry_seconds=0)

    assert len(sweeps) == 2


def test_ca1_the_payload_is_ignored_whatever_it_is():
    for payload in ("", "lixo", "não é uuid"):
        stop, sweeps = threading.Event(), []
        note = SimpleNamespace(channel="core_alerts", payload=payload)

        def sweep(stop=stop, sweeps=sweeps):
            sweeps.append(1)
            if len(sweeps) == 2:
                stop.set()

        serve(lambda s=stop, n=note: FakeListenConn([], s, [[n]]), sweep, stop, retry_seconds=0)

        assert len(sweeps) == 2


def test_ca14_stop_set_before_start_returns_without_hanging():
    stop = threading.Event()
    stop.set()
    serve(lambda: FakeListenConn([], stop), lambda: None, stop, retry_seconds=0)


def test_ca14_db_down_logs_waits_reconnects_sweeps_and_listens_again(caplog):
    stop, events, sweeps = threading.Event(), [], []
    conns = []

    def connect():
        n = len(conns)
        if n == 0:
            conns.append(None)
            raise psycopg.OperationalError("banco fora")
        conn = FakeListenConn(
            events,
            stop,
            notifies_error=psycopg.OperationalError("caiu") if n == 1 else None,
        )
        conns.append(conn)
        return conn

    with caplog.at_level(logging.ERROR):
        serve(connect, lambda: sweeps.append(1), stop, retry_seconds=0)

    assert len(conns) == 3  # falhou, caiu no meio, voltou
    assert conns[2] is not None and any("listen" in s.lower() for s in conns[2].executed)
    assert len(sweeps) >= 2  # uma passada em cada conexão que subiu
    assert sum(r.levelno >= logging.ERROR for r in caplog.records) >= 2


def test_ca9_a_failing_pass_is_logged_and_the_notifier_stays_alive(caplog):
    stop, calls = threading.Event(), []

    def sweep():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("bug na passada")
        stop.set()

    with caplog.at_level(logging.ERROR):
        serve(lambda: FakeListenConn([], stop, [[NOTIFY]]), sweep, stop, retry_seconds=0)

    assert len(calls) >= 2
    assert any(r.levelno >= logging.ERROR for r in caplog.records)


@pytest.mark.parametrize("error", [KeyboardInterrupt, SystemExit])
def test_ca14_process_exit_signals_are_not_swallowed(error):
    stop = threading.Event()

    def sweep():
        raise error

    with pytest.raises(error):
        serve(lambda: FakeListenConn([], stop), sweep, stop, retry_seconds=0)


# --- whatsapp-channel CA3: configuração inválida não sobe (e nenhuma passada acontece) ---

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
UNREACHABLE_DB = {  # se o processo chegasse a conectar, ficaria em loop de retry: o teste pega pelo timeout
    "POSTGRES_HOST": "127.0.0.1",
    "POSTGRES_PORT": "1",
    "POSTGRES_USER": "u",
    "POSTGRES_PASSWORD": "p",
    "POSTGRES_DB": "d",
}


def boot(module_args, **env):
    clean = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("WHATSAPP_", "ALERT_CHANNEL", "POSTGRES_"))
    }
    return subprocess.run(  # noqa: S603 - comando fixo do próprio teste
        [sys.executable, *module_args],
        cwd=ROOT,
        env={**clean, **UNREACHABLE_DB, **env},
        capture_output=True,
        text=True,
        timeout=8,
        check=False,
    )


@pytest.mark.parametrize(
    ("env", "missing"),
    [
        ({"ALERT_CHANNEL": "whatsapp"}, "WHATSAPP_TOKEN"),
        ({"ALERT_CHANNEL": "whatsapp", "WHATSAPP_PHONE_NUMBER_ID": "1"}, "WHATSAPP_TOKEN"),
        ({"ALERT_CHANNEL": "whatsapp", "WHATSAPP_TOKEN": "t"}, "WHATSAPP_PHONE_NUMBER_ID"),
        (
            {"ALERT_CHANNEL": "whatsapp", "WHATSAPP_TOKEN": "", "WHATSAPP_PHONE_NUMBER_ID": "1"},
            "WHATSAPP_TOKEN",
        ),
        ({"ALERT_CHANNEL": "sms"}, "ALERT_CHANNEL"),
    ],
)
@pytest.mark.parametrize(
    "command",
    [["-m", "agrovigilance.entrypoints.notifier"], ["-m", "scripts.agv", "alerts", "send"]],
)
def test_ca3_invalid_channel_config_exits_with_a_clear_message(command, env, missing):
    done = boot(command, **env)

    assert done.returncode != 0
    assert missing in done.stderr + done.stdout  # diz o que falta
    assert "Traceback" not in done.stderr  # MUT-2: mensagem clara, não stack trace


def test_ca3_error_message_never_prints_the_token():
    done = boot(
        ["-m", "agrovigilance.entrypoints.notifier"],
        ALERT_CHANNEL="whatsapp",
        WHATSAPP_TOKEN="EAAG-secret-value",  # noqa: S106  # sem PHONE_NUMBER_ID: falha, sem vazar
    )
    assert done.returncode != 0
    assert "EAAG-secret-value" not in done.stdout + done.stderr


def test_mut1_unknown_channel_fails_even_with_whatsapp_fully_configured():
    done = boot(
        ["-m", "agrovigilance.entrypoints.notifier"],
        ALERT_CHANNEL="sms",
        WHATSAPP_TOKEN="t",  # noqa: S106
        WHATSAPP_PHONE_NUMBER_ID="1",
    )
    assert done.returncode != 0
    assert "'sms'" in done.stderr + done.stdout or "desconhecido" in done.stderr + done.stdout
    assert "Traceback" not in done.stderr


@pytest.mark.parametrize(
    "url",
    [
        "http://graph.facebook.com/v23.0",
        "ftp://127.0.0.1/v23.0",
        "file:///etc/passwd",
        "graph.facebook.com/v23.0",
    ],
)
@pytest.mark.parametrize(
    "command",
    [["-m", "agrovigilance.entrypoints.notifier"], ["-m", "scripts.agv", "alerts", "send"]],
)
def test_ca2_bad_api_url_scheme_exits_with_a_clear_message_without_the_token(command, url):
    done = boot(
        command,
        ALERT_CHANNEL="whatsapp",
        WHATSAPP_TOKEN="EAAG-secret-value",  # noqa: S106
        WHATSAPP_PHONE_NUMBER_ID="1",
        WHATSAPP_API_URL=url,
    )
    out = done.stdout + done.stderr
    assert done.returncode != 0
    assert "WHATSAPP_API_URL" in out
    assert "Traceback" not in done.stderr
    assert "EAAG-secret-value" not in out
