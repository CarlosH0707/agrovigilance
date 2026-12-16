import json
import socket
import threading
import uuid
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from scripts import agv

T0 = datetime(2026, 11, 25, 12, tzinfo=UTC)


class FakeResult:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class FakeConn:
    def __init__(self, rows):
        self.rows, self.calls = rows, []

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        return FakeResult(self.rows)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def close(self):
        pass


class FakeSQS:
    def __init__(self):
        self.sent = []

    def get_queue_url(self, QueueName):
        return {"QueueUrl": f"http://sqs/{QueueName}"}

    def send_message(self, QueueUrl, MessageBody):
        self.sent.append(MessageBody)


@pytest.fixture
def wired(monkeypatch):
    """Banco e fila falsos atrás de `psycopg.connect` e `boto3.client`; cada fonte devolve as mesmas linhas."""
    for name in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"):
        monkeypatch.setenv(name, "x")
    state = {"rows": [], "sqs": FakeSQS(), "conns": []}

    def connect(*args, **kwargs):
        conn = FakeConn(state["rows"])
        state["conns"].append(conn)
        return conn

    monkeypatch.setattr("psycopg.connect", connect)
    monkeypatch.setattr("boto3.client", lambda *a, **k: state["sqs"])
    return state


@pytest.mark.parametrize("value", ["0", "-5", "abc", "1.5", ""])
def test_ca6_invalid_older_than_is_an_argparse_error_and_touches_nothing(wired, value, capsys):
    with pytest.raises(SystemExit) as exit_:
        agv.main(["raw", "republish", "--older-than", value])

    assert exit_.value.code == 2
    assert wired["conns"] == []
    assert wired["sqs"].sent == []


def test_ca6_default_older_than_is_15_minutes(wired):
    assert agv.main(["raw", "republish", "--dry-run"]) == 0

    ages = [params["older_than"] for conn in wired["conns"] for _, params in conn.calls]
    assert ages and set(ages) == {timedelta(minutes=15)}


def test_ca6_older_than_is_in_minutes(wired):
    assert agv.main(["raw", "republish", "--dry-run", "--older-than", "90"]) == 0

    ages = [params["older_than"] for conn in wired["conns"] for _, params in conn.calls]
    assert ages and set(ages) == {timedelta(minutes=90)}


def test_ca4_dry_run_lists_each_stuck_event_and_publishes_nothing(wired, capsys):
    event_id = uuid.uuid4()
    wired["rows"] = [(event_id, "tenant-x", "field-y", T0, T0, {})]

    assert agv.main(["raw", "republish", "--dry-run"]) == 0

    out = capsys.readouterr().out
    assert str(event_id) in out and "tenant-x" in out and "field-y" in out
    assert "field_events" in out and "open_meteo_events" in out
    assert T0.isoformat() in out
    assert wired["sqs"].sent == []


def test_ca5_prints_count_per_source_and_exits_zero(wired, capsys):
    wired["rows"] = [(uuid.uuid4(), "t1", "f1", T0, T0, {})]

    assert agv.main(["raw", "republish"]) == 0

    out = capsys.readouterr().out
    assert "field_events: 1" in out and "open_meteo_events: 1" in out
    assert len(wired["sqs"].sent) == 2


def test_ca5_nothing_stuck_prints_zero_for_both_and_exits_zero(wired, capsys):
    assert agv.main(["raw", "republish"]) == 0

    out = capsys.readouterr().out
    assert "field_events: 0" in out and "open_meteo_events: 0" in out
    assert wired["sqs"].sent == []


def test_ca6_one_minute_is_accepted(wired):
    assert agv.main(["raw", "republish", "--dry-run", "--older-than", "1"]) == 0

    ages = [params["older_than"] for conn in wired["conns"] for _, params in conn.calls]
    assert ages and set(ages) == {timedelta(minutes=1)}


@pytest.mark.parametrize("value", ["5256001", "99999999999999999999"])
def test_ca6_absurdly_large_older_than_is_an_argparse_error(wired, value):
    with pytest.raises(SystemExit) as exit_:
        agv.main(["raw", "republish", "--older-than", value])

    assert exit_.value.code == 2
    assert wired["conns"] == []


def test_ca6_largest_older_than_is_accepted(wired):
    assert agv.main(["raw", "republish", "--dry-run", "--older-than", "5256000"]) == 0


@pytest.mark.parametrize("argv", [[], ["raw"]])
def test_incomplete_command_is_an_argparse_error(wired, argv):
    with pytest.raises(SystemExit) as exit_:
        agv.main(argv)

    assert exit_.value.code == 2
    assert wired["conns"] == []


# --- worker drain (CA1, CA2) ---


@pytest.fixture
def cycles(wired, monkeypatch):
    """`process_once` falso que devolve, ciclo a ciclo, os números dados e registra cada chamada."""
    state = {"results": [], "calls": []}

    def process_once(consumer, conninfo):
        state["calls"].append((consumer, conninfo))
        return state["results"].pop(0)

    monkeypatch.setattr(agv, "process_once", process_once)
    return state


def test_ca1_drain_sums_the_cycles_until_one_processes_nothing(cycles, capsys):
    cycles["results"] = [10, 4, 0]

    assert agv.main(["worker", "drain"]) == 0

    assert "processadas 14" in capsys.readouterr().out
    assert len(cycles["calls"]) == 3


def test_ca1_drain_on_empty_queue_prints_zero_after_one_cycle_with_2s_polling(cycles, capsys):
    cycles["results"] = [0]

    assert agv.main(["worker", "drain"]) == 0

    assert "processadas 0" in capsys.readouterr().out
    [(consumer, _)] = cycles["calls"]
    assert consumer.wait_seconds == 2


def test_ca2_drain_stops_when_a_cycle_processes_nothing_even_if_messages_remain(cycles, capsys):
    # Mensagem que falha volta para a fila e o ciclo devolve 0: o comando não pode insistir.
    cycles["results"] = [3, 0, 99]

    assert agv.main(["worker", "drain"]) == 0

    assert "processadas 3" in capsys.readouterr().out
    assert len(cycles["calls"]) == 2


# --- webhook send (CA3, CA4, CA5) ---


@pytest.fixture
def api():
    """API HTTP falsa em thread: guarda cada POST e responde o que o teste mandar."""
    seen, reply = [], {"status": 202, "body": '{"status":"accepted"}'}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            seen.append((self.path, self.headers.get("Content-Type"), json.loads(raw)))
            body = reply["body"].encode()
            self.send_response(reply["status"])
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield {"url": f"http://127.0.0.1:{server.server_port}", "seen": seen, "reply": reply}
    server.shutdown()
    server.server_close()


SEND = ["webhook", "send", "--tenant", "t1", "--field", "f1"]


def test_ca3_sends_a_scheduled_spraying_with_only_the_given_fields(api, capsys):
    before = datetime.now(UTC)

    code = agv.main([*SEND, "--scheduled-for", "2026-12-01T07:00:00-03:00", "--url", api["url"]])

    assert code == 0
    [(path, content_type, body)] = api["seen"]
    assert path == "/webhooks/field"
    assert content_type.startswith("application/json")
    assert set(body) == {"tenant_id", "field_id", "type", "occurred_at", "scheduled_for"}
    assert (body["tenant_id"], body["field_id"]) == ("t1", "f1")
    assert body["type"] == "pulverizacao_agendada"
    assert datetime.fromisoformat(body["scheduled_for"]) == datetime(2026, 12, 1, 10, tzinfo=UTC)
    occurred = datetime.fromisoformat(body["occurred_at"])
    assert occurred.utcoffset() == timedelta(0)  # agora em UTC, com fuso
    assert before <= occurred <= datetime.now(UTC)
    assert capsys.readouterr().out.strip() == 'http=202 {"status":"accepted"}'


def test_ca3_optional_fields_go_in_the_body_when_given(api):
    code = agv.main(
        [
            *SEND,
            "--scheduled-for", "2026-12-01T07:00:00-03:00",
            "--product", "Opera",
            "--product-class", "fungicida",
            "--equipment", "trator",
            "--source-event-id", "abc-1",
            "--url", api["url"],
        ]
    )  # fmt: skip

    assert code == 0
    [(_, _, body)] = api["seen"]
    assert (body["product"], body["product_class"]) == ("Opera", "fungicida")
    assert (body["equipment"], body["source_event_id"]) == ("trator", "abc-1")


def test_ca4_completed_spraying_is_sent_without_scheduled_for(api):
    code = agv.main([*SEND, "--type", "pulverizacao_concluida", "--url", api["url"]])

    assert code == 0
    [(_, _, body)] = api["seen"]
    assert body["type"] == "pulverizacao_concluida"
    assert "scheduled_for" not in body


def test_ca4_same_source_event_id_twice_prints_202_then_200_duplicate_both_exit_zero(api, capsys):
    argv = [
        *SEND,
        "--type",
        "pulverizacao_concluida",
        "--source-event-id",
        "s1",
        "--url",
        api["url"],
    ]

    assert agv.main(argv) == 0
    api["reply"].update(status=200, body='{"status":"duplicate"}')
    assert agv.main(argv) == 0

    lines = capsys.readouterr().out.strip().splitlines()
    assert lines == ['http=202 {"status":"accepted"}', 'http=200 {"status":"duplicate"}']
    assert [b["source_event_id"] for _, _, b in api["seen"]] == ["s1", "s1"]


@pytest.mark.parametrize("status", [422, 500])
def test_ca5_error_status_prints_status_and_body_and_exits_one(api, capsys, status):
    api["reply"].update(status=status, body='{"detail":"ruim"}')

    code = agv.main([*SEND, "--scheduled-for", "2026-12-01T07:00:00-03:00", "--url", api["url"]])

    assert code == 1
    assert capsys.readouterr().out.strip() == f'http={status} {{"detail":"ruim"}}'


def test_ca5_api_down_prints_one_connection_error_line_and_exits_one_without_traceback(capsys):
    with socket.socket() as s:  # porta livre que ninguém escuta
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    code = agv.main(
        [*SEND, "--scheduled-for", "2026-12-01T07:00:00-03:00", "--url", f"http://127.0.0.1:{port}"]
    )

    captured = capsys.readouterr()
    assert code == 1
    assert "Traceback" not in captured.out + captured.err
    assert len((captured.out + captured.err).strip().splitlines()) == 1


# --- snapshot show e dlq peek (CA6, CA9) ---


def test_ca6_snapshot_show_without_snapshot_says_so_and_exits_one(wired, capsys):
    wired["rows"] = []

    assert agv.main(["snapshot", "show", "--tenant", "t1", "--field", "f1"]) == 1

    assert capsys.readouterr().out.strip() != ""


@pytest.mark.parametrize("argv", [["snapshot", "show", "--field", "f1"], ["snapshot", "show"]])
def test_snapshot_show_requires_tenant_and_field(wired, argv):
    with pytest.raises(SystemExit) as exit_:
        agv.main(argv)

    assert exit_.value.code == 2
    assert wired["conns"] == []


class PeekSQS:
    """Só o que o `dlq peek` pode usar: ler. Qualquer outra chamada vira AttributeError."""

    def __init__(self, bodies):
        self.bodies = bodies
        self.received = []

    def get_queue_url(self, QueueName):
        assert QueueName.endswith("-dlq")
        return {"QueueUrl": f"http://sqs/{QueueName}"}

    def get_queue_attributes(self, QueueUrl, AttributeNames):
        return {"Attributes": {"ApproximateNumberOfMessages": str(len(self.bodies))}}

    def receive_message(self, **kwargs):
        self.received.append(kwargs)
        shown = self.bodies[: kwargs["MaxNumberOfMessages"]]
        return {
            "Messages": [
                {
                    "Body": b,
                    "ReceiptHandle": f"r{i}",
                    "Attributes": {"ApproximateReceiveCount": "7"},
                }
                for i, b in enumerate(shown)
            ]
        }


def test_ca9_dlq_peek_prints_count_and_bodies_with_receive_count_without_hiding_messages(
    wired, monkeypatch, capsys
):
    sqs = PeekSQS(["corpo-um", "corpo-dois"])
    monkeypatch.setattr("boto3.client", lambda *a, **k: sqs)

    assert agv.main(["dlq", "peek"]) == 0

    out = capsys.readouterr().out
    assert "na DLQ: 2" in out
    for body in ("corpo-um", "corpo-dois"):
        [line] = [line for line in out.splitlines() if body in line]
        assert "7" in line
    [call] = sqs.received
    assert call["VisibilityTimeout"] == 0  # as mensagens ficam visíveis na hora
    assert call["MaxNumberOfMessages"] == 10


def test_ca9_dlq_peek_shows_at_most_ten_but_counts_all(wired, monkeypatch, capsys):
    sqs = PeekSQS([f"corpo-{i:03}" for i in range(168)])
    monkeypatch.setattr("boto3.client", lambda *a, **k: sqs)

    assert agv.main(["dlq", "peek"]) == 0

    out = capsys.readouterr().out
    assert "na DLQ: 168" in out
    assert sum("corpo-" in line for line in out.splitlines()) == 10


def test_ca9_empty_dlq_prints_zero_and_exits_zero(wired, monkeypatch, capsys):
    monkeypatch.setattr("boto3.client", lambda *a, **k: PeekSQS([]))

    assert agv.main(["dlq", "peek"]) == 0

    assert "na DLQ: 0" in capsys.readouterr().out


def test_ca5_endpoint_that_does_not_speak_http_exits_one_without_traceback(capsys):
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()

    def answer_garbage():
        conn, _ = server.accept()
        conn.recv(65536)
        conn.sendall(b"SSH-2.0-OpenSSH\r\n")
        conn.close()

    threading.Thread(target=answer_garbage, daemon=True).start()
    with server:
        url = f"http://127.0.0.1:{server.getsockname()[1]}"
        code = agv.main([*SEND, "--scheduled-for", "2026-12-01T07:00:00-03:00", "--url", url])

    captured = capsys.readouterr()
    assert code == 1
    assert "Traceback" not in captured.out + captured.err
    assert len((captured.out + captured.err).strip().splitlines()) == 1


def test_ca3_default_url_is_localhost_8000(monkeypatch):
    seen = []

    def fake_urlopen(request, timeout=None):
        seen.append(request.full_url)
        raise OSError("sem rede no teste")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    assert agv.main([*SEND, "--scheduled-for", "2026-12-01T07:00:00-03:00"]) == 1

    assert seen == ["http://localhost:8000/webhooks/field"]


def test_ca5_malformed_url_exits_one_without_traceback(capsys):
    code = agv.main([*SEND, "--type", "pulverizacao_concluida", "--url", "nao-e-url"])

    assert code == 1
    assert capsys.readouterr().out.startswith("erro de conexão com nao-e-url:")


# --- endurece-whatsapp CA5/CA6: `alerts cost` ---


@pytest.mark.parametrize("price", ["abc", "1,5", "", "-0.01", "-1", "Infinity", "NaN"])
def test_ca5_invalid_whatsapp_price_fails_with_a_clear_message_and_no_traceback(
    price, monkeypatch, capsys
):
    monkeypatch.setenv("WHATSAPP_PRICE_BRL", price)
    monkeypatch.setattr(
        agv.psycopg, "connect", lambda *a, **k: pytest.fail("validar antes do banco")
    )

    try:
        code = agv.main(["alerts", "cost"])
    except SystemExit as exit_:  # padrão argparse também serve
        code = exit_.code
    err = capsys.readouterr().err

    assert code not in (0, None)
    assert "WHATSAPP_PRICE_BRL" in err


def test_ca6_since_help_says_the_date_is_utc(capsys):
    with pytest.raises(SystemExit):
        agv.main(["alerts", "cost", "--help"])
    assert "UTC" in capsys.readouterr().out


def test_ca5_zero_price_is_valid(monkeypatch, capsys):
    monkeypatch.setenv("WHATSAPP_PRICE_BRL", "0")
    monkeypatch.setattr(agv, "conninfo_from_env", lambda: "")
    monkeypatch.setattr(agv.psycopg, "connect", lambda *a, **k: FakeConn([(3,)]))
    assert agv.main(["alerts", "cost"]) == 0
    assert "R$ 0.000" in capsys.readouterr().out
