import json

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
    assert decode(body).text == text
    nested = json.dumps(body, ensure_ascii=ascii_only)[1:-1]
    assert decode(nested).text == text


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
