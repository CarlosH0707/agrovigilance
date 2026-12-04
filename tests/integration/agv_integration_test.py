"""Comandos de operação do `agv` contra Postgres e Floci reais (ADR-0033): drain, snapshot show, dlq peek."""

import time
import uuid
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict

from agrovigilance.application import ingest_field_event
from agrovigilance.domain.field_event import FieldEvent
from agrovigilance.domain.spraying_window import Level
from agrovigilance.infrastructure.database.raw.field_events.repository import FieldEventRepository
from agrovigilance.infrastructure.database.read.field_snapshot.repository import (
    FieldSnapshotRepository,
)
from agrovigilance.infrastructure.queues.events.publisher import DLQ_NAME, EventsPublisher
from scripts import agv
from scripts.create_queues import MAX_RECEIVE_COUNT, ensure_queues
from scripts.redrive_dlq import redrive

pytestmark = pytest.mark.integration


@pytest.fixture
def env(db, sqs, monkeypatch):
    """Aponta o `agv` para o Postgres e o Floci de teste; fila e DLQ com os nomes de produção, limpas."""
    for key, value in conninfo_to_dict(db).items():
        monkeypatch.setenv(f"POSTGRES_{'DB' if key == 'dbname' else key.upper()}", str(value))
    monkeypatch.setattr("boto3.client", lambda *a, **k: sqs)
    queue_url = ensure_queues(sqs)
    dlq_url = sqs.get_queue_url(QueueName=DLQ_NAME)["QueueUrl"]
    yield queue_url, dlq_url
    for url in (queue_url, dlq_url):
        sqs.purge_queue(QueueUrl=url)


def publish_concluded(db, sqs, queue_url, tenant, n):
    with psycopg.connect(db, autocommit=True) as conn:
        for _ in range(n):
            body = {
                "tenant_id": tenant,
                "field_id": "f1",
                "type": "pulverizacao_concluida",
                "occurred_at": "2026-11-25T10:00:00-03:00",
                "source_event_id": uuid.uuid4().hex,
            }
            ingest_field_event.ingest(
                FieldEvent.model_validate(body),
                body,
                FieldEventRepository(conn),
                EventsPublisher(sqs, queue_url),
            )


def raw_statuses(db):
    with psycopg.connect(db) as conn:
        return [r[0] for r in conn.execute("SELECT status FROM raw.field_events").fetchall()]


def visible(sqs, url):
    sqs.set_queue_attributes(QueueUrl=url, Attributes={"VisibilityTimeout": "0"})
    return sqs.receive_message(QueueUrl=url, MaxNumberOfMessages=10, WaitTimeSeconds=1).get(
        "Messages", []
    )


def test_ca1_drain_processes_everything_and_leaves_the_queue_empty(db, sqs, env, tenant, capsys):
    queue_url, _ = env
    publish_concluded(db, sqs, queue_url, tenant, 12)  # mais que um receive de 10

    assert agv.main(["worker", "drain"]) == 0

    assert "processadas 12" in capsys.readouterr().out
    assert raw_statuses(db) == ["processed"] * 12
    assert visible(sqs, queue_url) == []


def test_ca1_drain_on_empty_queue_prints_zero_within_seconds(env, tenant, capsys):
    started = time.monotonic()

    assert agv.main(["worker", "drain"]) == 0

    assert "processadas 0" in capsys.readouterr().out
    assert time.monotonic() - started < 10  # long polling de 2 s, não de 20


def test_ca2_failing_message_does_not_trap_drain_and_stays_in_the_queue(
    db, sqs, env, tenant, capsys
):
    queue_url, _ = env
    publish_concluded(db, sqs, queue_url, tenant, 1)
    sqs.send_message(QueueUrl=queue_url, MessageBody="lixo")

    assert agv.main(["worker", "drain"]) == 0

    assert "processadas 1" in capsys.readouterr().out
    assert [m["Body"] for m in visible(sqs, queue_url)] == ["lixo"]


def test_ca9_dlq_peek_changes_nothing_and_redrive_brings_everything_back(sqs, env, capsys):
    queue_url, dlq_url = env
    bodies = [f"morta-{i}" for i in range(3)]
    for body in bodies:
        sqs.send_message(QueueUrl=queue_url, MessageBody=body)
    # Recebe sem apagar até estourar o maxReceiveCount: é assim que a mensagem chega à DLQ de verdade
    # (e só assim o redrive nativo sabe devolvê-la à fila de origem).
    sqs.set_queue_attributes(QueueUrl=queue_url, Attributes={"VisibilityTimeout": "0"})
    for _ in range(MAX_RECEIVE_COUNT + 1):
        sqs.receive_message(QueueUrl=queue_url, MaxNumberOfMessages=10, WaitTimeSeconds=1)

    def depth():
        attrs = sqs.get_queue_attributes(
            QueueUrl=dlq_url, AttributeNames=["ApproximateNumberOfMessages"]
        )
        return int(attrs["Attributes"]["ApproximateNumberOfMessages"])

    assert depth() == 3
    assert agv.main(["dlq", "peek"]) == 0
    out = capsys.readouterr().out

    assert "na DLQ: 3" in out
    assert all(body in out for body in bodies)
    assert depth() == 3  # nada apagado nem movido
    # VisibilityTimeout=0: as mensagens continuam visíveis na hora, então um segundo peek as vê de novo
    assert agv.main(["dlq", "peek"]) == 0
    again = capsys.readouterr().out
    assert all(body in again for body in bodies)
    assert redrive(sqs) == 3
    got = sqs.receive_message(QueueUrl=queue_url, MaxNumberOfMessages=10, WaitTimeSeconds=1)
    assert sorted(m["Body"] for m in got["Messages"]) == bodies


def test_ca9_empty_dlq_prints_zero(env, capsys):
    assert agv.main(["dlq", "peek"]) == 0
    assert "na DLQ: 0" in capsys.readouterr().out


# --- snapshot show (CA6, CA7) ---

HOUR = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
SHOW = ["snapshot", "show", "--tenant"]


def raw_id(conn, table, tenant):
    return conn.execute(
        f"INSERT INTO raw.{table} (idempotency_key, tenant_id, field_id, occurred_at, payload)"
        " VALUES (gen_random_uuid()::text, %s, 'f1', now(), '{}') RETURNING id",
        (tenant,),
    ).fetchone()[0]


def seed(conn, tenant, *, hours=72, wind=5.0, scheduled=True, windy_hours=()):
    for h in range(hours):
        conn.execute(
            "INSERT INTO core.weather_forecasts (raw_event_id, tenant_id, field_id, target_hour,"
            " fetched_at, temperature_c, relative_humidity_pct, precipitation_probability_pct,"
            " wind_speed_kmh) VALUES (%s, %s, 'f1', %s, now(), 25, 70, 0, %s)",
            (
                raw_id(conn, "open_meteo_events", tenant),
                tenant,
                HOUR + timedelta(hours=h),
                40.0 if h in windy_hours else wind,
            ),
        )
    if scheduled:
        conn.execute(
            "INSERT INTO core.field_operations (raw_event_id, tenant_id, field_id, type,"
            " occurred_at, scheduled_for, product, product_class, equipment)"
            " VALUES (%s, %s, 'f1', 'pulverizacao_agendada', now(), %s, 'opera', 'fungicida',"
            " 'trator')",
            (raw_id(conn, "field_events", tenant), tenant, HOUR + timedelta(hours=3)),
        )
    FieldSnapshotRepository(conn).refresh(tenant, "f1")


def alert_count(conn):
    return conn.execute("SELECT count(*) FROM core.alerts").fetchone()[0]


def test_ca6_snapshot_show_prints_the_open_schedule_and_the_forecast(conn, env, tenant, capsys):
    seed(conn, tenant)

    assert agv.main([*SHOW, tenant, "--field", "f1"]) == 0

    out = capsys.readouterr().out
    assert "opera" in out and "fungicida" in out and "trator" in out
    assert "72" in out  # quantas horas de previsão


def test_ca6_snapshot_show_without_snapshot_exits_one(env, tenant, capsys):
    assert agv.main([*SHOW, tenant, "--field", "f1"]) == 1
    assert capsys.readouterr().out.strip() != ""


def test_ca7_assess_prints_level_and_violations_and_writes_no_alert(conn, env, tenant, capsys):
    seed(conn, tenant, wind=40.0)  # vento forte o tempo todo
    assert alert_count(conn) == 0

    assert agv.main([*SHOW, tenant, "--field", "f1", "--assess"]) == 0
    assert agv.main([*SHOW, tenant, "--field", "f1", "--assess"]) == 0

    out = capsys.readouterr().out
    assert Level.NO_WINDOW.value in out
    assert "wind_max_kmh" in out
    assert alert_count(conn) == 0


def test_ca7_assess_postpone_prints_suggestion_and_violation_details(conn, env, tenant, capsys):
    seed(conn, tenant, windy_hours=range(3, 7))  # vento ruim só nas horas agendadas

    assert agv.main([*SHOW, tenant, "--field", "f1", "--assess"]) == 0

    out = capsys.readouterr().out
    assert f"nível: {Level.POSTPONE.value}" in out
    assert "sugestão: " in out
    [line] = [line for line in out.splitlines() if "wind_max_kmh" in line][:1]
    assert "gravidade=blocking" in line and "valor=" in line and "tolerável=-" in line
    assert "None" not in out
    assert alert_count(conn) == 0


def test_ca6_snapshot_show_without_assess_prints_no_assessment(conn, env, tenant, capsys):
    seed(conn, tenant, wind=40.0)

    assert agv.main([*SHOW, tenant, "--field", "f1"]) == 0

    out = capsys.readouterr().out
    assert "nível:" not in out and "sem avaliação" not in out


def test_ca7_assess_ok_level_also_writes_nothing(conn, env, tenant, capsys):
    seed(conn, tenant)

    assert agv.main([*SHOW, tenant, "--field", "f1", "--assess"]) == 0

    assert Level.OK.value in capsys.readouterr().out
    assert alert_count(conn) == 0


def test_ca7_assess_without_schedule_says_no_assessment_and_exits_zero(conn, env, tenant, capsys):
    seed(conn, tenant, scheduled=False)

    assert agv.main([*SHOW, tenant, "--field", "f1", "--assess"]) == 0

    assert "sem avaliação" in capsys.readouterr().out


def test_ca7_assess_with_forecast_not_covering_the_window_says_no_assessment(
    conn, env, tenant, capsys
):
    seed(conn, tenant, hours=1)

    assert agv.main([*SHOW, tenant, "--field", "f1", "--assess"]) == 0

    assert "sem avaliação" in capsys.readouterr().out
    assert alert_count(conn) == 0


def test_ca6_snapshot_show_prints_dash_for_empty_schedule_fields(conn, env, tenant, capsys):
    seed(conn, tenant)
    conn.execute(
        "UPDATE core.field_operations SET product = NULL, product_class = NULL, equipment = NULL"
    )
    FieldSnapshotRepository(conn).refresh(tenant, "f1")

    assert agv.main([*SHOW, tenant, "--field", "f1"]) == 0

    out = capsys.readouterr().out
    assert "None" not in out
    assert out.count("=-") >= 3  # produto, classe e equipamento
