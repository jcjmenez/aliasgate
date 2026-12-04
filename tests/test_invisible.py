import itertools
import re
import unicodedata

import pytest
from hypothesis import given
from hypothesis import strategies as st

from aliasgate.invisible import ANY_INVISIBLE, RANGES, holds_invisible, visible

_TABLE = {code for first, last in RANGES for code in range(first, last + 1)}

# The format characters that are not default ignorable: the prepended concatenation marks, the
# interlinear annotation characters and the Egyptian hieroglyph format controls.
_VISIBLE_FORMAT = {
    *range(0x0600, 0x0606), 0x06DD, 0x070F, 0x0890, 0x0891, 0x08E2, 0x110BD, 0x110CD,
    *range(0xFFF9, 0xFFFC), *range(0x13430, 0x13440),
}  # fmt: skip
# The other default ignorable characters that Unicode assigns: Other_Default_Ignorable_Code_Point.
_OTHER_ASSIGNED = {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x3164, 0xFFA0}

# The characters of the reproduction in the slice file.
REPRODUCED = [
    "\u00ad", "\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u200e", "\u200f", "\u2066",
    "\u202c", "\u180e", "\u034f", "\u2062", "\ufe0f", "\u3164",
]  # fmt: skip


def test_the_ranges_are_sorted_disjoint_not_adjacent_and_hold_4174_code_points() -> None:
    assert all(first <= last for first, last in RANGES)
    assert all(previous[1] + 1 < current[0] for previous, current in itertools.pairwise(RANGES))
    assert len(_TABLE) == 4174


def test_every_format_character_but_the_visible_ones_is_in_the_table() -> None:
    format_characters = {
        code for code in range(0x110000) if unicodedata.category(chr(code)) == "Cf"
    }
    assert format_characters - _TABLE == _VISIBLE_FORMAT
    assert not _VISIBLE_FORMAT & _TABLE


def test_every_other_character_of_the_table_is_unassigned_a_variation_selector_or_listed() -> None:
    for code in _TABLE:
        character = chr(code)
        category = unicodedata.category(character)
        if category in ("Cf", "Cn"):
            continue
        assert "VARIATION SELECTOR" in unicodedata.name(character) or code in _OTHER_ASSIGNED, (
            f"U+{code:04X}"
        )


@pytest.mark.parametrize("character", [*REPRODUCED, "\U000e0041", "\U000e01ef"])
def test_visible_removes_each_invisible_character(character: str) -> None:
    text = f"Ló{character}pez"
    assert visible(text) == "López"
    assert holds_invisible(text)


@pytest.mark.parametrize(
    "text", ["-", " ", "\u00a0", "\u2009", "López", "0123", "\u0600", "\ufff9", ""]
)
def test_visible_keeps_every_other_character(text: str) -> None:
    assert visible(text) == text
    assert not holds_invisible(text)


@pytest.mark.parametrize(("first", "last"), RANGES)
def test_the_class_matches_each_range_and_not_the_code_points_around_it(
    first: int, last: int
) -> None:
    pattern = re.compile(ANY_INVISIBLE)
    assert pattern.fullmatch(chr(first))
    assert pattern.fullmatch(chr(last))
    assert not pattern.fullmatch(chr(first - 1))
    assert last == 0xE0FFF or not pattern.fullmatch(chr(last + 1))


_INVISIBLE_CHARACTERS = st.sampled_from(sorted(_TABLE)).map(chr)
_ANY_TEXT = st.text(st.one_of(st.characters(codec="utf-8"), _INVISIBLE_CHARACTERS))


@given(_ANY_TEXT)
def test_visible_drops_exactly_the_code_points_of_the_table(text: str) -> None:
    expected = "".join(character for character in text if ord(character) not in _TABLE)
    assert visible(text) == expected
    assert holds_invisible(text) == (expected != text)
