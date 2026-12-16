"""Texto do alerta por template (CA10, ADR-0020): só o que está gravado, nada de LLM."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from agrovigilance.domain.alert_delivery import Alert
from agrovigilance.domain.alert_text import render as render_message
from agrovigilance.domain.field_operation import Equipment
from agrovigilance.domain.products import ProductClass
from agrovigilance.domain.spraying_profile import Bound, BoundKind, Severity
from agrovigilance.domain.spraying_window import Level, Violation

SP = ZoneInfo("America/Sao_Paulo")  # UTC-3
# 09:30 em São Paulo do dia 15/12; em Kiritimati (UTC+14) seria 02:30 do dia 16.
SCHEDULED = datetime(2026, 12, 15, 12, 30, tzinfo=UTC)
SUGGESTED = datetime(2026, 12, 15, 17, 0, tzinfo=UTC)  # 14:00 em São Paulo
WIND = Bound(BoundKind.MAX, 10, 12, reason="deriva do produto", source="Antuniassi 2014")


def render(alert):
    return render_message(alert).text()


def alert(level=Level.OK, **kw):
    base = {
        "id": "a1",
        "tenant_id": "t1",
        "field_id": "f1",
        "field_name": "Talhão Grota Funda",
        "timezone": SP,
        "scheduled_for": SCHEDULED,
        "level": level,
        "created_at": SCHEDULED - timedelta(hours=20),
        "suggested_start": SUGGESTED if level is Level.POSTPONE else None,
        "product": "Opera",
        "product_class": ProductClass.FUNGICIDE,
        "equipment": Equipment.TRACTOR,
        "violations": (),
    }
    return Alert(**{**base, **kw})


def text(*args, **kw):
    return render(alert(*args, **kw)).lower()


def test_ca10_names_the_field_and_the_schedule_in_the_farm_timezone():
    out = render(alert(Level.ATTENTION))
    assert "Talhão Grota Funda" in out
    assert "15/12" in out and "09:30" in out
    assert "02:30" not in out and "16/12" not in out  # nada no fuso do servidor
    assert "12:30" not in out  # nem em UTC


def test_ca10_every_level_has_its_own_message():
    outs = {level: render(alert(level)) for level in Level}
    assert len(set(outs.values())) == len(Level)


def test_ca10_postpone_gives_the_suggested_time_in_the_farm_timezone():
    out = render(alert(Level.POSTPONE))
    assert "14:00" in out
    assert "07:00" not in out  # o mesmo instante no fuso do servidor (Kiritimati)


def test_ca10_no_window_says_there_is_no_good_window_and_to_ask_the_agronomist():
    out = text(Level.NO_WINDOW)
    assert "não há janela boa no horizonte" in out
    assert "agrônomo" in out


def test_ca10_other_levels_do_not_tell_to_ask_the_agronomist_about_the_window():
    for level in (Level.OK, Level.ATTENTION, Level.POSTPONE):
        assert "não há janela boa" not in text(level)


def test_ca10_each_violation_shows_condition_value_limit_reason_and_source_as_recorded():
    # O valor está DENTRO do limite: se o texto recalculasse, não listaria. Ele lista o gravado.
    stored = Violation(SCHEDULED, "wind_max_kmh", 3.7, WIND, Severity.BLOCKING)
    rain = Violation(
        SCHEDULED + timedelta(hours=1),
        "rain_same_day",
        80.0,
        Bound(BoundKind.MAX, 30, None, reason="lava o produto", source="Bula Opera"),
        Severity.TOLERABLE,
    )

    out = render(alert(Level.ATTENTION, violations=(stored, rain)))

    for piece in ("wind_max_kmh", "3.7", "deriva do produto", "Antuniassi 2014"):
        assert piece in out
    for piece in ("rain_same_day", "80", "lava o produto", "Bula Opera"):
        assert piece in out
    # "10" e "30" casam com horários do texto: o limite só vale com a frase inteira.
    assert "limite max 10 (tolerável 12)" in out
    assert "limite max 30." in out


def test_ca10_no_violation_no_violation_lines():
    out = render(alert(Level.OK))
    assert "Antuniassi" not in out and "deriva" not in out


@pytest.mark.parametrize("level", list(Level))
def test_ca10_empty_equipment_asks_which_one_will_be_used(level):
    out = text(level, equipment=None)
    assert "equipamento" in out
    assert "trator" in out and "drone" in out and "costal" in out


def test_ca10_known_equipment_does_not_ask():
    out = text(Level.OK, equipment=Equipment.TRACTOR)
    assert "qual equipamento" not in out


def test_ca10_product_outside_the_catalog_warns_there_is_no_label_registered():
    assert "produto sem bula cadastrada" in text(Level.OK, product="Veneno X", product_class=None)
    assert "produto sem bula cadastrada" in text(
        Level.OK, product="Veneno X", product_class=ProductClass.INSECTICIDE
    )


@pytest.mark.parametrize("product", ["Opera", "opera", "Priori Xtra", "priori_xtra"])
def test_ca10_catalog_product_has_no_label_warning(product):
    assert "produto sem bula cadastrada" not in text(Level.OK, product=product)


def test_ca10_drone_with_catalog_product_warns_the_label_has_no_drone_recommendation():
    out = text(Level.OK, equipment=Equipment.DRONE, product="Opera")
    assert "bula não traz recomendação de drone" in out
    assert "café" in out
    assert "agrônomo" in out


def test_ca10_drone_warning_only_for_drone_with_catalog_product():
    marker = "bula não traz recomendação de drone"
    assert marker not in text(Level.OK, equipment=Equipment.TRACTOR, product="Opera")
    assert marker not in text(Level.OK, equipment=Equipment.BACKPACK, product="Opera")
    assert marker not in text(Level.OK, equipment=Equipment.DRONE, product="Veneno X")
    assert "produto sem bula cadastrada" in text(
        Level.OK, equipment=Equipment.DRONE, product="Veneno X"
    )


def test_ca11_text_uses_what_the_alert_recorded():
    a = alert(Level.OK, product="Veneno X", product_class=None, equipment=Equipment.DRONE)
    assert render(a) == render(replace(a))  # mesma entrada, mesmo texto (sem relógio, sem sorte)
    assert "produto sem bula cadastrada" in render(a).lower()


def test_ca10_render_is_deterministic():
    a = alert(
        Level.POSTPONE,
        violations=(Violation(SCHEDULED, "wind_max_kmh", 14.2, WIND, Severity.BLOCKING),),
    )
    assert render(a) == render(a)


def test_ca10_ok_and_attention_say_what_their_level_means():
    assert "condições boas" in text(Level.OK)
    assert "atenção" in text(Level.ATTENTION) and "toleráveis" in text(Level.ATTENTION)
    assert "recomendo adiar" in text(Level.POSTPONE)


# --- whatsapp-channel: render devolve AlertMessage; .text() é o texto de hoje, byte a byte (CA2) ---


def test_ca2_message_text_is_byte_identical_to_the_pre_channel_text():
    assert render_message(alert(Level.OK)).text() == (
        "Talhão Talhão Grota Funda: pulverização agendada para 15/12 às 09:30.\n"
        "Condições boas para aplicar."
    )
    assert render_message(alert(Level.POSTPONE, equipment=None, product="Xyz")).text() == (
        "Talhão Talhão Grota Funda: pulverização agendada para 15/12 às 09:30.\n"
        "Recomendo adiar. Horário sugerido: 15/12 às 14:00.\n"
        "Qual equipamento vai ser usado: trator, drone ou costal?\n"
        "Produto sem bula cadastrada: Xyz."
    )
    violation = Violation(SCHEDULED, "wind_max_kmh", 14.2, WIND, Severity.BLOCKING)
    assert render_message(alert(Level.POSTPONE, violations=(violation,))).text() == (
        "Talhão Talhão Grota Funda: pulverização agendada para 15/12 às 09:30.\n"
        "Recomendo adiar. Horário sugerido: 15/12 às 14:00.\n"
        "- wind_max_kmh em 15/12 às 09:30: valor 14.2, limite max 10 (tolerável 12). "
        "Motivo: deriva do produto. Fonte: Antuniassi 2014."
    )


def test_ca1_message_carries_field_when_recommendation_and_details_for_the_channel():
    violation = Violation(SCHEDULED, "wind_max_kmh", 14.2, WIND, Severity.BLOCKING)
    message = render_message(alert(Level.POSTPONE, violations=(violation,)))

    assert message.field_name == "Talhão Grota Funda"
    assert "15/12" in message.when and "09:30" in message.when  # fuso da fazenda
    assert message.recommendation.strip() != ""
    assert isinstance(message.details, tuple)
    assert any("wind_max_kmh" in d for d in message.details)


def test_ca1_message_is_frozen():
    message = render_message(alert(Level.OK))
    from agrovigilance.domain.alert_text import AlertMessage

    assert isinstance(message, AlertMessage)
    with pytest.raises(AttributeError):
        message.field_name = "outro"  # type: ignore[misc]


def test_mut3_attention_no_window_and_drone_text_are_byte_identical_to_main():
    head = "Talhão Talhão Grota Funda: pulverização agendada para 15/12 às 09:30.\n"
    assert render(alert(Level.ATTENTION)) == head + (
        "Atenção: há condições fora do ideal, mas ainda toleráveis."
    )
    assert render(alert(Level.NO_WINDOW)) == head + (
        "Não há janela boa no horizonte da previsão. Decida com o agrônomo."
    )
    assert render(alert(Level.OK, product="Opera", equipment=Equipment.DRONE)) == head + (
        "Condições boas para aplicar.\n"
        "Atenção: a bula não traz recomendação de drone em café; confirme com o agrônomo."
    )
