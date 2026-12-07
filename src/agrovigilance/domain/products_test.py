import pytest

from agrovigilance.domain.products import find


@pytest.mark.parametrize("text", ["Priori Xtra", "priori xtra", "PRIORI-XTRA", "priori_xtra"])
def test_finds_by_name_or_id_ignoring_case_and_separators(text):
    assert find(text).id == "priori_xtra"


def test_finds_ignoring_accents():
    assert find("Ópera").id == "opera"


def test_unknown_product_is_none():
    assert find("Clopam") is None
    assert find("") is None
