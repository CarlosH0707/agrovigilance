# ruff: noqa: F811, S105
"""core.alert_deliveries (V0016, CA5 a CA8) e o canal WhatsApp de ponta a ponta contra Postgres real
e um servidor HTTP falso da Meta. Nada chama a Meta."""

import re
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from psycopg import errors

from agrovigilance.domain.spraying_window import Level
from scripts import agv
from tests.fixtures.meta_server import fake_meta
from tests.integration.notifier_process_integration_test import (
    PHONE,
    env_for,
    farm_at_noon,  # noqa: F401 - fixture
    record,
)

pytestmark = pytest.mark.integration

TOKEN = "EAAG-integration-secret"
PNID = "7770001"
OTHER = "+5527999990009"


@pytest.fixture
def cli_env(db, monkeypatch):
    for key, value in env_for(db).items():
        if key.startswith("POSTGRES_"):
            monkeypatch.setenv(key, value)
    for key in (
        "ALERT_CHANNEL",
        "WHATSAPP_TOKEN",
        "WHATSAPP_PHONE_NUMBER_ID",
        "WHATSAPP_PRICE_BRL",
    ):
        monkeypatch.delenv(key, raising=False)
    return monkeypatch


def use_whatsapp(monkeypatch, meta):
    monkeypatch.setenv("ALERT_CHANNEL", "whatsapp")
    monkeypatch.setenv("WHATSAPP_TOKEN", TOKEN)
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", PNID)
    monkeypatch.setenv("WHATSAPP_API_URL", meta.url)
    monkeypatch.setenv("WHATSAPP_TEMPLATE", "alerta_pulverizacao")
    monkeypatch.setenv("WHATSAPP_TEMPLATE_LANG", "pt_BR")


def add_contact(conn, tenant, phone):
    conn.execute(
        "INSERT INTO core.producer_contacts (producer_id, name, phone) VALUES (%s, 'Mãe', %s)",
        (tenant, phone),
    )


def deliveries(conn):
    return conn.execute(
        "SELECT phone, channel, provider_message_id FROM core.alert_deliveries ORDER BY phone"
    ).fetchall()


def sent_at_set(conn):
    return conn.execute("SELECT sent_at IS NOT NULL FROM core.alerts").fetchone()[0]


# --- V0016: o que só o banco garante (CA7) ---


def test_ca7_unique_per_alert_and_phone(conn, tenant):
    record(conn, tenant, Level.OK)
    [(alert_id,)] = conn.execute("SELECT id FROM core.alerts").fetchall()
    insert = (
        "INSERT INTO core.alert_deliveries (alert_id, phone, channel, provider_message_id, sent_at)"
        " VALUES (%s, %s, 'whatsapp', 'w1', now())"
    )
    conn.execute(insert, (alert_id, PHONE))
    with pytest.raises(errors.UniqueViolation):
        conn.execute(insert, (alert_id, PHONE))
    conn.execute(insert, (alert_id, OTHER))  # outro telefone, mesmo alerta: ok


def test_ca7_channel_check_and_console_without_provider_id(conn, tenant):
    record(conn, tenant, Level.OK)
    [(alert_id,)] = conn.execute("SELECT id FROM core.alerts").fetchall()
    conn.execute(
        "INSERT INTO core.alert_deliveries (alert_id, phone, channel, sent_at)"
        " VALUES (%s, %s, 'console', now())",
        (alert_id, PHONE),
    )
    with pytest.raises(errors.CheckViolation):
        conn.execute(
            "INSERT INTO core.alert_deliveries (alert_id, phone, channel, sent_at)"
            " VALUES (%s, %s, 'sms', now())",
            (alert_id, OTHER),
        )


def test_ca7_alert_foreign_key(conn, tenant):
    with pytest.raises(errors.ForeignKeyViolation):
        conn.execute(
            "INSERT INTO core.alert_deliveries (alert_id, phone, channel, sent_at)"
            " VALUES (gen_random_uuid(), %s, 'console', now())",
            (PHONE,),
        )


# --- CA2/CA7: console (padrão) também grava entrega ---


@pytest.mark.parametrize("value", [None, "console"])
def test_ca2_ca7_console_is_the_default_and_records_a_delivery(
    conn,
    farm_at_noon,
    cli_env,
    capsys,
    value,
):
    if value:
        cli_env.setenv("ALERT_CHANNEL", value)
    record(conn, farm_at_noon, Level.OK)

    assert agv.main(["alerts", "send"]) == 0

    assert PHONE in capsys.readouterr().out  # saída do ConsoleChannel
    assert deliveries(conn) == [(PHONE, "console", None)]
    assert sent_at_set(conn)


# --- CA1/CA5: WhatsApp pelo `agv alerts send` ---


def test_ca1_ca5_cli_sends_one_post_per_contact_records_deliveries_and_sets_sent_at(
    conn,
    farm_at_noon,
    cli_env,
    capsys,
):
    add_contact(conn, farm_at_noon, OTHER)
    record(conn, farm_at_noon, Level.OK)

    with fake_meta() as meta:
        use_whatsapp(cli_env, meta)
        assert agv.main(["alerts", "send"]) == 0

    assert sorted(meta.phones()) == sorted(p.lstrip("+") for p in (PHONE, OTHER))
    for request in meta.requests:
        assert request.path == f"/v23.0/{PNID}/messages"
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        assert request.body["type"] == "template"
    rows = deliveries(conn)
    assert [(p, c) for p, c, _ in rows] == [(PHONE, "whatsapp"), (OTHER, "whatsapp")] or [
        (p, c) for p, c, _ in rows
    ] == [(OTHER, "whatsapp"), (PHONE, "whatsapp")]
    assert all(pid and pid.startswith("wamid.") for _, _, pid in rows)
    assert sent_at_set(conn)
    out = capsys.readouterr()
    assert TOKEN not in out.out + out.err


# --- CA6: falha parcial, reenvio só para quem falta ---


def test_ca6_failed_contact_keeps_alert_pending_and_next_pass_resends_only_to_it(
    conn,
    farm_at_noon,
    cli_env,
    capsys,
    caplog,
):
    add_contact(conn, farm_at_noon, OTHER)
    record(conn, farm_at_noon, Level.OK)
    failing = OTHER.lstrip("+")

    def responder(n, body):
        if body["to"] == failing:
            return 500, {"error": {"code": 131026, "message": "boom"}}
        return 200, {"messages": [{"id": f"wamid.{n}"}]}

    with fake_meta(responder) as meta:
        use_whatsapp(cli_env, meta)
        assert agv.main(["alerts", "send"]) == 0  # falha de contato não derruba a passada
        first = list(meta.requests)
        out = capsys.readouterr()
        assert "falha=1" in out.out
        assert [p for p, _, _ in deliveries(conn)] == [PHONE]
        assert not sent_at_set(conn)

        meta.responder = lambda n, body: (200, {"messages": [{"id": f"wamid.retry{n}"}]})
        meta.requests.clear()
        assert agv.main(["alerts", "send"]) == 0

    assert len(first) == 2
    assert meta.phones() == [failing]  # só o contato sem entrega
    assert sorted(p for p, _, _ in deliveries(conn)) == sorted([PHONE, OTHER])
    assert sent_at_set(conn)
    logs = out.out + out.err + "\n".join(r.getMessage() for r in caplog.records)
    assert TOKEN not in logs and "131026" in logs  # status/código sim, token nunca


def test_ca6_2xx_without_message_id_is_a_failure_not_a_delivery(conn, farm_at_noon, cli_env):
    record(conn, farm_at_noon, Level.OK)

    with fake_meta(lambda n, b: (200, {"messages": []})) as meta:
        use_whatsapp(cli_env, meta)
        assert agv.main(["alerts", "send"]) == 0

    assert deliveries(conn) == [] and not sent_at_set(conn)


def test_ca5_contact_added_between_passes_is_sent_and_alert_completes(
    conn,
    farm_at_noon,
    cli_env,
):
    record(conn, farm_at_noon, Level.OK)
    with fake_meta(lambda n, b: (500, {"error": {"code": 1, "message": "x"}})) as meta:
        use_whatsapp(cli_env, meta)
        agv.main(["alerts", "send"])
    assert not sent_at_set(conn)

    add_contact(conn, farm_at_noon, OTHER)
    with fake_meta() as meta:
        use_whatsapp(cli_env, meta)
        agv.main(["alerts", "send"])

    assert sorted(meta.phones()) == sorted(p.lstrip("+") for p in (PHONE, OTHER))
    assert sent_at_set(conn)


# --- ADR-0037 invariantes seguem valendo com o canal novo ---


def test_invariant_second_pass_after_complete_delivery_sends_nothing(conn, farm_at_noon, cli_env):
    record(conn, farm_at_noon, Level.OK)
    with fake_meta() as meta:
        use_whatsapp(cli_env, meta)
        agv.main(["alerts", "send"])
        agv.main(["alerts", "send"])
    assert len(meta.requests) == 1


# --- notifier como processo com WhatsApp (CA1) ---


def test_ca1_notifier_process_sends_through_whatsapp(db, conn, farm_at_noon):
    import subprocess
    import sys

    from tests.integration.notifier_process_integration_test import ROOT, wait_for

    record(conn, farm_at_noon, Level.OK)
    with fake_meta() as meta:
        env = {
            **env_for(db),
            "ALERT_CHANNEL": "whatsapp",
            "WHATSAPP_TOKEN": TOKEN,
            "WHATSAPP_PHONE_NUMBER_ID": PNID,
            "WHATSAPP_API_URL": meta.url,
            "WHATSAPP_TEMPLATE": "alerta_pulverizacao",
            "WHATSAPP_TEMPLATE_LANG": "pt_BR",
        }
        proc = subprocess.Popen(  # comando fixo do próprio teste
            [sys.executable, "-m", "agrovigilance.entrypoints.notifier"],
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            assert wait_for(lambda: len(meta.requests) == 1, 20)
            assert wait_for(lambda: sent_at_set(conn), 5)
        finally:
            proc.terminate()
            out, err = proc.communicate(timeout=15)
    assert meta.requests[0].headers["authorization"] == f"Bearer {TOKEN}"
    assert TOKEN not in out + err
    assert deliveries(conn)[0][1] == "whatsapp"


# --- CA8: agv alerts cost ---


def seed_deliveries(conn, tenant, whatsapp_recent=10, whatsapp_old=2, console=4):
    record(conn, tenant, Level.OK)
    [(alert_id,)] = conn.execute("SELECT id FROM core.alerts").fetchall()
    recent = datetime(2030, 6, 12, 12, tzinfo=UTC)
    old = recent - timedelta(days=30)
    n = 0
    for count, channel, when in (
        (whatsapp_recent, "whatsapp", recent),
        (whatsapp_old, "whatsapp", old),
        (console, "console", recent),
    ):
        for _ in range(count):
            n += 1
            conn.execute(
                "INSERT INTO core.alert_deliveries"
                " (alert_id, phone, channel, provider_message_id, sent_at)"
                " VALUES (%s, %s, %s, %s, %s)",
                (
                    alert_id,
                    f"+55279000{n:05d}",
                    channel,
                    f"w{n}" if channel == "whatsapp" else None,
                    when,
                ),
            )


def test_ca8_cost_counts_whatsapp_since_date_at_default_price(conn, tenant, cli_env, capsys):
    seed_deliveries(conn, tenant)

    assert agv.main(["alerts", "cost", "--since", "2030-06-01"]) == 0

    out = capsys.readouterr().out
    assert re.search(r"\b10\b", out)  # 10 de WhatsApp no período
    assert re.search(r"\b0[.,]350\b", out)  # 10 x 0,035
    assert not re.search(r"\b(12|14|16)\b", out)  # nem as antigas nem as de console entram


def test_ca8_cost_without_since_counts_everything_on_whatsapp(conn, tenant, cli_env, capsys):
    seed_deliveries(conn, tenant)

    assert agv.main(["alerts", "cost"]) == 0

    out = capsys.readouterr().out
    assert re.search(r"\b12\b", out) and re.search(r"\b0[.,]420\b", out)  # 12 x 0,035


def test_ca8_cost_uses_whatsapp_price_brl_from_env(conn, tenant, cli_env, capsys):
    seed_deliveries(conn, tenant)
    cli_env.setenv("WHATSAPP_PRICE_BRL", "0.2")

    agv.main(["alerts", "cost", "--since", "2030-06-01"])

    assert re.search(r"\b2[.,]000\b", capsys.readouterr().out)  # 10 x 0,2


def test_ca8_cost_shows_three_decimals_without_rounding_the_unit_price(
    conn, tenant, cli_env, capsys
):
    seed_deliveries(conn, tenant, whatsapp_recent=3)

    agv.main(["alerts", "cost", "--since", "2030-06-01"])

    assert re.search(r"R\$ 0[.,]105\b", capsys.readouterr().out)  # 3 x 0,035


def test_ca8_cost_with_no_deliveries_shows_zero(conn, tenant, cli_env, capsys):
    assert agv.main(["alerts", "cost"]) == 0
    assert re.search(r"\b0\b", capsys.readouterr().out)


def test_ca8_cost_rejects_a_malformed_since(cli_env):
    with pytest.raises(SystemExit) as err:
        agv.main(["alerts", "cost", "--since", "ontem"])
    assert err.value.code != 0


# --- queda do banco no meio da passada: duplica no máximo o contato em voo (invariante da spec) ---


def test_db_connection_lost_mid_alert_duplicates_at_most_one_contact(
    db, conn, farm_at_noon, cli_env
):
    extra = ["+5527999990011", "+5527999990012", "+5527999990013"]
    for phone in extra:
        add_contact(conn, farm_at_noon, phone)
    record(conn, farm_at_noon, Level.OK)
    killed = []

    with psycopg.connect(db, autocommit=True) as killer:

        def responder(n, body):
            if n == 1 and not killed:  # o banco cai com o 1º POST em voo
                killer.execute(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
                    " WHERE datname = current_database() AND pid NOT IN (pg_backend_pid(), %s)",
                    (conn.info.backend_pid,),
                )
                killed.append(1)
            return 200, {"messages": [{"id": f"wamid.{n}"}]}

        with fake_meta(responder) as meta:
            use_whatsapp(cli_env, meta)
            with pytest.raises(psycopg.Error):
                agv.main(["alerts", "send"])
            first = meta.phones()
            meta.requests.clear()
            agv.main(["alerts", "send"])
            second = meta.phones()

    assert len(set(first) & set(second)) <= 1
    assert sent_at_set(conn)
