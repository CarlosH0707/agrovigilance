import pytest
from fastapi.testclient import TestClient

from agrovigilance.application.ingest_field_event_test import FakePublisher, FakeStore
from agrovigilance.entrypoints.api import app, get_publisher, get_store

TENANT = "7b0e1f3a-5c2d-4e8b-9a61-3f4d2c1b0a99"
EVENT = {
    "tenant_id": TENANT,
    "field_id": "f1",
    "type": "spray_scheduled",
    "occurred_at": "2026-11-25T10:00:00Z",
}


@pytest.fixture
def client():
    store, publisher = FakeStore(), FakePublisher()
    app.dependency_overrides = {get_store: lambda: store, get_publisher: lambda: publisher}
    yield TestClient(app), store, publisher
    app.dependency_overrides = {}


def test_first_post_is_accepted_and_repeat_is_duplicate(client):
    http, store, publisher = client

    first = http.post("/webhooks/field", json={**EVENT, "product": "glifosato"})
    again = http.post("/webhooks/field", json={**EVENT, "product": "glifosato"})

    assert first.status_code == 202
    assert first.json()["status"] == "accepted"
    assert again.status_code == 200
    assert again.json() == {"status": "duplicate"}
    assert len(publisher.messages) == 1
    [(_, payload)] = store.rows.values()
    assert payload["product"] == "glifosato"  # corpo bruto preservado


@pytest.mark.parametrize(
    "body",
    [
        {**EVENT, "occurred_at": "2026-11-25T10:00:00"},
        {"tenant_id": TENANT},
        ["not", "an", "object"],
    ],
)
def test_invalid_body_is_422_and_nothing_happens(client, body):
    http, store, publisher = client

    assert http.post("/webhooks/field", json=body).status_code == 422
    assert store.rows == {} and publisher.messages == []


@pytest.mark.parametrize(
    "tenant_id",
    [
        TENANT.upper(),
        "{" + TENANT + "}",
        TENANT.replace("-", ""),
        "urn:uuid:" + TENANT,
        "t1",
    ],
)
def test_ca6_tenant_outside_the_canonical_format_is_422_and_nothing_happens(client, tenant_id):
    http, store, publisher = client

    response = http.post("/webhooks/field", json={**EVENT, "tenant_id": tenant_id})

    assert response.status_code == 422
    assert store.rows == {} and publisher.messages == []


def test_ca6_canonical_tenant_is_accepted_and_the_message_carries_it(client):
    http, store, publisher = client

    response = http.post("/webhooks/field", json={**EVENT, "source_event_id": "app-1"})

    assert response.status_code == 202
    assert list(store.rows) == ["field_event:app-1"]
    [message] = publisher.messages
    assert message.tenant_id == TENANT


def test_ca6_idempotency_key_of_a_canonical_event_without_source_id_is_unchanged(client):
    http, store, _ = client

    http.post("/webhooks/field", json=EVENT)

    # sha256("tenant|field|type|instante UTC"): a mesma fórmula da main
    assert list(store.rows) == [
        "field_event:c4ee9862b69a1d2163e562a0ce308d4587dbfd2cdc5e9408f3d3da6db1fc55d0"
    ]
