"""Contrato coleta do poller → anti-spam via worker: recalcular a janela a cada mensagem não gera alerta falso (ADR-0022, ADR-0028).

Código real dos dois lados: `ingest_weather.ingest` com o repositório real publica na ordem da coleta
(hora crescente) e cada mensagem passa por `process_event.handle` com `handlers_for`, a montagem de produção.
Alerta falso: gravado no meio da coleta com um nível que nem a coleta anterior completa nem a nova completa dão.
"""

import json
import uuid
from datetime import timedelta

import pytest

from agrovigilance.application import check_spraying_alert, ingest_field_event, ingest_weather
from agrovigilance.application.process_event import handle
from agrovigilance.domain.field_event import FieldEvent
from agrovigilance.entrypoints.worker import handlers_for
from agrovigilance.infrastructure.database.core.fields.repository import FieldRepository
from agrovigilance.infrastructure.database.raw.field_events.repository import FieldEventRepository
from agrovigilance.infrastructure.database.raw.open_meteo_events.repository import (
    OpenMeteoEventRepository,
)
from agrovigilance.infrastructure.database.read.field_snapshot.repository import (
    FieldSnapshotRepository,
)
from agrovigilance.infrastructure.open_meteo import client
from tests.fixtures.alerts import NOW, alerts
from tests.fixtures.open_meteo import API_UNITS

pytestmark = pytest.mark.integration

HORIZON = 168  # uma coleta real: 7 dias, uma mensagem por hora
# NOW cai às 20h locais: 6h do dia seguinte é NOW+10h e o guardrail 6h–18h não depende da hora real.
LOCAL_HOUR_OF_NOW = 20
_OFFSET = (LOCAL_HOUR_OF_NOW - NOW.hour + 12) % 24 - 12
TIMEZONE = f"Etc/GMT{-_OFFSET:+d}"  # sinal invertido: Etc/GMT-3 é UTC+3
SCHEDULED = NOW + timedelta(hours=8)  # 4h locais: chuva, bloqueado nas duas coletas
# Café, trator: aplicação 2 h + 6 h sem chuva = 8 h boas seguidas. Fora delas, chuva (ruim).
GOOD_FROM_FIRST = 10  # 6h locais
GOOD_FROM_SECOND = 12  # a chuva empurrada 2 h: 8h locais
GOOD_HOURS = 8


class _Publisher:
    def __init__(self):
        self.messages = []

    def publish(self, message):
        self.messages.append(message)


def _collection(conn, tenant, good_from, fetched_at):
    """Coleta real: mensagens na ordem de publicação, só com horas boas em [good_from, +8 h)."""
    times = [(NOW + timedelta(hours=k)).strftime("%Y-%m-%dT%H:00") for k in range(HORIZON)]
    rain = [0 if good_from <= k < good_from + GOOD_HOURS else 100 for k in range(HORIZON)]
    response = {
        "utc_offset_seconds": 0,
        "hourly_units": {"time": "iso8601", **{n: API_UNITS[n] for n in client.HOURLY}},
        "hourly": {
            "time": times,
            "temperature_2m": [22.0] * HORIZON,
            "relative_humidity_2m": [70.0] * HORIZON,
            "precipitation_probability": rain,
            "wind_speed_10m": [8.0] * HORIZON,
        },
    }
    readings = client.parse_forecast(response, tenant, "f1", fetched_at)
    publisher = _Publisher()
    ingest_weather.ingest(readings, OpenMeteoEventRepository(conn), publisher)
    if len(publisher.messages) != HORIZON:  # erro de montagem, não pode contar como xfail
        raise RuntimeError(f"coleta publicou {len(publisher.messages)} de {HORIZON} horas")
    return [json.dumps(m) for m in publisher.messages]


def _schedule(conn, tenant):
    body = {
        "tenant_id": tenant,
        "field_id": "f1",
        "type": "pulverizacao_agendada",
        "scheduled_for": SCHEDULED.isoformat(),
        "equipment": "trator",
        "occurred_at": (NOW - timedelta(hours=1)).isoformat(),
        "source_event_id": uuid.uuid4().hex,
    }
    publisher = _Publisher()
    ingest_field_event.ingest(
        FieldEvent.model_validate(body), body, FieldEventRepository(conn), publisher
    )
    return [json.dumps(m) for m in publisher.messages]


def _process(conn, bodies):
    handlers = handlers_for(conn)
    for body in bodies:
        handle(body, handlers)


def _evaluation(conn, tenant):
    """`evaluate()` no snapshot completo que está em read.field_snapshot agora: nível e sugestão."""
    assessment = check_spraying_alert.evaluate(
        tenant,
        "f1",
        snapshots=FieldSnapshotRepository(conn),
        fields=FieldRepository(conn),
        now=NOW,
    )
    return assessment.level.value, assessment.suggested_start


def _levels(conn):
    return [level for level, *_ in alerts(conn)]


def _first_collection_done(conn, tenant):
    """Coleta 1 completa sem agendamento (nada a avaliar) e depois o agendamento: alerta `postpone`."""
    conn.execute("UPDATE core.farms SET timezone = %s", (TIMEZONE,))
    _process(conn, _collection(conn, tenant, GOOD_FROM_FIRST, NOW - timedelta(hours=2)))
    _process(conn, _schedule(conn, tenant))


def _second_collection(conn, tenant):
    return _collection(conn, tenant, GOOD_FROM_SECOND, NOW - timedelta(hours=1))


def _failure(conn):
    return f"alertas gravados (nível, sugestão, criado em): {alerts(conn)}"


def test_ca1_new_collection_over_previous_complete_snapshots_both_postpone(conn, tenant):
    _first_collection_done(conn, tenant)
    assert _levels(conn) == ["postpone"]
    assert _evaluation(conn, tenant) == ("postpone", NOW + timedelta(hours=GOOD_FROM_FIRST))

    _process(conn, _second_collection(conn, tenant))

    # A sugestão andou: a coleta 2 entrou de fato (e não foi deduplicada).
    assert _evaluation(conn, tenant) == ("postpone", NOW + timedelta(hours=GOOD_FROM_SECOND))


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="Fase 3.5 item 9: o snapshot misturado no meio da coleta grava alerta falso (no_window)",
)
def test_ca2_processing_new_collection_message_by_message_records_no_false_alert(conn, tenant):
    _first_collection_done(conn, tenant)

    _process(conn, _second_collection(conn, tenant))

    assert _levels(conn) == ["postpone"], _failure(conn)


def test_ca3_first_collection_over_registered_schedule_complete_snapshot_is_postpone(conn, tenant):
    conn.execute("UPDATE core.farms SET timezone = %s", (TIMEZONE,))
    _process(conn, _schedule(conn, tenant))

    _process(conn, _collection(conn, tenant, GOOD_FROM_FIRST, NOW - timedelta(hours=2)))

    assert _evaluation(conn, tenant) == ("postpone", NOW + timedelta(hours=GOOD_FROM_FIRST))


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="Fase 3.5 item 9: com só parte das horas gravadas a busca de janela falha e grava no_window",
)
def test_ca4_processing_first_collection_message_by_message_records_only_postpone(conn, tenant):
    conn.execute("UPDATE core.farms SET timezone = %s", (TIMEZONE,))
    _process(conn, _schedule(conn, tenant))

    _process(conn, _collection(conn, tenant, GOOD_FROM_FIRST, NOW - timedelta(hours=2)))

    assert _levels(conn) == ["postpone"], _failure(conn)
