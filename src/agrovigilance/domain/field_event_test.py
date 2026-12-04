from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from agrovigilance.domain.field_event import FieldEvent, idempotency_key

TENANT = "7b0e1f3a-5c2d-4e8b-9a61-3f4d2c1b0a99"
OTHER_TENANT = "0c9d8e7f-6a5b-4c3d-8e2f-1a0b9c8d7e6f"
BASE = {"tenant_id": TENANT, "field_id": "f1", "type": "spray_scheduled"}


def event(**overrides):
    return FieldEvent(**{**BASE, "occurred_at": "2026-11-25T10:00:00Z", **overrides})


def test_key_uses_source_event_id_when_present():
    assert idempotency_key(event(source_event_id="abc")) == "field_event:abc"


def test_key_hash_is_deterministic_and_ignores_timezone_notation():
    brt = datetime(2026, 11, 25, 7, 0, tzinfo=timezone(timedelta(hours=-3)))

    key = idempotency_key(event())

    assert key == idempotency_key(event())
    assert key == idempotency_key(event(occurred_at=brt))
    assert key.startswith("field_event:") and len(key) == len("field_event:") + 64


@pytest.mark.parametrize(
    "change",
    [
        {"type": "spray_completed"},
        {"field_id": "f2"},
        {"tenant_id": OTHER_TENANT},
        {"occurred_at": "2026-11-25T10:00:01Z"},
    ],
)
def test_key_hash_changes_with_identifying_fields(change):
    assert idempotency_key(event(**change)) != idempotency_key(event())


def test_naive_datetime_is_rejected():
    with pytest.raises(ValidationError):
        event(occurred_at="2026-11-25T10:00:00")


def test_missing_required_field_is_rejected():
    with pytest.raises(ValidationError):
        FieldEvent(tenant_id=TENANT, field_id="f1", occurred_at="2026-11-25T10:00:00Z")


def test_hash_key_is_a_fixed_value():
    # Literal calculado fora do código: a chave não pode mudar entre deploys nem depender do TZ.
    assert idempotency_key(event()) == (
        "field_event:c4ee9862b69a1d2163e562a0ce308d4587dbfd2cdc5e9408f3d3da6db1fc55d0"
    )


@pytest.mark.parametrize(
    "tenant_id",
    [
        TENANT.upper(),
        "{" + TENANT + "}",
        TENANT.replace("-", ""),
        "urn:uuid:" + TENANT,
        "t1",
        "",
    ],
)
def test_ca6_tenant_outside_the_canonical_uuid_format_is_rejected(tenant_id):
    with pytest.raises(ValidationError):
        event(tenant_id=tenant_id)


def test_ca6_canonical_tenant_is_accepted_and_kept_as_text():
    assert event(tenant_id=OTHER_TENANT).tenant_id == OTHER_TENANT
