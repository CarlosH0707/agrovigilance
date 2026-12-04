import json
from uuid import uuid4

import pytest
from pydantic import ValidationError

from agrovigilance.domain.event_message import (
    FieldEventMessage,
    Source,
    WeatherMessage,
    parse,
)


def test_ca4_source_values_are_the_raw_table_names():
    assert {s.value for s in Source} == {"field_events", "open_meteo_events"}
    assert Source("field_events") is Source.FIELD_EVENTS


def test_ca5_field_event_json_keeps_the_keys_and_values_of_main():
    event_id = uuid4()

    message = FieldEventMessage(event_id=event_id, tenant_id="t1", field_id="f1")

    assert json.loads(message.model_dump_json()) == {
        "source": "field_events",
        "event_id": str(event_id),
        "tenant_id": "t1",
        "field_id": "f1",
    }
    assert message.source is Source.FIELD_EVENTS


def test_ca5_weather_json_keeps_the_keys_and_values_of_main():
    ids = [uuid4(), uuid4()]

    message = WeatherMessage(event_ids=ids, tenant_id="t1", field_id="f1")

    assert json.loads(message.model_dump_json()) == {
        "source": "open_meteo_events",
        "event_ids": [str(i) for i in ids],
        "tenant_id": "t1",
        "field_id": "f1",
    }
    assert message.source is Source.OPEN_METEO_EVENTS


def test_ca5_body_in_the_format_of_main_is_parsed_into_the_right_type():
    one, ids = uuid4(), [uuid4(), uuid4()]
    old_field = json.dumps(
        {"source": "field_events", "event_id": str(one), "tenant_id": "t1", "field_id": "f1"}
    )
    old_weather = json.dumps(
        {
            "source": "open_meteo_events",
            "event_ids": [str(i) for i in ids],
            "tenant_id": "t1",
            "field_id": "f1",
        }
    )

    field_msg, weather_msg = parse(old_field), parse(old_weather)

    assert isinstance(field_msg, FieldEventMessage) and field_msg.event_id == one
    assert isinstance(weather_msg, WeatherMessage) and weather_msg.event_ids == ids


def test_ca5_roundtrip_through_json_is_the_same_message():
    for message in (
        FieldEventMessage(event_id=uuid4(), tenant_id="t1", field_id="f1"),
        WeatherMessage(event_ids=[uuid4(), uuid4()], tenant_id="t1", field_id="f1"),
    ):
        assert parse(message.model_dump_json()) == message


@pytest.mark.parametrize(
    "body",
    [
        "não é json",
        json.dumps({"source": "outra_fonte", "event_id": str(uuid4())}),
        json.dumps({"event_id": str(uuid4()), "tenant_id": "t1", "field_id": "f1"}),
        json.dumps({"source": "field_events", "tenant_id": "t1", "field_id": "f1"}),
        json.dumps(
            {"source": "field_events", "event_id": "123", "tenant_id": "t1", "field_id": "f1"}
        ),
        json.dumps({"source": "open_meteo_events", "tenant_id": "t1", "field_id": "f1"}),
        json.dumps(
            {"source": "open_meteo_events", "event_ids": [], "tenant_id": "t1", "field_id": "f1"}
        ),
        json.dumps(
            {
                "source": "open_meteo_events",
                "event_ids": ["123"],
                "tenant_id": "t1",
                "field_id": "f1",
            }
        ),
        # o formato antigo de clima (um id) e o de apontamento com lista continuam inválidos
        json.dumps(
            {
                "source": "open_meteo_events",
                "event_id": str(uuid4()),
                "tenant_id": "t1",
                "field_id": "f1",
            }
        ),
        json.dumps(
            {
                "source": "field_events",
                "event_ids": [str(uuid4())],
                "tenant_id": "t1",
                "field_id": "f1",
            }
        ),
    ],
)
def test_ca5_malformed_body_fails_validation(body):
    with pytest.raises(ValidationError):
        parse(body)


@pytest.mark.parametrize("missing", ["tenant_id", "field_id"])
@pytest.mark.parametrize(
    "ids",
    [
        {"source": "field_events", "event_id": str(uuid4())},
        {"source": "open_meteo_events", "event_ids": [str(uuid4())]},
    ],
)
def test_ca5_message_without_tenant_or_field_fails_validation(missing, ids):
    body = {**ids, "tenant_id": "t1", "field_id": "f1"}
    del body[missing]

    with pytest.raises(ValidationError):
        parse(json.dumps(body))
