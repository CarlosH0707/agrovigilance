import uuid
from datetime import UTC, datetime, timedelta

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
