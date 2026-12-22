import html
import json
import string
import time
from itertools import pairwise
from urllib.parse import quote, quote_plus

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from aliasgate.escapes import MAX_LEVELS, decode, decodings
from aliasgate.forms import folded, holds_folded
from aliasgate.invisible import holds_invisible, visible
from test_forms import DIGIT_FORMS, digits_in, full_width, ligatures


@pytest.mark.parametrize(
    ("escape", "character"),
    [
        ('\\"', '"'),
        ("\\\\", "\\"),
        ("\\/", "/"),
        ("\\b", "\b"),
        ("\\f", "\f"),
        ("\\n", "\n"),
        ("\\r", "\r"),
        ("\\t", "\t"),
        ("\\u00e9", "é"),
        ("\\u00E9", "é"),
        ("\\u0041", "A"),
    ],
)
def test_each_json_escape_decodes_to_its_character(escape: str, character: str) -> None:
    decoded = decode(f"a{escape}z")  # z forms no escape with a decoded backslash
    assert decoded.text == f"a{character}z"
    assert decoded.changed


def test_a_surrogate_pair_decodes_to_one_character_from_twelve() -> None:
    decoded = decode("\\ud83d\\ude00!")
    assert decoded.text == "\U0001f600!"
    assert decoded.original(0, 1) == (0, 12)
    assert decoded.original(1, 2) == (12, 13)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("\\ud83d", "\\ud83d"),
        ("\\ude00", "\\ude00"),
        ("\\ud83dx", "\\ud83dx"),
        ("\\ud83d\\u0041", "\\ud83dA"),
        ("\\ud83d\\ud83d", "\\ud83d\\ud83d"),
    ],
)
def test_lone_surrogates_stay_as_written(text: str, expected: str) -> None:
    assert decode(text).text == expected


@pytest.mark.parametrize(
    "text", ["\\x41", "\\a", "\\[PERSON_1\\]", "\\u12", "\\uZZZZ", "abc\\", "\\U0001F600"]
)
def test_sequences_json_does_not_define_stay_as_written(text: str) -> None:
    decoded = decode(text)
    assert decoded.text == text
    assert not decoded.changed


def test_a_text_without_escapes_is_its_own_decoded_form() -> None:
    decoded = decode("José Pérez, line one\nline two")
    assert decoded.text == "José Pérez, line one\nline two"
    assert not decoded.changed
    assert decoded.original(2, 5) == (2, 5)
    assert not any(decoded.inside_escape(position) for position in range(30))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Jos\\\\u00e9", "José"),  # a document inside a string of another document
        ("Jos\\\\\\\\u00e9", "José"),  # three levels
        ("Hi\\\\nAna", "Hi\nAna"),
        ('{\\"customer\\": \\"Jos\\\\u00e9\\"}', '{"customer": "José"}'),
    ],
)
def test_nested_levels_decode(text: str, expected: str) -> None:
    assert decode(text).text == expected


def _chain(levels: int) -> str:
    """A text that needs `levels` levels to decode to `é`, five characters per extra level."""
    return "\\u005c" + "u005c" * (levels - 2) + "u00e9"


def test_decoding_stops_after_max_levels() -> None:
    assert MAX_LEVELS == 8
    assert decode(_chain(8)).text == "é"
    assert decode(_chain(9)).text == "\\u00e9"


def test_a_long_chain_of_levels_decodes_in_bounded_work() -> None:
    decoded = decode(_chain(3000))
    # Eight levels each consume one `u005c`: what is left still holds the rest of the chain.
    assert decoded.text == "\\u005c" + "u005c" * (3000 - 2 - MAX_LEVELS) + "u00e9"
    assert decoded.original(0, 1) == (0, 6 + 5 * (MAX_LEVELS - 1))


def test_original_maps_each_character_to_the_range_it_came_from() -> None:
    decoded = decode("a\\u00e9\\n")
    assert decoded.text == "aé\n"
    assert [decoded.original(i, i + 1) for i in range(3)] == [(0, 1), (1, 7), (7, 9)]
    assert decoded.original(0, 3) == (0, 9)
    assert decoded.original(1, 1) == (1, 1)


def test_original_composes_the_levels() -> None:
    decoded = decode("\\\\u00e9x")
    assert decoded.text == "éx"
    assert decoded.original(0, 1) == (0, 7)
    assert decoded.original(1, 2) == (7, 8)


def test_inside_escape_is_true_strictly_inside_a_decoded_sequence() -> None:
    decoded = decode("a\\u00e9b\\x")
    assert [decoded.inside_escape(position) for position in range(11)] == [
        False,  # a
        False,  # the backslash starts the sequence
        True,
        True,
        True,
        True,
        True,
        False,  # b, after the sequence
        False,  # \x is not decoded
        False,
        False,
    ]


def test_the_repr_shows_no_text() -> None:
    shown = repr(decode("Jos\\u00e9 P\\u00e9rez secret"))
    assert "Jos" not in shown
    assert "secret" not in shown
    assert "rez" not in shown


_NO_BACKSLASH = st.text().filter(lambda text: "\\" not in text)


@settings(max_examples=300)
@given(_NO_BACKSLASH, st.booleans())
def test_the_body_of_json_dumps_decodes_back_to_the_text(text: str, ascii_only: bool) -> None:
    body = json.dumps(text, ensure_ascii=ascii_only)[1:-1]
    assert decode(body, json_only=True).text == text
    nested = json.dumps(body, ensure_ascii=ascii_only)[1:-1]
    assert decode(nested, json_only=True).text == text


_PIECES = st.sampled_from(
    ["\\", "u", "0", "00e9", "005c", "d83d", "de00", "n", "t", "b", '"', "/", "x", "é", "a", " "]
)


@settings(max_examples=500)
@given(st.lists(_PIECES, max_size=24).map("".join))
def test_the_ranges_are_contiguous_cover_the_text_and_decode_to_their_character(
    text: str,
) -> None:
    decoded = decode(text)
    ranges = [decoded.original(i, i + 1) for i in range(len(decoded.text))]
    ends = [0, *(end for _, end in ranges)]
    assert [start for start, _ in ranges] == ends[:-1]
    assert ends[-1] == len(text)
    for (start, end), character in zip(ranges, decoded.text, strict=True):
        assert decode(text[start:end]).text == character
        assert not any(decoded.inside_escape(position) for position in (start, end))
    assert decoded.changed == (decoded.text != text)


# Percent escapes, HTML character references and `+` (slice 29) -----------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ana%40example.org", "ana@example.org"),
        ("%4a%4A", "JJ"),
        ("Jos%C3%A9", "José"),
        ("%E2%82%AC", "€"),
        ("%F0%9F%98%80", "😀"),
    ],
)
def test_percent_escapes_decode_as_utf_8(text: str, expected: str) -> None:
    assert decode(text).text == expected


def test_a_utf_8_sequence_is_one_character_from_the_whole_sequence() -> None:
    decoded = decode("a%F0%9F%98%80b%C3%A9")
    assert decoded.text == "a😀bé"
    assert [decoded.original(i, i + 1) for i in range(4)] == [(0, 1), (1, 13), (13, 14), (14, 20)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Jos%E9", "José"),
        ("%80", "€"),
        ("%C3", "Ã"),
        ("%E2%82", "â\u201a"),
        ("%ED%A0%80", "í\u00a0€"),
        ("%C3%A9%E9", "éé"),
    ],
)
def test_bytes_outside_a_valid_utf_8_sequence_are_read_as_windows_1252(
    text: str, expected: str
) -> None:
    assert decode(text).text == expected


@pytest.mark.parametrize("text", ["%81", "%8D", "%8F", "%90", "%9D"])
def test_a_byte_windows_1252_does_not_define_stays_as_written(text: str) -> None:
    decoded = decode(text)
    assert decoded.text == text
    assert not decoded.changed


@pytest.mark.parametrize("text", ["50%", "%G1", "%4", "abc%", "100 %", "%%"])
def test_a_percent_sign_without_two_hex_digits_stays_as_written(text: str) -> None:
    decoded = decode(text)
    assert decoded.text == text
    assert not decoded.changed


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Jos&eacute;", "José"),
        ("R&amp;D", "R&D"),
        ("a&nbsp;b", "a\u00a0b"),
        ("&Aacute;guila", "Águila"),
    ],
)
def test_named_references_with_their_semicolon_decode(text: str, expected: str) -> None:
    assert decode(text).text == expected


@pytest.mark.parametrize(
    "text", ["Jos&eacute", "?a=1&copy=2", "AT&T", "&foo;", "&NotEqualTilde;", "& amp;", "&;"]
)
def test_named_references_without_a_semicolon_unknown_or_of_two_characters_stay(
    text: str,
) -> None:
    decoded = decode(text)
    assert decoded.text == text
    assert not decoded.changed


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("&#64;", "@"),
        ("&#64", "@"),
        ("&#x40;", "@"),
        ("&#X40", "@"),
        ("&#233;", "é"),
        ("&#128;", "€"),
        ("&#129;", "\u0081"),
        ("&#x1F600;", "😀"),
    ],
)
def test_numeric_references_decode_with_or_without_their_semicolon(
    text: str, expected: str
) -> None:
    assert decode(text).text == expected


@pytest.mark.parametrize("text", ["&#0;", "&#xD800;", "&#xdfff;", "&#x110000;", "&#;", "&#x;"])
def test_numeric_references_to_no_character_stay_as_written(text: str) -> None:
    decoded = decode(text)
    assert decoded.text == text
    assert not decoded.changed


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Jos%C3%A9+P%C3%A9rez", "José Pérez"),
        ("who=Ana+Ruiz&x=%41", "who=Ana Ruiz&x=A"),
        ("Jos%C3%A9+%C3%81lvarez", "José Álvarez"),
        ("%2B34+612+345+678", "+34 612 345 678"),
        ("+34%20612%20345%20678", "+34 612 345 678"),
        ("a%20+b", "a  b"),
        ("x%41 C++", "xA C++"),
    ],
)
def test_a_plus_between_letters_or_digits_is_a_space_in_a_percent_encoded_level(
    text: str, expected: str
) -> None:
    assert decode(text).text == expected


@pytest.mark.parametrize("text", ["Ana+Ruiz", "C++", "ana+news@example.org", "1+1=2"])
def test_a_plus_stays_outside_a_percent_encoded_level_a_query_or_a_form_body(text: str) -> None:
    decoded = decode(text)
    assert decoded.text == text
    assert not decoded.changed


def test_a_plus_that_a_percent_escape_decodes_to_is_read_again_in_the_next_level() -> None:
    # Level 1 decodes %252B to %2B and the + between a and b to a space; level 2 decodes %2B.
    assert decode("a+b%252B").text == "a b+"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("%2540", "@"),
        ("&amp;#64;", "@"),
        ("%5Cu00e9", "é"),
        ("\\u0026eacute;", "é"),
        ("%26eacute%3B", "é"),
        ("&#37;40", "@"),
    ],
)
def test_mixed_encodings_decode_level_after_level(text: str, expected: str) -> None:
    assert decode(text).text == expected


def test_a_chain_of_mixed_encodings_stops_after_max_levels() -> None:
    # Percent-encoding and character references in turn, one level each.
    def chain(levels: int) -> str:
        text = "@"
        for level in range(levels):
            if level % 2:
                text = quote(text, safe="")
            else:
                text = text.replace("&", "&amp;").replace("%", "&#37;").replace("@", "&#64;")
        return text

    assert decode(chain(MAX_LEVELS)).text == "@"
    assert decode(chain(MAX_LEVELS + 1)).text != "@"


def test_long_chains_of_percent_and_ampersand_escapes_decode_in_bounded_work() -> None:
    # Each level turns the leading `%25` into `%` and the leading `&amp;` into `&`.
    assert decode("%" + "25" * 3000 + "41").text == "%" + "25" * (3000 - MAX_LEVELS) + "41"
    assert decode("&" + "amp;" * 3000 + "#64;").text == "&" + "amp;" * (3000 - MAX_LEVELS) + "#64;"


def test_json_only_decodes_json_escapes_and_nothing_else() -> None:
    decoded = decode("Jos\\u00e9 ana%40example.org R&amp;D a+b%20", json_only=True)
    assert decoded.text == "José ana%40example.org R&amp;D a+b%20"
    assert not decode("ana%40example.org &amp;", json_only=True).changed


@pytest.mark.parametrize("text", ["R&D 50% AT&T", "100%", "a & b; c", "50%-60%"])
def test_ampersands_and_percent_signs_without_anything_to_decode_change_nothing(
    text: str,
) -> None:
    decoded = decode(text)
    assert decoded.text == text
    assert not decoded.changed
    assert decoded.original(0, len(text)) == (0, len(text))


def test_original_and_inside_escape_cover_percent_sequences_and_references() -> None:
    decoded = decode("a%C3%A9&amp;")
    assert decoded.text == "aé&"
    assert [decoded.original(i, i + 1) for i in range(3)] == [(0, 1), (1, 7), (7, 12)]
    assert [decoded.inside_escape(position) for position in range(13)] == [
        False, False, True, True, True, True, True, False, True, True, True, True, False
    ]  # fmt: skip


# HTML reads the references to U+0080-U+009F as Windows-1252, so those are left out.
_NOTHING_TO_DECODE = st.text(
    st.characters(codec="utf-8", exclude_characters="\\%&+").filter(
        lambda character: not "\x80" <= character <= "\x9f"
    )
)


def _references(text: str) -> str:
    """The text as HTML writes it with every non-ASCII character as a decimal reference."""
    return html.escape(text).encode("ascii", "xmlcharrefreplace").decode("ascii")


@settings(max_examples=300)
@given(_NOTHING_TO_DECODE)
def test_percent_encoding_and_html_references_decode_back_to_the_visible_folded_text(
    text: str,
) -> None:
    expected = folded(visible(text))
    assert decode(quote(text, safe="")).text == expected
    assert decode(_references(text)).text == expected
    assert decode(json.dumps(quote(text, safe=""))[1:-1]).text == expected
    assert decode(quote(_references(text), safe="")).text == expected


_ENCODED_PIECES = st.sampled_from(
    [
        "%", "25", "40", "C3", "A9", "E9", "81", "2B", "&", "#", "x", "64", "40", ";", "amp",
        "eacute", "nbsp", "+", "a", "B", " ", "\\", "u00e9", "n",
    ]
)  # fmt: skip


@settings(max_examples=500)
@given(st.lists(_ENCODED_PIECES, max_size=24).map("".join))
def test_the_ranges_of_encoded_text_are_contiguous_and_decode_to_their_character(
    text: str,
) -> None:
    # `%a%64` decodes to `%ad`, then to a soft hyphen, which only a kept form keeps (slice 31).
    decoded = decode(text, surface=True)
    ranges = [decoded.original(i, i + 1) for i in range(len(decoded.text))]
    ends = [0, *(end for _, end in ranges)]
    assert [start for start, _ in ranges] == ends[:-1]
    assert ends[-1] == len(text)
    for (start, end), character in zip(ranges, decoded.text, strict=True):
        alone = decode(text[start:end], surface=True).text
        # A + is a space only in a percent-encoded level, which its range alone may not be.
        assert alone == character or (character == " " and alone == "+")
        assert not any(decoded.inside_escape(position) for position in (start, end))
    assert decoded.changed == (decoded.text != text)


# Invisible characters (slice 31) -----------------------------------------------------------


def test_an_invisible_character_is_removed_and_the_ranges_map_over_it() -> None:
    decoded = decode("L\u00f3\u00adpez")
    assert decoded.text == "L\u00f3pez"
    assert decoded.changed
    assert decoded.original(0, 5) == (0, 6)
    assert decoded.original(1, 2) == (1, 2)
    assert decoded.original(2, 5) == (3, 6)


def test_a_run_of_invisible_characters_is_one_sequence() -> None:
    decoded = decode("ab\u200b\u2060\ufeffcd")
    assert decoded.text == "abcd"
    assert decoded.original(1, 3) == (1, 6)
    assert decoded.original(2, 3) == (5, 6)
    assert [decoded.inside_escape(position) for position in range(8)] == [
        False, False, False, True, True, False, False, False
    ]  # fmt: skip


@pytest.mark.parametrize(
    "text",
    [
        "L\u00f3&shy;pez",
        "L\u00f3&#8203;pez",
        "L\u00f3\\u200bpez",
        "L\u00f3%E2%80%8Bpez",
        "L\u00f3%C2%ADpez",
    ],
    ids=["named-reference", "decimal-reference", "json-escape", "percent-zwsp", "percent-shy"],
)
def test_an_escaped_invisible_character_is_decoded_then_removed(text: str) -> None:
    decoded = decode(text)
    assert decoded.text == "L\u00f3pez"
    assert decoded.original(0, 5) == (0, len(text))
    assert decoded.original(2, 5) == (len(text) - 3, len(text))


def test_json_only_and_surface_keep_the_invisible_characters() -> None:
    assert decode("L\u00f3\u00adpez", json_only=True).text == "L\u00f3\u00adpez"
    assert not decode("L\u00f3\u00adpez", json_only=True).changed
    kept = decode("L&oacute;\u00adpez", surface=True)
    assert kept.text == "L\u00f3\u00adpez"
    assert not decode("\u200b\u00ad", surface=True).changed
    assert not decode("\u200b\u00ad", json_only=True).changed


@pytest.mark.parametrize("text", ["\u200b&eacute;", "&eacute;\u200b", "\\u00e9\u00ad"])
def test_an_escape_and_an_invisible_character_in_either_order_both_decode(text: str) -> None:
    assert decode(text).text == "\u00e9"


_INVISIBLE_SAMPLE = st.sampled_from(["\u00ad", "\u200b", "\u200d", "\u2060", "\ufeff", "\ufe0f"])
_PLAIN_WITH_INVISIBLE = st.text(
    st.one_of(
        st.characters(codec="utf-8", exclude_characters="\\%&+"),
        _INVISIBLE_SAMPLE,
        st.sampled_from(["\U000e0041", "\u3164"]),
    )
)


@settings(max_examples=300)
@given(_PLAIN_WITH_INVISIBLE)
def test_a_text_without_escapes_decodes_to_its_visible_folded_form(text: str) -> None:
    decoded = decode(text)
    assert decoded.text == folded(visible(text))
    for index, character in enumerate(decoded.text):
        start, end = decoded.original(index, index + 1)
        assert character in folded(text[start:end])


_INVISIBLE_PIECES = st.sampled_from(
    [
        "\u00ad", "\u200b", "&shy;", "&#8203;", "%C2%AD", "%E2%80%8B", "\\u200b", "\\u00ad",
        "&", "#", "%", "\\", "u00e9", "eacute;", "a", "B", " ", "+",
    ]
)  # fmt: skip


@settings(max_examples=500)
@given(st.lists(_INVISIBLE_PIECES, max_size=24).map("".join))
def test_the_decoded_form_holds_no_invisible_character_and_maps_back_to_its_characters(
    text: str,
) -> None:
    decoded = decode(text)
    assert not holds_invisible(decoded.text)
    assert decoded.changed == (decoded.text != text)
    for index, character in enumerate(decoded.text):
        start, end = decoded.original(index, index + 1)
        alone = decode(text[start:end]).text
        # A + is a space only in a percent-encoded level, which its range alone may not be.
        assert alone == character or (character == " " and alone == "+")


def test_removing_an_invisible_character_can_join_the_pieces_of_an_escape() -> None:
    assert decode("ana%\u00ad40example.org").text == "ana@example.org"
    assert decode("ana%\u00ad40example.org", surface=True).text == "ana%\u00ad40example.org"


def test_touches_removed_is_true_at_either_end_of_a_removed_run_only() -> None:
    decoded = decode("ab\u200b\u2060cd&shy;e")
    assert [decoded.touches_removed(position) for position in range(13)] == [
        False, False, True, False, True, False, True, False, False, False, False, True, False
    ]  # fmt: skip
    assert not decode("ab&amp;cd").touches_removed(2)
    assert not decode("abcd").touches_removed(2)


def test_touches_removed_at_a_run_right_before_another_sequence_and_across_levels() -> None:
    assert decode("ab\u200b&amp;cd").touches_removed(3)
    # `&#173;` decodes to a soft hyphen, removed in the next level: its ends touch the removed
    # run, a position inside it does not.
    decoded = decode("&#173;x")
    assert [decoded.touches_removed(position) for position in range(8)] == [
        True, False, False, False, False, False, True, False
    ]  # fmt: skip


# Other forms of digits and letters (slice 33) -----------------------------------------------


def test_digits_of_another_script_read_as_ascii_and_each_maps_to_its_own_character() -> None:
    text = digits_in(DIGIT_FORMS["arabic-indic"], "4111 1111")
    decoded = decode(text)
    assert decoded.text == "4111 1111"
    assert decoded.changed
    assert [decoded.original(i, i + 1) for i in range(9)] == [(i, i + 1) for i in range(9)]


def test_a_ligature_reads_as_its_letters_and_each_of_them_maps_back_to_it() -> None:
    decoded = decode(ligatures("fiona"))
    assert decoded.text == "fiona"
    assert decoded.original(0, 1) == (0, 1)
    assert decoded.original(1, 2) == (0, 1)
    assert decoded.original(0, 2) == (0, 1)
    assert decoded.original(1, 5) == (0, 4)
    assert decoded.original(2, 5) == (1, 4)


_FULL_WIDTH_FOUR = full_width("4")


@pytest.mark.parametrize(
    "escape",
    [
        "&#65300;",
        "&#xFF14;",
        json.dumps(_FULL_WIDTH_FOUR)[1:-1],
        quote(_FULL_WIDTH_FOUR),
    ],
    ids=["decimal-reference", "hexadecimal-reference", "json-escape", "percent"],
)
def test_an_escaped_full_width_digit_is_decoded_then_read_as_ascii(escape: str) -> None:
    text = f"a{escape}z"
    decoded = decode(text)
    assert decoded.text == "a4z"
    assert decoded.original(1, 2) == (1, 1 + len(escape))


def test_json_only_and_surface_keep_the_characters_written_in_another_form() -> None:
    text = full_width("12345678Z") + " " + digits_in(DIGIT_FORMS["devanagari"], "078")
    assert decode(text, json_only=True).text == text
    assert not decode(text, json_only=True).changed
    assert not decode(text, surface=True).changed
    kept = decode("L&oacute;pez " + text, surface=True)
    assert kept.text == "L" + chr(0xF3) + "pez " + text


def test_inside_escape_and_touches_removed_are_false_around_characters_in_another_form() -> None:
    text = "ab" + digits_in(DIGIT_FORMS["devanagari"], "078") + ligatures("fi") + "cd"
    decoded = decode(text)
    assert decoded.text == "ab078ficd"
    for position in range(len(text) + 1):
        assert not decoded.inside_escape(position)
        assert not decoded.touches_removed(position)


def test_a_character_in_another_form_an_invisible_character_and_an_escape_all_decode() -> None:
    text = _FULL_WIDTH_FOUR + chr(0xAD) + "&#49;" + digits_in(DIGIT_FORMS["arabic-indic"], "11")
    assert decode(text).text == "4111"


_FORM_PIECES = st.sampled_from(
    [
        _FULL_WIDTH_FOUR, full_width("Z@."), digits_in(DIGIT_FORMS["arabic-indic"], "1"),
        digits_in(DIGIT_FORMS["math-bold"], "7"), ligatures("ffi"), chr(0x2124), "&#65300;",
        "%EF%BC%94", json.dumps(_FULL_WIDTH_FOUR)[1:-1], chr(0xAD), chr(0x200B), "&", "#",
        "%", "\\", "uff14", "a", "B", "1", " ", "+",
    ]
)  # fmt: skip


@settings(max_examples=500)
@given(st.lists(_FORM_PIECES, max_size=24).map("".join))
def test_the_decoded_form_holds_no_character_in_another_form_and_maps_back_to_it(
    text: str,
) -> None:
    decoded = decode(text)
    assert not holds_folded(decoded.text)
    assert not holds_invisible(decoded.text)
    assert decoded.changed == (decoded.text != text)
    for index, character in enumerate(decoded.text):
        start, end = decoded.original(index, index + 1)
        alone = decode(text[start:end]).text
        # A + is a space only in a percent-encoded level, which its range alone may not be.
        assert character in alone or (character == " " and alone == "+")


# A + for a space in a URL query or a form body (slice 34) -----------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "https://example.com/pay?iban=ES91+2100&ok=1",
            "https://example.com/pay?iban=ES91 2100&ok=1",
        ),
        ("/search?q=Juan+Ruiz", "/search?q=Juan Ruiz"),
        ('"GET /pay?iban=ES91+2100 HTTP/1.1"', '"GET /pay?iban=ES91 2100 HTTP/1.1"'),
        ("https://example.com/#/pay?iban=ES91+2100", "https://example.com/#/pay?iban=ES91 2100"),
        ("iban=ES91+2100&amount=10", "iban=ES91 2100&amount=10"),
        ('{"url": "https://example.com/?q=a+b"}', '{"url": "https://example.com/?q=a b"}'),
        ('<a href="/?q=a+b">x</a>', '<a href="/?q=a b">x</a>'),
        ("[x](https://example.com/?q=a+b)", "[x](https://example.com/?q=a b)"),
        ("?tel=+34+612+345+678", "?tel=+34 612 345 678"),
        ("Ver /?a=1 y /?q=a+b", "Ver /?a=1 y /?q=a b"),
    ],
    ids=[
        "url-query",
        "relative-url",
        "request-line",
        "hash-route",
        "form-body",
        "json-document",
        "html-link",
        "markdown-link",
        "leading-plus",
        "second-query",
    ],
)
def test_a_plus_between_letters_or_digits_is_a_space_in_a_query_or_a_form_body(
    text: str, expected: str
) -> None:
    decoded = decode(text)
    assert decoded.text == expected
    for index, character in enumerate(decoded.text):
        start, end = decoded.original(index, index + 1)
        assert text[start:end] == ("+" if character == " " and text[start] == "+" else character)


@pytest.mark.parametrize(
    "text",
    [
        "iban=ES91+2100",
        "user=ana+billing@mail.example.com ip=192.0.2.1",
        "y=mx+b",
        "Datos: 4111+1111",
        "QUJD+ZGVm==",
        "x = a+b & y=c+d",
        "https://example.com/#q=a+b",
        "/?q=a b+c",
        "/?q=a#b+c",
        "/?q=x'a+b",
        "Do you know C++?",
        "id:a=b+c&d=e",
    ],
    ids=[
        "lone-pair",
        "log-pairs",
        "code",
        "prose",
        "base64",
        "spaced-pairs",
        "fragment",
        "after-a-space",
        "after-a-hash",
        "after-a-quote",
        "question",
        "pairs-glued-to-a-sign",
    ],
)
def test_a_plus_stays_outside_a_query_or_a_form_body(text: str) -> None:
    decoded = decode(text)
    assert decoded.text == text
    assert not decoded.changed


def test_a_query_written_with_a_json_escape_reads_its_plus_in_the_next_level() -> None:
    text = "/" + chr(92) + "u003fq=a+b"
    assert decode(text).text == "/?q=a b"


_ASCII_PHRASE = st.lists(
    st.text(st.sampled_from("abcdefXYZ0123456789"), min_size=1, max_size=8), min_size=1, max_size=5
).map(" ".join)


@given(_ASCII_PHRASE)
def test_a_query_or_a_form_body_written_by_quote_plus_decodes_back_to_the_text(text: str) -> None:
    assert decode(f"?q={quote_plus(text)}").text == f"?q={text}"
    assert decode(f"q={quote_plus(text)}&lang=es").text == f"q={text}&lang=es"


_OUTSIDE_A_FORM = st.text(
    st.characters(codec="utf-8", exclude_characters="\\%&?").filter(
        lambda character: not holds_invisible(character) and not holds_folded(character)
    )
)


@given(_OUTSIDE_A_FORM)
def test_a_text_without_escapes_queries_or_form_bodies_is_its_own_decoded_form(text: str) -> None:
    decoded = decode(text)
    assert decoded.text == text
    assert not decoded.changed


@pytest.mark.parametrize(
    "text",
    [
        "?" + "a+" * 20_000,
        "a=b&" * 10_000 + "c=d+e",
        "a=" + "b+" * 20_000,
        "a " * 20_000 + "?x",
    ],
    ids=["long-query", "many-pairs", "long-value", "many-words"],
)
def test_finding_queries_and_form_bodies_takes_linear_time(text: str) -> None:
    start = time.perf_counter()
    decode(text)
    assert time.perf_counter() - start < 5.0


# A backslash before punctuation or a space (slice 48) ---------------------------------------

_BS = chr(92)
_PUNCTUATION = string.punctuation + " "


def _unescaped(text: str) -> str:
    return decode(text, unescaped=True).text


@pytest.mark.parametrize("mark", _PUNCTUATION)
def test_a_backslash_before_punctuation_or_a_space_is_removed_when_asked(mark: str) -> None:
    # `c` after the mark, so that a decoded backslash starts no other escape.
    text = "a" + _BS + mark + "c"
    assert _unescaped(text) == "a" + mark + "c"
    # JSON defines three of them; without `unescaped` the others stay as written.
    assert decode(text).text == ("a" + mark + "c" if mark in _BS + '"/' else text)


@pytest.mark.parametrize("after", ["a", "d", "x41", "N", "7", "é", "\n", "\t", "\u00a0", "¿", ""])
def test_a_backslash_before_anything_else_stays_as_written(after: str) -> None:
    text = "x" + _BS + after
    assert _unescaped(text) == text
    assert decodings(text) == (decode(text),)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (_BS * 2 + "_", "_"),
        (_BS * 4 + ".", "."),
        ("%5C_", "_"),
        ("&#92;_", "_"),
        (_BS + "u005c_", "_"),
        (_BS + "%40", "@"),
        (_BS + "&amp;", "&"),
        ("Jos" + _BS + "u00e9" + _BS + "_P", "José_P"),
        # The sequence decodes first: the backslash is one before a letter, and stays.
        ("7" + _BS + "&ntilde;x", "7" + _BS + "ñx"),
        ("7" + _BS + "&#241;x", "7" + _BS + "ñx"),
        ("7" + _BS + "%C3%B1x", "7" + _BS + "ñx"),
        ("7" + _BS + "%50x", "7" + _BS + "Px"),
        ("7" + _BS + "% &" + _BS + "& &x", "7% && &x"),
    ],
)
def test_a_backslash_before_punctuation_decodes_with_the_other_kinds(
    text: str, expected: str
) -> None:
    assert _unescaped(text) == expected


def test_a_removed_backslash_is_in_the_range_of_the_character_after_it() -> None:
    decoded = decode("ana" + _BS + "_v", unescaped=True)
    assert decoded.text == "ana_v"
    assert [decoded.original(i, i + 1) for i in range(5)] == [
        (0, 1),
        (1, 2),
        (2, 3),
        (3, 5),
        (5, 6),
    ]
    assert [decoded.inside_escape(i) for i in range(7)] == [i == 4 for i in range(7)]


def test_json_only_and_surface_remove_the_backslash_too_when_asked() -> None:
    text = "a" + _BS + "_b%40\u200b"
    assert decode(text, json_only=True, unescaped=True).text == "a_b%40\u200b"
    assert decode(text, surface=True, unescaped=True).text == "a_b@\u200b"


@pytest.mark.parametrize(
    ("text", "forms"),
    [
        ("plain", [("plain", False)]),
        ("a%40b", [("a@b", False)]),
        ("a" + _BS + "_b", [("a" + _BS + "_b", False), ("a_b", True)]),
        ("a" + _BS + "n" + _BS + "_b", [("a\n" + _BS + "_b", False), ("a\n_b", True)]),
    ],
    ids=["nothing", "escapes", "backslashes", "both"],
)
def test_decodings_give_the_form_with_its_backslashes_then_the_one_without_them(
    text: str, forms: list[tuple[str, bool]]
) -> None:
    assert [(decoded.text, decoded.unescaped) for decoded in decodings(text)] == forms


@st.composite
def _with_backslashes(draw: st.DrawFn) -> tuple[str, str]:
    """A text without escapes, and the same with a backslash before some of its punctuation."""
    plain = draw(
        st.text(
            st.one_of(
                st.characters(codec="utf-8", exclude_characters="\\%&+"),
                st.sampled_from([mark for mark in _PUNCTUATION if mark not in "\\%&+"]),
            )
        )
    )
    places = draw(st.sets(st.integers(0, max(len(plain) - 1, 0))))
    written = "".join(
        _BS + char if index in places and char in _PUNCTUATION else char
        for index, char in enumerate(plain)
    )
    return plain, written


@settings(max_examples=300)
@given(_with_backslashes())
def test_a_text_with_backslashes_before_its_punctuation_reads_as_without_them(
    texts: tuple[str, str],
) -> None:
    plain, written = texts
    decoded = decodings(written)[-1]
    assert decoded.text == folded(visible(plain))
    for index, character in enumerate(decoded.text):
        start, end = decoded.original(index, index + 1)
        assert character in folded(written[start:end])


_BACKSLASH_PIECES = st.sampled_from(
    [
        _BS,
        _BS,
        "_",
        ".",
        " ",
        "%",
        "5C",
        "40",
        "&",
        "#92;",
        "amp;",
        "n",
        "u005c",
        '"',
        "a",
        "\u200b",
    ]
)


@settings(max_examples=500)
@given(st.lists(_BACKSLASH_PIECES, max_size=24).map("".join))
def test_the_ranges_without_backslashes_are_in_order_and_cover_every_visible_character(
    text: str,
) -> None:
    decoded = decode(text, unescaped=True)
    ranges = [decoded.original(i, i + 1) for i in range(len(decoded.text))]
    assert all(start < end for start, end in ranges)
    assert all(before[1] <= after[0] for before, after in pairwise(ranges))
    covered = {position for start, end in ranges for position in range(start, end)}
    assert all(text[i] == "\u200b" for i in range(len(text)) if i not in covered)
    assert decoded.changed == (decoded.text != text)


@pytest.mark.parametrize(
    "unit",
    [_BS, _BS + ".", _BS * 8 + "_", _BS + "&amp;", _BS + "%5C", "%5C", "a" + _BS + "| "],
)
def test_reading_backslashes_takes_linear_time(unit: str) -> None:
    text = unit * (1_000_000 // len(unit))
    start = time.perf_counter()
    decodings(text)
    assert time.perf_counter() - start < 10.0
