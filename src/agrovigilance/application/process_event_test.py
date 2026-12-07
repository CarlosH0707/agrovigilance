import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from agrovigilance.application.process_event import (
    handle,
    process_field_operation,
    process_weather,
)
from agrovigilance.domain.event_message import Source
from agrovigilance.domain.raw_event import RawEvent, RawStatus

NOW = datetime(2026, 11, 25, 12, tzinfo=UTC)
WEATHER_PAYLOAD = {
    "utc_offset_seconds": 0,
    "hourly_units": {
        "temperature_2m": "°C",
        "relative_humidity_2m": "%",
        "precipitation_probability": "%",
        "wind_speed_10m": "km/h",
    },
    "hourly": {
        "time": "2026-11-26T15:00",
        "temperature_2m": 28.4,
        "relative_humidity_2m": 61,
        "precipitation_probability": 10,
        "wind_speed_10m": 7.2,
    },
}


class FakeRaw:
    def __init__(self, *payloads):
        self.rows = {}
        for payload in payloads:
            row = RawEvent(uuid4(), "t1", "f1", NOW, NOW, payload)
            self.rows[row.id] = row
        self.status = {}

    def get(self, event_id):
        return self.rows.get(event_id)

    def set_status(self, event_id, status):
        self.status[event_id] = status


class FakeCore:
    def __init__(self):
        self.items = {}

    def insert(self, item):
        self.items.setdefault(item.raw_event_id, item)  # como o ON CONFLICT DO NOTHING

    def insert_all(self, items):
        for item in list(items):
            self.insert(item)


class FakeSnapshot:
    def __init__(self):
        self.refreshed = []
        self.checked = []

    def refresh(self, tenant_id, field_id):
        self.refreshed.append((tenant_id, field_id))

    def check_alert(self, tenant_id, field_id):
        # O alerta só é avaliado com o snapshot já atualizado.
        assert self.refreshed[-1] == (tenant_id, field_id)
        self.checked.append((tenant_id, field_id))


class FakeFields:
    def __init__(self, *registered):
        self.registered = set(registered) or {("t1", "f1")}

    def get(self, tenant_id, field_id):
        # Só `get` (ADR-0026): o caso de uso não tem outra porta para perguntar do talhão.
        return object() if (tenant_id, field_id) in self.registered else None


def only_id(raw):
    [event_id] = raw.rows
    return event_id


def test_weather_goes_to_core_and_raw_is_processed():
    raw, core, snapshot = FakeRaw(WEATHER_PAYLOAD), FakeCore(), FakeSnapshot()
    event_id = only_id(raw)

    assert process_weather([event_id], raw, core, snapshot, snapshot.check_alert) == "processed"
    assert core.items[event_id].wind_speed_kmh == 7.2
    assert core.items[event_id].fetched_at == NOW  # o ingested_at do raw
    assert snapshot.refreshed == snapshot.checked == [("t1", "f1")]
    assert raw.status == {event_id: "processed"}


def test_processing_twice_keeps_one_canonical_row():
    raw, core, snapshot = FakeRaw({"type": "pulverizacao_concluida"}), FakeCore(), FakeSnapshot()
    event_id = only_id(raw)

    process_field_operation(event_id, raw, core, snapshot, FakeFields(), snapshot.check_alert)
    process_field_operation(event_id, raw, core, snapshot, FakeFields(), snapshot.check_alert)
    assert list(core.items) == [event_id]
    assert (
        snapshot.refreshed == snapshot.checked == [("t1", "f1")] * 2
    )  # recalcular de novo é inofensivo
    assert raw.status == {event_id: "processed"}


def test_invalid_operation_is_rejected_without_error():
    raw, core, snapshot = FakeRaw({"type": "colheita"}), FakeCore(), FakeSnapshot()
    event_id = only_id(raw)

    assert (
        process_field_operation(event_id, raw, core, snapshot, FakeFields(), snapshot.check_alert)
        == "rejected"
    )
    assert core.items == {}
    assert snapshot.refreshed == []
    assert raw.status == {event_id: "rejected"}


def test_bad_weather_unit_raises_so_the_message_goes_back():
    payload = {**WEATHER_PAYLOAD, "hourly_units": {}}
    raw, core, snapshot = FakeRaw(payload), FakeCore(), FakeSnapshot()

    with pytest.raises(ValueError, match="unidade"):
        process_weather([only_id(raw)], raw, core, snapshot, snapshot.check_alert)
    assert snapshot.refreshed == []
    assert raw.status == {}


def test_missing_raw_row_raises():
    with pytest.raises(LookupError):
        process_weather(
            [uuid4()], FakeRaw(), FakeCore(), FakeSnapshot(), FakeSnapshot().check_alert
        )


def test_handle_routes_by_source():
    event_id = uuid4()
    seen = []
    handlers = {Source.FIELD_EVENTS: lambda i: seen.append(i) or RawStatus.PROCESSED}
    body = json.dumps(
        {"source": "field_events", "event_id": str(event_id), "tenant_id": "t1", "field_id": "f1"}
    )

    assert handle(body, handlers) == "processed"
    assert seen == [event_id]


def test_ca3_handle_gives_the_weather_handler_all_ids_in_order():
    ids = [uuid4() for _ in range(4)]
    seen = []
    handlers = {Source.OPEN_METEO_EVENTS: lambda i: seen.append(list(i)) or RawStatus.PROCESSED}
    body = json.dumps(
        {
            "source": "open_meteo_events",
            "event_ids": [str(i) for i in ids],
            "tenant_id": "t1",
            "field_id": "f1",
        }
    )

    assert handle(body, handlers) == "processed"
    assert seen == [ids]


@pytest.mark.parametrize(
    "body",
    [
        "não é json",
        json.dumps(
            {"source": "outra_fonte", "event_id": str(uuid4()), "tenant_id": "t1", "field_id": "f1"}
        ),
        json.dumps(
            {"source": "field_events", "event_id": "123", "tenant_id": "t1", "field_id": "f1"}
        ),
        # CA7: formato antigo de clima (um id por hora) é inválido, vai para a DLQ.
        json.dumps(
            {
                "source": "open_meteo_events",
                "event_id": str(uuid4()),
                "tenant_id": "t1",
                "field_id": "f1",
            }
        ),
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
        # CA8: apontamento continua com `event_id` único.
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
def test_handle_refuses_malformed_message(body):
    handlers = {
        Source.FIELD_EVENTS: lambda i: RawStatus.PROCESSED,
        Source.OPEN_METEO_EVENTS: lambda i: RawStatus.PROCESSED,
    }
    with pytest.raises(ValidationError):
        handle(body, handlers)


def test_ca7_old_weather_message_never_reaches_the_handler():
    called = []
    handlers = {Source.OPEN_METEO_EVENTS: lambda i: called.append(i) or RawStatus.PROCESSED}
    body = json.dumps(
        {
            "source": "open_meteo_events",
            "event_id": str(uuid4()),
            "tenant_id": "t1",
            "field_id": "f1",
        }
    )

    with pytest.raises(ValidationError):
        handle(body, handlers)
    assert called == []


def test_operation_for_an_unregistered_field_is_rejected():
    raw, core, snapshot = FakeRaw({"type": "pulverizacao_concluida"}), FakeCore(), FakeSnapshot()
    event_id = only_id(raw)

    status = process_field_operation(
        event_id, raw, core, snapshot, FakeFields(("t1", "outro")), snapshot.check_alert
    )

    assert status == "rejected"
    assert raw.status[event_id] == "rejected"
    assert core.items == {}
    assert snapshot.refreshed == []


@pytest.mark.parametrize(
    ("tenant_id", "field_id", "registered"),
    [
        ("t1", "f1", ("t2", "f1")),  # talhão de outro produtor
        ("nao-e-uuid", "f1", ("t1", "f1")),  # tenant que não está no cadastro
        ("t1", "f1", ("t1", "f9")),  # talhão não cadastrado
    ],
)
def test_ca8_unregistered_field_operation_is_rejected_without_core_or_error(
    tenant_id, field_id, registered
):
    raw, core, snapshot = FakeRaw({"type": "pulverizacao_concluida"}), FakeCore(), FakeSnapshot()
    event_id = only_id(raw)
    raw.rows[event_id] = RawEvent(
        event_id, tenant_id, field_id, NOW, NOW, {"type": "pulverizacao_concluida"}
    )

    status = process_field_operation(
        event_id, raw, core, snapshot, FakeFields(registered), snapshot.check_alert
    )

    assert status == RawStatus.REJECTED  # devolve, não levanta: sem DLQ
    assert raw.status == {event_id: RawStatus.REJECTED}
    assert core.items == {}
    assert snapshot.refreshed == snapshot.checked == []


def test_ca8_registered_field_operation_is_processed_through_get():
    raw, core, snapshot = FakeRaw({"type": "pulverizacao_concluida"}), FakeCore(), FakeSnapshot()
    event_id = only_id(raw)

    status = process_field_operation(
        event_id, raw, core, snapshot, FakeFields(("t1", "f1")), snapshot.check_alert
    )

    assert status == RawStatus.PROCESSED
    assert list(core.items) == [event_id]


class Spy:
    """Registra a ordem das chamadas de core/snapshot/alerta/raw, para provar tudo-ou-nada e ordem."""

    def __init__(self):
        self.log = []

    def insert_all(self, items):
        self.log.append(("insert_all", [i.raw_event_id for i in items]))

    def refresh(self, tenant_id, field_id):
        self.log.append(("refresh", tenant_id, field_id))

    def check_alert(self, tenant_id, field_id):
        self.log.append(("check", tenant_id, field_id))

    def set_status(self, event_id, status):
        self.log.append(("status", event_id, status))


class SpyRaw(FakeRaw):
    def __init__(self, spy, *payloads):
        super().__init__(*payloads)
        self.spy = spy

    def add(self, tenant, field, payload=WEATHER_PAYLOAD):
        row = RawEvent(uuid4(), tenant, field, NOW, NOW, payload)
        self.rows[row.id] = row
        return row.id

    def set_status(self, event_id, status):
        self.spy.set_status(event_id, status)


def hour_payload(hour):
    return {
        **WEATHER_PAYLOAD,
        "hourly": {**WEATHER_PAYLOAD["hourly"], "time": f"2026-11-26T{hour:02d}:00"},
    }


def collection(n=5):
    spy = Spy()
    raw = SpyRaw(spy, *[hour_payload(h) for h in range(n)])
    return spy, raw, list(raw.rows)


def test_ca3_collection_is_stored_whole_then_snapshot_and_alert_once_then_raw_processed():
    spy, raw, ids = collection(5)

    assert process_weather(ids, raw, spy, spy, spy.check_alert) == "processed"

    assert spy.log == [
        ("insert_all", ids),  # as 5 horas, na ordem da mensagem, numa só chamada
        ("refresh", "t1", "f1"),
        ("check", "t1", "f1"),
        *[("status", i, "processed") for i in ids],
    ]


def test_ca3_each_distinct_field_is_refreshed_and_checked_once_after_the_insert():
    spy, raw, _ = collection(0)
    ids = [raw.add("t1", "f1"), raw.add("t1", "f2"), raw.add("t2", "f1"), raw.add("t1", "f1")]

    process_weather(ids, raw, spy, spy, spy.check_alert)

    assert spy.log[0] == ("insert_all", ids)
    refreshed = [e[1:] for e in spy.log if e[0] == "refresh"]
    checked = [e[1:] for e in spy.log if e[0] == "check"]
    assert sorted(refreshed) == sorted(checked) == [("t1", "f1"), ("t1", "f2"), ("t2", "f1")]
    for pair in refreshed:  # o alerta de um talhão só roda depois do snapshot dele
        assert spy.log.index(("refresh", *pair)) < spy.log.index(("check", *pair))
    assert [e for e in spy.log if e[0] == "status"] == [("status", i, "processed") for i in ids]
    first_status = next(n for n, e in enumerate(spy.log) if e[0] == "status")
    assert all(e[0] in ("refresh", "check") for e in spy.log[1:first_status])


def test_ca4_missing_id_changes_nothing():
    spy, raw, ids = collection(3)

    with pytest.raises(LookupError):
        process_weather([*ids[:2], uuid4(), ids[2]], raw, spy, spy, spy.check_alert)

    assert spy.log == []


def test_ca4_invalid_hour_changes_nothing_even_if_it_comes_last():
    spy, raw, ids = collection(3)
    bad = raw.add("t1", "f1", {**WEATHER_PAYLOAD, "hourly_units": {}})

    with pytest.raises(ValueError, match="unidade"):
        process_weather([*ids, bad], raw, spy, spy, spy.check_alert)

    assert spy.log == []


def test_ca5_same_collection_twice_ends_in_the_same_core_and_processed_raw():
    raw, core, snapshot = FakeRaw(*[hour_payload(h) for h in range(4)]), FakeCore(), FakeSnapshot()
    ids = list(raw.rows)

    process_weather(ids, raw, core, snapshot, snapshot.check_alert)
    first = dict(core.items)
    process_weather(ids, raw, core, snapshot, snapshot.check_alert)

    assert core.items == first and list(core.items) == ids
    assert raw.status == dict.fromkeys(ids, "processed")


def test_ca3_statuses_written_and_returned_are_raw_status_members():
    raw, core, snapshot = FakeRaw(WEATHER_PAYLOAD), FakeCore(), FakeSnapshot()
    weather_id = only_id(raw)
    returned = process_weather([weather_id], raw, core, snapshot, snapshot.check_alert)

    ops = FakeRaw({"type": "pulverizacao_concluida"}, {"type": "colheita"})
    ok_id, bad_id = ops.rows
    done = process_field_operation(ok_id, ops, core, snapshot, FakeFields(), snapshot.check_alert)
    refused = process_field_operation(
        bad_id, ops, core, snapshot, FakeFields(), snapshot.check_alert
    )

    assert (type(returned), type(done), type(refused)) == (RawStatus,) * 3
    assert (returned, done, refused) == (
        RawStatus.PROCESSED,
        RawStatus.PROCESSED,
        RawStatus.REJECTED,
    )
    assert all(type(v) is RawStatus for v in [*raw.status.values(), *ops.status.values()])
    assert ops.status == {ok_id: RawStatus.PROCESSED, bad_id: RawStatus.REJECTED}


def test_ca3_unregistered_field_writes_a_raw_status_member():
    raw, core, snapshot = FakeRaw({"type": "pulverizacao_concluida"}), FakeCore(), FakeSnapshot()
    event_id = only_id(raw)

    status = process_field_operation(
        event_id, raw, core, snapshot, FakeFields(("t1", "outro")), snapshot.check_alert
    )

    assert type(status) is RawStatus and type(raw.status[event_id]) is RawStatus
