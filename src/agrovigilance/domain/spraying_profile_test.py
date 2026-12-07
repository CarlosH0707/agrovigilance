from dataclasses import fields, replace
from itertools import pairwise

import pytest

from agrovigilance.domain.field_operation import Equipment
from agrovigilance.domain.products import CATALOG, ProductClass
from agrovigilance.domain.spraying_profile import (
    ADJUSTMENTS,
    COFFEE,
    ApplicationContext,
    Bound,
    BoundKind,
    ProfileAdjustment,
    Severity,
    UnknownCrop,
    producer_temperature,
    resolve_profile,
)


def bound(kind, ideal, tolerable=None):
    return Bound(kind, ideal, tolerable, reason="r", source="s")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (30, Severity.OK),
        (31, Severity.TOLERABLE),
        (34, Severity.TOLERABLE),
        (34.1, Severity.BLOCKING),
    ],
)
def test_max_bound_is_inclusive(value, expected):
    assert bound(BoundKind.MAX, 30, 34).check(value) is expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (55, Severity.OK),
        (52, Severity.TOLERABLE),
        (50, Severity.TOLERABLE),
        (49, Severity.BLOCKING),
    ],
)
def test_min_bound_is_inclusive(value, expected):
    assert bound(BoundKind.MIN, 55, 50).check(value) is expected


def test_bound_without_tolerance_blocks_right_after_ideal():
    assert bound(BoundKind.MAX, 10).check(10.1) is Severity.BLOCKING


@pytest.mark.parametrize(
    ("kind", "ideal", "tolerable"), [(BoundKind.MAX, 30, 28), (BoundKind.MIN, 55, 60)]
)
def test_tolerance_must_be_looser_than_ideal(kind, ideal, tolerable):
    with pytest.raises(ValueError):
        bound(kind, ideal, tolerable)


def test_coffee_without_adjustments_is_the_base_profile():
    assert resolve_profile(ApplicationContext(crop="cafe", region="ES")) is COFFEE


def test_unknown_crop_fails_loudly():
    with pytest.raises(ValueError, match="soja"):
        resolve_profile(ApplicationContext(crop="soja"))


def test_matching_adjustments_apply_from_least_to_most_specific():
    hot = bound(BoundKind.MAX, 30, 34)
    hotter = bound(BoundKind.MAX, 30, 35)
    humid = bound(BoundKind.MIN, 65)
    adjustments = (
        # Mais específico primeiro na lista: a ordem final vem do tamanho do match.
        ProfileAdjustment({"region": "ES", "equipment": "trator"}, {"temperature_max_c": hotter}),
        ProfileAdjustment({"region": "ES"}, {"temperature_max_c": hot}),
        ProfileAdjustment({"product_class": "biologico"}, {"humidity_min_pct": humid}),
        ProfileAdjustment({"region": "MG"}, {"application_hours": 9}),
    )
    context = ApplicationContext(
        crop="cafe", region="ES", product_class="biologico", equipment="trator"
    )

    profile = resolve_profile(context, adjustments=adjustments)

    assert profile.temperature_max_c is hotter
    assert profile.humidity_min_pct is humid
    assert profile.application_hours == COFFEE.application_hours
    assert profile.wind_max_kmh is COFFEE.wind_max_kmh


def test_adjustment_that_does_not_match_changes_nothing():
    adjustments = (ProfileAdjustment({"region": "ES"}, {"application_hours": 9}),)
    assert resolve_profile(ApplicationContext(crop="cafe"), adjustments=adjustments) is COFFEE


@pytest.mark.parametrize(
    ("match", "changes"),
    [
        ({"regiao": "ES"}, {}),  # campo de contexto com erro de digitação
        ({}, {"application_hours": 3}),  # match vazio valeria para tudo
        ({"crop": "cafe"}, {}),  # cultura escolhe o perfil base, não um ajuste
        ({"region": "ES"}, {"temperatura": 1}),  # campo de perfil inexistente
    ],
)
def test_invalid_adjustment_is_rejected(match, changes):
    with pytest.raises(ValueError):
        ProfileAdjustment(match, changes)


def test_product_beats_product_class_on_a_tie():
    # Mesmo tamanho de match: o campo mais específico vence, seja qual for a ordem na lista.
    adjustments = (
        ProfileAdjustment({"product": "opera"}, {"rainfree_hours_after": 4}),
        ProfileAdjustment({"product_class": "herbicida"}, {"rainfree_hours_after": 2}),
    )
    context = ApplicationContext(crop="cafe", product_class="herbicida", product="opera")
    assert resolve_profile(context, adjustments=adjustments).rainfree_hours_after == 4


def test_producer_adjustment_from_outside_combines_with_the_registered_ones():
    # Ajuste do produtor vem do cadastro e entra junto com os do código.
    heat = bound(BoundKind.MAX, 30, 35)
    producer = ProfileAdjustment({"producer": "p1"}, {"temperature_max_c": heat})
    profile = resolve_profile(
        ApplicationContext(crop="cafe", producer="p1", equipment="trator", product="opera"),
        adjustments=(*ADJUSTMENTS, producer),
    )
    assert profile.temperature_max_c is heat
    assert profile.wind_min_kmh is None  # trator: sem mínimo de vento
    assert (profile.temperature_max_c.ideal, profile.temperature_max_c.tolerable) == (30, 35)
    assert profile.humidity_min_pct.ideal == 60  # bula do Opera
    assert profile.rainfree_hours_after == 4  # bula do Opera
    assert profile.wind_max_kmh is COFFEE.wind_max_kmh


def test_biological_needs_humid_air():
    profile = resolve_profile(ApplicationContext(crop="cafe", product_class="biologico"))
    assert profile.humidity_min_pct.ideal == 65
    assert profile.rainfree_hours_after == COFFEE.rainfree_hours_after


def test_backpack_sprayer_turns_calm_into_attention():
    profile = resolve_profile(ApplicationContext(crop="cafe", equipment="costal"))
    assert profile.wind_min_kmh.check(0) is Severity.TOLERABLE


def test_herbicide_label_beats_the_producer_rule_of_thumb():
    herbicide = ApplicationContext(crop="cafe", product_class="herbicida")
    assert resolve_profile(herbicide).rainfree_hours_after == 2
    roundup = replace(herbicide, product="roundup")
    assert resolve_profile(roundup).rainfree_hours_after == 4


def test_every_registered_adjustment_resolves():
    # Pega erro de digitação nos ajustes reais: todo campo trocado precisa existir no perfil.
    for adjustment in ADJUSTMENTS:
        context = ApplicationContext(crop="cafe", **adjustment.match)
        resolve_profile(context)


def test_producer_temperature_widens_the_tolerable_heat():
    adjustment = producer_temperature("cafe", "p1", 35)
    profile = resolve_profile(
        ApplicationContext(crop="cafe", producer="p1"), adjustments=(adjustment,)
    )
    assert (profile.temperature_max_c.ideal, profile.temperature_max_c.tolerable) == (30, 35)
    assert profile.temperature_max_c.reason == COFFEE.temperature_max_c.reason


def test_stricter_producer_temperature_becomes_the_ideal():
    heat = producer_temperature("cafe", "p1", 28).changes["temperature_max_c"]
    assert (heat.ideal, heat.tolerable) == (28, None)


def test_producer_temperature_needs_a_value_and_a_known_crop():
    assert producer_temperature("cafe", "p1", None) is None
    with pytest.raises(UnknownCrop):
        producer_temperature("milho", "p1", 35)


def test_producer_temperature_equal_to_the_ideal_has_no_tolerance():
    heat = producer_temperature("cafe", "p1", 30).changes["temperature_max_c"]
    assert (heat.ideal, heat.tolerable) == (30, None)


@pytest.mark.parametrize(("kind", "ideal"), [(BoundKind.MAX, 30), (BoundKind.MIN, 55)])
def test_tolerance_equal_to_the_ideal_is_rejected(kind, ideal):
    with pytest.raises(ValueError):
        bound(kind, ideal, ideal)


@pytest.mark.parametrize(
    "match",
    [
        {"equipment": "drones"},
        {"equipment": "turboatomizador"},
        {"product_class": "biológico"},
        {"product_class": "biologicos"},
        {"product": "prioriextra"},
        {"product": "Opera"},  # o id é minúsculo; o nome do catálogo não vale aqui
        {"region": "ES", "equipment": "drones"},  # um valor ruim entre válidos
    ],
)
def test_ca1_adjustment_with_a_value_outside_the_closed_list_fails_on_construction(match):
    with pytest.raises(ValueError):
        ProfileAdjustment(match, {"application_hours": 3})


@pytest.mark.parametrize("value", [["drone"], None, 1, {"drone"}])
def test_ca1_non_text_value_in_a_closed_list_field_is_a_value_error(value):
    with pytest.raises(ValueError):
        ProfileAdjustment({"equipment": value}, {"application_hours": 3})


@pytest.mark.parametrize(
    "match",
    [{"equipment": e.value} for e in Equipment]
    + [{"product_class": c.value} for c in ProductClass]
    + [{"product": p} for p in CATALOG]
    + [{"region": "qualquer coisa"}, {"producer": "p-1"}],
)
def test_ca1_values_inside_the_lists_and_free_fields_still_build(match):
    ProfileAdjustment(match, {"application_hours": 3})


def test_ca1_registered_adjustments_and_producer_temperature_still_build():
    assert len(ADJUSTMENTS) > 0  # construídos na importação do módulo
    assert producer_temperature("cafe", "p-1", 35) is not None


def test_ca2_context_accepts_a_product_outside_the_catalog():
    context = ApplicationContext(crop="cafe", product="Clopam")

    assert resolve_profile(context) is COFFEE  # sem bula, perfil base


def test_ca2_enum_context_resolves_the_same_profile_as_the_text_context():
    # Regressão: o contexto agora traz Equipment/ProductClass; o perfil não pode mudar.
    for equipment in Equipment:
        assert resolve_profile(ApplicationContext("cafe", equipment=equipment)) == resolve_profile(
            ApplicationContext("cafe", equipment=str(equipment.value))
        )
        # fatos da main: só o costal mantém um vento mínimo (tolerável até 0)
        wind_min = resolve_profile(ApplicationContext("cafe", equipment=equipment)).wind_min_kmh
        assert (wind_min is None) == (equipment is not Equipment.BACKPACK)
    for product_class in ProductClass:
        assert resolve_profile(
            ApplicationContext("cafe", product_class=product_class)
        ) == resolve_profile(ApplicationContext("cafe", product_class=str(product_class.value)))
    for product_id, product in CATALOG.items():
        assert resolve_profile(
            ApplicationContext("cafe", product=product_id, product_class=product.product_class)
        ) == resolve_profile(
            ApplicationContext(
                "cafe", product=product_id, product_class=str(product.product_class.value)
            )
        )


def test_ca3_application_context_has_no_brand():
    assert "brand" not in {f.name for f in fields(ApplicationContext)}
    with pytest.raises(TypeError):
        ApplicationContext(crop="cafe", brand="marca")


def test_ca3_brand_is_not_a_valid_match_field():
    with pytest.raises(ValueError):
        ProfileAdjustment({"brand": "marca livre"}, {"application_hours": 3})
    with pytest.raises(ValueError):
        ProfileAdjustment({"region": "ES", "brand": "marca livre"}, {"application_hours": 3})


def test_ca3_remaining_fields_keep_their_precedence_on_a_tie():
    # region < producer < equipment < product_class < product, seja qual for a ordem na lista.
    matches = [
        {"region": "ES"},
        {"producer": "p1"},
        {"equipment": "trator"},
        {"product_class": "herbicida"},
        {"product": "opera"},
    ]
    context = ApplicationContext(
        crop="cafe",
        region="ES",
        producer="p1",
        equipment=Equipment.TRACTOR,
        product_class=ProductClass.HERBICIDE,
        product="opera",
    )
    for lower, higher in pairwise(matches):
        pair = (
            ProfileAdjustment(lower, {"application_hours": 1}),
            ProfileAdjustment(higher, {"application_hours": 2}),
        )
        for adjustments in (pair, pair[::-1]):
            assert resolve_profile(context, adjustments=adjustments).application_hours == 2


def test_ca9_unknown_crop_raises_unknown_crop_a_value_error():
    assert issubclass(UnknownCrop, ValueError)
    with pytest.raises(UnknownCrop, match="soja"):
        resolve_profile(ApplicationContext(crop="soja"))


def test_ca9_producer_temperature_just_above_the_ideal_widens_the_tolerable_heat():
    heat = producer_temperature("cafe", "p1", 31).changes["temperature_max_c"]
    assert (heat.ideal, heat.tolerable) == (30, 31)
