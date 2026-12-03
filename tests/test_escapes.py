import html
import json
from urllib.parse import quote

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from aliasgate.escapes import MAX_LEVELS, decode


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
def test_a_plus_stays_in_a_level_without_percent_escapes(text: str) -> None:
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
def test_percent_encoding_and_html_references_decode_back_to_the_text(text: str) -> None:
    assert decode(quote(text, safe="")).text == text
    assert decode(_references(text)).text == text
    assert decode(json.dumps(quote(text, safe=""))[1:-1]).text == text
    assert decode(quote(_references(text), safe="")).text == text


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
    decoded = decode(text)
    ranges = [decoded.original(i, i + 1) for i in range(len(decoded.text))]
    ends = [0, *(end for _, end in ranges)]
    assert [start for start, _ in ranges] == ends[:-1]
    assert ends[-1] == len(text)
    for (start, end), character in zip(ranges, decoded.text, strict=True):
        alone = decode(text[start:end]).text
        # A + is a space only in a percent-encoded level, which its range alone may not be.
        assert alone == character or (character == " " and alone == "+")
        assert not any(decoded.inside_escape(position) for position in (start, end))
    assert decoded.changed == (decoded.text != text)
