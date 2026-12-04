import re
import sys
import unicodedata

import pytest
from hypothesis import given
from hypothesis import strategies as st

from aliasgate.dashes import ANY_HYPHEN, DASHES, HYPHENS, hyphen_minus

ALL = HYPHENS + DASHES


def test_the_hyphens_and_dashes_are_the_pd_category_but_the_hyphen_minus_plus_the_minus_sign() -> (
    None
):
    expected = {
        chr(code)
        for code in range(sys.maxunicode + 1)
        if unicodedata.category(chr(code)) == "Pd" and code != 0x2D
    } | {"\u2212"}
    assert set(ALL) == expected
    assert len(ALL) == len(set(ALL)) == 26
    assert not set(HYPHENS) & set(DASHES)


def test_a_hyphen_is_named_hyphen_or_is_the_hebrew_maqaf_and_a_dash_is_not() -> None:
    assert all("HYPHEN" in unicodedata.name(char) for char in HYPHENS if char != "\u05be")
    assert unicodedata.name("\u05be") == "HEBREW PUNCTUATION MAQAF"
    assert "\u05be" in HYPHENS
    assert not any("HYPHEN" in unicodedata.name(char) for char in DASHES)


def test_both_tables_are_in_code_point_order() -> None:
    assert list(HYPHENS) == sorted(HYPHENS)
    assert list(DASHES) == sorted(DASHES)


@pytest.mark.parametrize("char", ALL, ids=[f"U+{ord(c):04X}" for c in ALL])
def test_hyphen_minus_turns_each_hyphen_and_dash_into_the_hyphen_minus(char: str) -> None:
    assert hyphen_minus(f"078{char}05{char}1120") == "078-05-1120"


def test_hyphen_minus_leaves_the_hyphen_minus_the_soft_hyphen_and_other_characters() -> None:
    text = "a-b\u00adc_d~e fé"
    assert hyphen_minus(text) == text


@pytest.mark.parametrize("char", "-" + ALL, ids=[f"U+{ord(c):04X}" for c in "-" + ALL])
def test_the_character_class_matches_the_hyphen_minus_and_every_hyphen_and_dash(char: str) -> None:
    assert re.fullmatch(ANY_HYPHEN, char) is not None


@pytest.mark.parametrize("char", ["\u00ad", "_", " ", "~", "a", "\\", "]"])
def test_the_character_class_matches_nothing_else(char: str) -> None:
    assert re.fullmatch(ANY_HYPHEN, char) is None


@given(st.text(alphabet=st.sampled_from("ab1 -_\u00ad" + ALL)))
def test_hyphen_minus_keeps_the_length_and_changes_exactly_the_hyphens_and_dashes(
    text: str,
) -> None:
    result = hyphen_minus(text)
    assert len(result) == len(text)
    for before, after in zip(text, result, strict=True):
        assert after == ("-" if before in ALL else before)
