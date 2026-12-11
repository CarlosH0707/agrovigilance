import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from agrovigilance.application.check_spraying_alert import check, evaluate
from agrovigilance.domain.alert_policy import LastAlert
from agrovigilance.domain.field import Field
from agrovigilance.domain.field_operation import Equipment
from agrovigilance.domain.products import ProductClass
from agrovigilance.domain.spraying_window import HourForecast, Level, SprayingSnapshot

NOW = datetime(2026, 11, 27, 9, tzinfo=UTC)  # 6h no ES
SCHEDULED = NOW + timedelta(hours=4)  # 10h no ES
HOT = 33  # acima do teto de temperatura do café
FIELD = Field(
    producer_id="p1",
    field_id="f1",
    name="Café",
    crop="cafe",
    area_ha=36,
    latitude=-18.7,
    longitude=-40.4,
    region="ES",
    timezone=ZoneInfo("America/Sao_Paulo"),
    temperature_tolerable_max_c=None,
)


def forecast(*, temperature=25.0, humidity=70, wind=8, hot_hours=None, rain_hour=None):
    good = HourForecast(NOW, temperature, humidity, 0, wind)  # 8 km/h a 10 m ≈ 6 km/h a 2 m
    hours = [replace(good, target_hour=NOW + timedelta(hours=h)) for h in range(72)]
    for h in hot_hours or ():
        hours[h] = replace(hours[h], temperature_c=HOT)
    if rain_hour is not None:
        hours[rain_hour] = replace(hours[rain_hour], precipitation_probability_pct=90)
    return hours


def snapshot(
    *,
    temperature=25.0,
    scheduled_for=SCHEDULED,
    equipment=Equipment.TRACTOR,
    product=None,
    humidity=70,
    wind=8,
    hot_hours=None,
    product_class=None,
    rain_hour=None,
):
    hours = forecast(
        temperature=temperature,
        humidity=humidity,
        wind=wind,
        hot_hours=hot_hours,
        rain_hour=rain_hour,
    )
    return SprayingSnapshot(hours, scheduled_for, product, product_class, equipment)


class FakeSnapshots:
    def __init__(self, snap):
        self.snap = snap

    def get(self, tenant_id, field_id):
        return self.snap


class FakeFields:
    def __init__(self, field=FIELD):
        self.field = field

    def get(self, tenant_id, field_id):
        return self.field


class FakeAlerts:
    def __init__(self):
        self.recorded = []  # (assessment, created_at)
        self.stored = []  # o que valia no snapshot de cada alerta gravado (CA11)

    def record_if(self, tenant_id, field_id, assessment, now, decide, **snapshot):
        same = [(a, t) for a, t in self.recorded if a.scheduled_for == assessment.scheduled_for]
        last = LastAlert(same[-1][0].level, same[-1][1]) if same else None
        if not decide(last):
            return False
        self.recorded.append((assessment, now))
        self.stored.append(snapshot)
        return True


def run(snap, alerts, field=FIELD, now=NOW):
    return check("p1", "f1", FakeSnapshots(snap), FakeFields(field), alerts, lambda: now)


def test_records_the_first_alert_and_not_the_repetition():
    alerts = FakeAlerts()
    assert run(snapshot(), alerts).level is Level.OK
    assert run(snapshot(), alerts) is None  # reentrega ou nova coleta igual
    assert len(alerts.recorded) == 1


def test_records_again_when_it_gets_worse():
    alerts = FakeAlerts()
    run(snapshot(), alerts)
    worse = run(snapshot(temperature=HOT), alerts, now=NOW + timedelta(minutes=30))
    assert worse.level in (Level.POSTPONE, Level.NO_WINDOW)
    assert len(alerts.recorded) == 2


def test_producer_tolerance_from_the_registry_reaches_the_rule():
    tolerant = replace(FIELD, temperature_tolerable_max_c=35)
    assert run(snapshot(temperature=HOT), FakeAlerts(), field=tolerant).level is Level.ATTENTION


def test_nothing_without_an_open_schedule_a_field_or_a_crop_profile():
    alerts = FakeAlerts()
    assert run(snapshot(scheduled_for=None), alerts) is None
    assert check("p1", "f1", FakeSnapshots(None), FakeFields(), alerts, lambda: NOW) is None
    assert run(snapshot(), alerts, field=None) is None
    assert run(snapshot(), alerts, field=replace(FIELD, crop="milho")) is None
    assert alerts.recorded == []


def test_schedule_beyond_the_eve_waits():
    alerts = FakeAlerts()
    assert run(snapshot(scheduled_for=NOW + timedelta(hours=30)), alerts) is None
    assert alerts.recorded == []


def test_guardrail_uses_the_field_timezone_in_the_use_case():
    # Calor só nas horas agendadas (10h e 11h no ES): a sugestão é o início do dia, 6h no ES.
    result = run(snapshot(hot_hours=(4, 5)), FakeAlerts())
    assert result.level is Level.POSTPONE
    assert result.suggested_start == NOW


def test_equipment_reaches_the_profile():
    # 2 km/h a 10 m ≈ 1,5 km/h a 2 m: abaixo do mínimo, exceto no trator.
    weak = {"wind": 2}
    assert run(snapshot(equipment=None, **weak), FakeAlerts()).level is Level.NO_WINDOW
    assert run(snapshot(equipment=Equipment.TRACTOR, **weak), FakeAlerts()).level is Level.OK


def test_product_reaches_the_profile():
    # Umidade de 58%: boa por padrão, abaixo dos 60% ideais do Opera.
    assert run(snapshot(humidity=58), FakeAlerts()).level is Level.OK
    assert run(snapshot(humidity=58, product="opera"), FakeAlerts()).level is Level.NO_WINDOW


def test_product_class_reaches_the_profile():
    # Chuva 5 h depois do fim da aplicação: bloqueia no perfil base; herbicida só exige 2 h secas.
    assert run(snapshot(rain_hour=9), FakeAlerts()).level is Level.POSTPONE
    herbicide = snapshot(rain_hour=9, product_class=ProductClass.HERBICIDE)
    assert run(herbicide, FakeAlerts()).level is Level.ATTENTION


def evaluated(snap, field=FIELD, now=NOW):
    return evaluate("p1", "f1", FakeSnapshots(snap), FakeFields(field), now)


SCENARIOS = [
    snapshot(),
    snapshot(temperature=HOT),
    snapshot(hot_hours=(4, 5)),
    snapshot(wind=2, equipment=None),
    snapshot(humidity=58, product="opera"),
    snapshot(rain_hour=9),
    snapshot(rain_hour=9, product_class=ProductClass.HERBICIDE),
]


@pytest.mark.parametrize("snap", SCENARIOS)
def test_ca8_check_records_exactly_what_evaluate_returns(snap):
    alerts = FakeAlerts()

    result = run(snap, alerts)

    assert result == evaluated(snap)
    assert alerts.recorded == [(evaluated(snap), NOW)]


def test_ca8_evaluate_ignores_anti_spam_and_is_repeatable():
    snap = snapshot(temperature=HOT)
    alerts = FakeAlerts()
    run(snap, alerts)

    assert run(snap, alerts) is None  # anti-spam segura a repetição
    assert evaluated(snap) == evaluated(snap) is not None  # a avaliação em si não


def test_ca8_evaluate_is_none_without_schedule_field_profile_or_coverage():
    assert evaluated(snapshot(scheduled_for=None)) is None
    assert evaluate("p1", "f1", FakeSnapshots(None), FakeFields(), NOW) is None
    assert evaluated(snapshot(), field=None) is None
    assert evaluated(snapshot(), field=replace(FIELD, crop="milho")) is None
    # a espera da véspera é do anti-spam (check), não da avaliação
    assert evaluated(snapshot(scheduled_for=NOW + timedelta(hours=30))) is not None


def test_ca9_crop_without_profile_gives_nothing_even_with_a_producer_tolerance():
    alerts = FakeAlerts()
    field = replace(FIELD, crop="milho", temperature_tolerable_max_c=35)

    assert evaluate("p1", "f1", FakeSnapshots(snapshot()), FakeFields(field), NOW) is None
    assert run(snapshot(), alerts, field=field) is None  # não levanta: a mensagem é processada
    assert alerts.recorded == []


def test_ca15_crop_without_profile_logs_a_warning_with_tenant_field_and_crop(caplog):
    field = replace(FIELD, crop="milho")

    with caplog.at_level(logging.WARNING):
        result = evaluate("p1", "f1", FakeSnapshots(snapshot()), FakeFields(field), NOW)

    assert result is None
    [record] = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert all(value in record.getMessage() for value in ("p1", "f1", "milho"))


def test_ca15_known_crop_logs_no_warning(caplog):
    with caplog.at_level(logging.WARNING):
        assert evaluate("p1", "f1", FakeSnapshots(snapshot()), FakeFields(), NOW) is not None
    assert caplog.records == []


def test_ca15_no_warning_without_a_schedule_or_a_field(caplog):
    with caplog.at_level(logging.WARNING):
        assert (
            evaluate("p1", "f1", FakeSnapshots(snapshot(scheduled_for=None)), FakeFields(), NOW)
            is None
        )
        assert evaluate("p1", "f1", FakeSnapshots(snapshot()), FakeFields(None), NOW) is None
    assert caplog.records == []


def test_ca11_alert_is_recorded_with_the_product_and_equipment_of_the_decision_snapshot():
    alerts = FakeAlerts()
    snap = snapshot(
        equipment=Equipment.DRONE, product="Opera", product_class=ProductClass.FUNGICIDE
    )

    run(snap, alerts)

    assert alerts.stored == [
        {
            "product": "Opera",
            "product_class": ProductClass.FUNGICIDE,
            "equipment": Equipment.DRONE,
        }
    ]


def test_ca11_snapshot_without_product_or_equipment_records_them_empty():
    alerts = FakeAlerts()

    run(snapshot(equipment=None, product=None, product_class=None), alerts)

    assert alerts.stored == [{"product": None, "product_class": None, "equipment": None}]
