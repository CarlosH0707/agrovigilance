"""Chave de idempotência do webhook por produtor (spec tenant-na-chave-do-webhook, CA1-CA5)."""

import json
import shutil
import uuid

import psycopg
import pytest
from fastapi.testclient import TestClient

from agrovigilance.domain.field_event import FieldEvent
from agrovigilance.entrypoints.api import app, get_publisher, get_store
from agrovigilance.entrypoints.worker import process_once
from agrovigilance.infrastructure.database.raw.field_events.repository import FieldEventRepository
from agrovigilance.infrastructure.queues.events.consumer import EventsConsumer
from agrovigilance.infrastructure.queues.events.publisher import EventsPublisher
from scripts.create_queues import ensure_queues
from scripts.migrate import MIGRATIONS_DIR, migrate

pytestmark = pytest.mark.integration


OLD_TENANT = "5d2f9a10-3b7c-4e61-8f0a-9c1d2e3f4a5b"  # tenant do evento gravado antes da V0011


def body(tenant_id, **extra):
    return {
        "tenant_id": tenant_id,
        "field_id": "f1",
        "type": "pulverizacao_agendada",
        "occurred_at": "2026-11-25T10:00:00-03:00",
        "scheduled_for": "2026-11-26T07:00:00-03:00",
        "product": "Opera",
        "equipment": "trator",
        **extra,
    }


@pytest.fixture
def queue_url(sqs):
    suffix = uuid.uuid4().hex[:8]
    return ensure_queues(sqs, f"events-{suffix}", f"events-{suffix}-dlq")


@pytest.fixture
def second_tenant(conn):
    """Segundo produtor com talhão `f1` próprio (mesmo field_id do primeiro)."""
    producer_id = conn.execute(
        "INSERT INTO core.producers (name) VALUES ('Outro') RETURNING id"
    ).fetchone()[0]
    farm_id = conn.execute(
        "INSERT INTO core.farms (producer_id, name, region, timezone)"
        " VALUES (%s, 'Sítio', 'ES', 'America/Sao_Paulo') RETURNING id",
        (producer_id,),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO core.fields (producer_id, field_id, farm_id, name, crop, latitude, longitude)"
        " VALUES (%s, 'f1', %s, 'Café', 'cafe', -19.0, -40.0)",
        (producer_id, farm_id),
    )
    return str(producer_id)


@pytest.fixture
def http(conn, sqs, queue_url):
    app.dependency_overrides = {
        get_store: lambda: FieldEventRepository(conn),
        get_publisher: lambda: EventsPublisher(sqs, queue_url),
    }
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides = {}


def messages(sqs, queue_url):
    got = sqs.receive_message(
        QueueUrl=queue_url,
        MaxNumberOfMessages=10,
        WaitTimeSeconds=1,
        VisibilityTimeout=0,  # só espia: a mensagem continua disponível para o worker
    )
    return [json.loads(m["Body"]) for m in got.get("Messages", [])]


def count(conn):
    return conn.execute("SELECT count(*) FROM raw.field_events").fetchone()[0]


def test_ca1_same_source_event_id_from_two_tenants_stores_both(
    http, conn, sqs, queue_url, tenant, second_tenant, db
):
    a = http.post("/webhooks/field", json=body(tenant, source_event_id="app-123"))
    b = http.post("/webhooks/field", json=body(second_tenant, source_event_id="app-123"))

    assert (a.status_code, b.status_code) == (202, 202)
    rows = conn.execute("SELECT tenant_id, idempotency_key FROM raw.field_events").fetchall()
    assert sorted(rows) == sorted(
        [(tenant, "field_event:app-123"), (second_tenant, "field_event:app-123")]
    )
    sent = messages(sqs, queue_url)
    assert sorted(m["tenant_id"] for m in sent) == sorted([tenant, second_tenant])

    consumer = EventsConsumer(sqs, queue_url, wait_seconds=1)
    done = sum(process_once(consumer, db) for _ in range(4))
    assert done == 2
    ops = conn.execute("SELECT count(*) FROM core.field_operations").fetchone()[0]
    assert ops == 2


def test_ca1_repository_accepts_same_key_for_different_tenants(conn, tenant, second_tenant):

    repo = FieldEventRepository(conn)
    ids = []
    for t in (tenant, second_tenant):
        payload = body(t, source_event_id="app-123")
        ids.append(repo.insert("field_event:app-123", FieldEvent.model_validate(payload), payload))
    assert all(ids) and ids[0] != ids[1]
    assert count(conn) == 2


def test_ca2_same_tenant_resend_is_duplicate(http, conn, sqs, queue_url, tenant):
    event = body(tenant, source_event_id="app-123")
    first = http.post("/webhooks/field", json=event)
    again = [http.post("/webhooks/field", json=event) for _ in range(3)]  # N× = mesmo estado

    assert first.status_code == 202
    assert [r.status_code for r in again] == [200, 200, 200]
    assert all(r.json() == {"status": "duplicate"} for r in again)
    assert count(conn) == 1
    assert len(messages(sqs, queue_url)) == 1


def test_ca3_without_source_event_id_resend_is_duplicate(http, conn, sqs, queue_url, tenant):
    event = body(tenant)
    first = http.post("/webhooks/field", json=event)
    again = http.post("/webhooks/field", json=event)

    assert (first.status_code, again.status_code) == (202, 200)
    assert count(conn) == 1
    assert len(messages(sqs, queue_url)) == 1


def test_ca3_without_source_event_id_other_tenant_is_not_duplicate(
    http, conn, tenant, second_tenant
):
    a = http.post("/webhooks/field", json=body(tenant))
    b = http.post("/webhooks/field", json=body(second_tenant))
    assert (a.status_code, b.status_code) == (202, 202)
    assert count(conn) == 2


def test_ca4_event_stored_before_v0011_is_still_duplicate_after_migrating(
    db, sqs, queue_url, tmp_path
):
    until_v0010 = tmp_path / "ate-v0010"
    until_v0010.mkdir()
    for path in MIGRATIONS_DIR.glob("*.sql"):
        if path.name < "V0011":
            shutil.copy(path, until_v0010 / path.name)
    migrate(db, until_v0010)

    old = body(OLD_TENANT, source_event_id="app-old")
    with psycopg.connect(db, autocommit=True) as conn:
        old_id, ingested_at = conn.execute(
            "INSERT INTO raw.field_events (idempotency_key, tenant_id, field_id, occurred_at, payload)"
            " VALUES ('field_event:app-old', %s, 'f1', now(), %s::jsonb)"
            " RETURNING id, ingested_at",
            (OLD_TENANT, json.dumps(old)),
        ).fetchone()

    assert migrate(db)[0].startswith("V0011")

    with psycopg.connect(db, autocommit=True) as conn:
        app.dependency_overrides = {
            get_store: lambda: FieldEventRepository(conn),
            get_publisher: lambda: EventsPublisher(sqs, queue_url),
        }
        try:
            again = TestClient(app).post("/webhooks/field", json=old)
        finally:
            app.dependency_overrides = {}
        rows = conn.execute("SELECT id, ingested_at, status FROM raw.field_events").fetchall()

    assert again.status_code == 200 and again.json() == {"status": "duplicate"}
    assert rows == [(old_id, ingested_at, "received")]  # raw não foi reescrito
    assert messages(sqs, queue_url) == []


def test_ca5_unique_is_per_tenant_and_key(db):
    migrate(db)
    with psycopg.connect(db) as conn:
        rows = conn.execute(
            """SELECT array_agg(a.attname ORDER BY k.ord)
               FROM pg_index i
               JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, ord) ON true
               JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum
               WHERE i.indrelid = 'raw.field_events'::regclass AND i.indisunique AND NOT i.indisprimary
               GROUP BY i.indexrelid"""
        ).fetchall()
    uniques = [r[0] for r in rows]
    assert ["tenant_id", "idempotency_key"] in uniques
    assert ["idempotency_key"] not in uniques
