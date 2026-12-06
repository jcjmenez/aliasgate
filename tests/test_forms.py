import itertools
import json
import re
import unicodedata
from collections.abc import Callable
from urllib.parse import quote

import pytest
from hypothesis import given
from hypothesis import strategies as st

from aliasgate.forms import ANY_FOLDED, BLOCKS, DIGIT_ZEROS, FOLDS, folded, holds_folded

# Builders of the other forms, from ASCII, so that test sources hold no ambiguous character.

# The zero of each digit form of the reproduction in the slice file.
DIGIT_FORMS = {
    "full-width": 0xFF10,
    "arabic-indic": 0x0660,
    "persian": 0x06F0,
    "devanagari": 0x0966,
    "bengali": 0x09E6,
    "thai": 0x0E50,
    "math-bold": 0x1D7CE,
    "math-monospace": 0x1D7F6,
}
# The first capital, small letter and digit of two mathematical styles.
MATH_BOLD = (0x1D400, 0x1D41A, 0x1D7CE)
MATH_MONOSPACE = (0x1D670, 0x1D68A, 0x1D7F6)
_LIGATURES = (
    ("ffi", chr(0xFB03)),
    ("ffl", chr(0xFB04)),
    ("ff", chr(0xFB00)),
    ("fi", chr(0xFB01)),
    ("fl", chr(0xFB02)),
)


def digits_in(zero: int, text: str) -> str:
    """The text with each ASCII digit written as the digit of the script whose zero is given."""
    return "".join(chr(zero + int(char)) if "0" <= char <= "9" else char for char in text)


def full_width(text: str, *, keep: str = " ") -> str:
    """The text with each printable ASCII character but those in `keep` in its full-width form."""
    return "".join(
        chr(ord(char) + 0xFEE0) if "!" <= char <= "~" and char not in keep else char
        for char in text
    )


def mathematical(text: str, style: tuple[int, int, int]) -> str:
    """The text with each ASCII letter and digit in a mathematical style."""
    upper, lower, digit = style
    out = []
    for char in text:
        if "A" <= char <= "Z":
            out.append(chr(upper + ord(char) - ord("A")))
        elif "a" <= char <= "z":
            out.append(chr(lower + ord(char) - ord("a")))
        elif "0" <= char <= "9":
            out.append(chr(digit + int(char)))
        else:
            out.append(char)
    return "".join(out)


def ligatures(text: str) -> str:
    """The text with `ffi`, `ffl`, `ff`, `fi` and `fl` written as Latin ligatures."""
    for letters, ligature in _LIGATURES:
        text = text.replace(letters, ligature)
    return text


def _one_digit(zero: int) -> Callable[[str, int | None], str]:
    def change(value: str, at: int | None) -> str:
        if at is None:
            return value
        return value[:at] + digits_in(zero, value[at]) + value[at + 1 :]

    return change


def _all_digits(zero: int) -> Callable[[str, int | None], str]:
    return lambda value, _: digits_in(zero, value)


def _punctuation_only(value: str, _: int | None) -> str:
    return "".join(full_width(char) if char in "@.+-()" else char for char in value)


def _as_written(text: str) -> str:
    return text


def _references(text: str) -> str:
    return "<p>" + "".join(f"&#{ord(c)};" if ord(c) > 0xFF00 else c for c in text) + "</p>"


# The ways of the reproduction in the slice file: (id, how a value is written given the index of
# the digit that the ways writing one digit change, how the text holds that). The last three hold
# the text escaped; the others hold it as written.
FORM_WAYS: list[tuple[str, Callable[[str, int | None], str], Callable[[str], str]]] = [
    ("full-width-digits", _all_digits(DIGIT_FORMS["full-width"]), _as_written),
    ("full-width-letters-and-digits", lambda v, _: full_width(v, keep=" @.+-()"), _as_written),
    (
        "full-width-everything",
        lambda v, _: full_width(v, keep="").replace(" ", chr(0x3000)),
        _as_written,
    ),
    ("full-width-punctuation-only", _punctuation_only, _as_written),
    ("one-full-width-digit", _one_digit(DIGIT_FORMS["full-width"]), _as_written),
    ("arabic-indic-digits", _all_digits(DIGIT_FORMS["arabic-indic"]), _as_written),
    ("persian-digits", _all_digits(DIGIT_FORMS["persian"]), _as_written),
    ("devanagari-digits", _all_digits(DIGIT_FORMS["devanagari"]), _as_written),
    ("bengali-digits", _all_digits(DIGIT_FORMS["bengali"]), _as_written),
    ("thai-digits", _all_digits(DIGIT_FORMS["thai"]), _as_written),
    ("one-arabic-indic-digit", _one_digit(DIGIT_FORMS["arabic-indic"]), _as_written),
    ("math-bold", lambda v, _: mathematical(v, MATH_BOLD), _as_written),
    ("math-monospace", lambda v, _: mathematical(v, MATH_MONOSPACE), _as_written),
    ("latin-ligatures", lambda v, _: ligatures(v), _as_written),
    ("decimal-reference", _all_digits(DIGIT_FORMS["full-width"]), _references),
    (
        "json-escape",
        _all_digits(DIGIT_FORMS["full-width"]),
        lambda t: json.dumps({"contact": t}),
    ),
    (
        "percent",
        _all_digits(DIGIT_FORMS["arabic-indic"]),
        lambda t: f"https://example.com/?q={quote(t)}",
    ),
]
ESCAPED_WAYS = {"decimal-reference", "json-escape", "percent"}

# The values of the reproduction: (id, value, index of the digit that the ways writing one digit
# change, or None for a value without digits).
FORM_VALUES = [
    ("ssn", "078-05-1120", 5),
    ("card", "4111 1111 1111 1111", 7),
    ("iban", "ES91 2100 0418 4502 0005 1332", 12),
    ("dni", "12345678Z", 4),
    ("phone", "+34 612 345 678", 6),
    ("email", "fiona.flores@example.org", None),
    ("person", "Ana Mar\u00eda L\u00f3pez", None),
    ("organisation", "Oficina Norte-Sur S.L.", None),
]


def form_context(name: str, written: str) -> str:
    """The sentence of the reproduction that holds a value."""
    return f"SSN: {written}" if name == "ssn" else f"Contacto: {written}"


_DIGITS = [code for code in range(0x110000) if unicodedata.category(chr(code)) == "Nd"]


def _in_blocks(char: str) -> bool:
    return any(first <= ord(char) <= last for first, last in BLOCKS)


def test_the_digit_zeros_are_sorted_67_zeros_each_starting_ten_digits() -> None:
    assert list(DIGIT_ZEROS) == sorted(DIGIT_ZEROS)
    assert len(DIGIT_ZEROS) == 67
    assert 0x30 not in DIGIT_ZEROS
    for zero in DIGIT_ZEROS:
        assert [unicodedata.decimal(chr(zero + n)) for n in range(10)] == list(range(10))


def test_every_decimal_digit_other_than_ascii_reads_as_its_value_and_lies_in_one_run() -> None:
    for code in _DIGITS:
        char = chr(code)
        if char.isascii():
            assert char not in FOLDS
            continue
        assert FOLDS[char] == str(unicodedata.decimal(char)), f"U+{code:04X}"
        assert sum(zero <= code < zero + 10 for zero in DIGIT_ZEROS) == 1, f"U+{code:04X}"


def test_the_table_holds_1445_characters_by_block() -> None:
    assert len(FOLDS) == 1445
    outside = [char for char in FOLDS if not _in_blocks(char)]
    assert len(outside) == 610
    assert all(unicodedata.category(char) == "Nd" for char in outside)
    counts = [sum(first <= ord(char) <= last for char in FOLDS) for first, last in BLOCKS]
    assert dict(zip(BLOCKS, counts, strict=True)) == {
        (0x2100, 0x214F): 32,
        (0xFB00, 0xFB06): 7,
        (0xFF01, 0xFF5E): 94,
        (0x1D400, 0x1D7FF): 702,
    }


def test_each_form_is_printable_ascii_and_each_block_character_reads_as_its_nfkc_form() -> None:
    for char, form in FOLDS.items():
        assert form.isascii(), f"U+{ord(char):04X}"
        assert form.isprintable(), f"U+{ord(char):04X}"
        assert form.strip() == form, f"U+{ord(char):04X}"
        if unicodedata.category(char) != "Nd":
            assert _in_blocks(char), f"U+{ord(char):04X}"
            assert form == unicodedata.normalize("NFKC", char), f"U+{ord(char):04X}"
        if 0x2100 <= ord(char) <= 0x214F:
            assert len(form) == 1, f"U+{ord(char):04X}"
            assert form.isalpha(), f"U+{ord(char):04X}"


def test_the_table_cannot_be_changed() -> None:
    with pytest.raises(TypeError):
        FOLDS["a"] = "b"  # type: ignore[index]


@pytest.mark.parametrize("zero", DIGIT_FORMS.values(), ids=DIGIT_FORMS)
def test_folded_reads_the_digits_of_each_form_of_the_reproduction_as_ascii(zero: int) -> None:
    text = digits_in(zero, "4111 1111 1111 1111")
    assert folded(text) == "4111 1111 1111 1111"
    assert holds_folded(text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (full_width("12345678Z"), "12345678Z"),
        (full_width("ana@example.org"), "ana@example.org"),
        ("info" + full_width("@") + "example.org", "info@example.org"),
        (mathematical("Ana", MATH_BOLD), "Ana"),
        (mathematical("Ana", MATH_MONOSPACE), "Ana"),
        (ligatures("fiona.flores"), "fiona.flores"),
        (ligatures("Griffith"), "Griffith"),
        (chr(0x2124), "Z"),
        (chr(0x212A) + "elvin", "Kelvin"),
    ],
    ids=[
        "full-width-dni",
        "full-width-email",
        "full-width-at",
        "math-bold",
        "math-monospace",
        "ligatures",
        "ligature-ffi",
        "double-struck-z",
        "kelvin-sign",
    ],
)
def test_folded_reads_each_other_form_as_ascii(text: str, expected: str) -> None:
    assert folded(text) == expected
    assert holds_folded(text)


@pytest.mark.parametrize(
    "text",
    [
        "L\u00f3pez",  # accented letters stay
        "1\u00ba 2\u00aa",  # ordinal indicators
        "m\u00b2 H\u2082O",  # superscript and subscript digits
        "\u2460 \u2474 \u2163",  # circled, parenthesised and Roman numbers
        "\u2026 \u2122 \u2116",  # ellipsis, trade mark, numero
        "a\u3000b",  # ideographic space
        chr(0x1D6A8),  # mathematical bold capital alpha
        "\u0430na",  # Cyrillic a
        "Stra\u00dfe",
        "078\u201305\u20131120",  # en dashes
        "",
    ],
    ids=[
        "accents",
        "ordinals",
        "super-and-subscripts",
        "numbers",
        "symbols",
        "ideographic-space",
        "math-greek",
        "cyrillic",
        "sharp-s",
        "dashes",
        "empty",
    ],
)
def test_folded_keeps_every_other_character(text: str) -> None:
    assert folded(text) == text
    assert not holds_folded(text)


def _runs() -> list[tuple[int, int]]:
    codes = sorted(map(ord, FOLDS))
    runs: list[tuple[int, int]] = []
    for _, group in itertools.groupby(enumerate(codes), key=lambda pair: pair[1] - pair[0]):
        members = [code for _, code in group]
        runs.append((members[0], members[-1]))
    return runs


@pytest.mark.parametrize(("first", "last"), _runs())
def test_the_class_matches_each_run_of_the_table_and_not_the_code_points_around_it(
    first: int, last: int
) -> None:
    pattern = re.compile(ANY_FOLDED)
    assert pattern.fullmatch(chr(first))
    assert pattern.fullmatch(chr(last))
    assert not pattern.fullmatch(chr(first - 1))
    assert not pattern.fullmatch(chr(last + 1))


_TABLE_CHARACTERS = st.sampled_from(sorted(FOLDS))
_ANY_TEXT = st.text(st.one_of(st.characters(codec="utf-8"), _TABLE_CHARACTERS))


@given(_ANY_TEXT)
def test_folded_replaces_exactly_the_characters_of_the_table(text: str) -> None:
    expected = "".join(FOLDS.get(char, char) for char in text)
    assert folded(text) == expected
    assert holds_folded(text) == (expected != text)
