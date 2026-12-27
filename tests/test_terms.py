import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from aliasgate.forms import folded
from aliasgate.invisible import visible
from aliasgate.terms import (
    TERM_END,
    TERM_START,
    WORD_END,
    WORD_START,
    build_term_pattern,
    term_body,
)
from test_forms import DIGIT_FORMS, MATH_BOLD, digits_in, ligatures, mathematical


@pytest.mark.parametrize("text", ["Juan Pérez", "JUAN  PÉREZ", "juan\npérez", "Juan\t \nPérez"])
def test_pattern_matches_case_and_whitespace_variants(text: str) -> None:
    assert build_term_pattern("Juan Pérez").fullmatch(text) is not None


@pytest.mark.parametrize(
    "text", ["xJuan Pérez", "Juan Pérezx", "Juan Pérez2", "x_Juan Pérez", "Juan Pérez_x"]
)
def test_pattern_does_not_match_inside_a_longer_word(text: str) -> None:
    assert build_term_pattern("Juan Pérez").search(text) is None


@pytest.mark.parametrize(
    ("text", "expected_start"),
    [("(Juan Pérez)", 1), ("Juan Pérez.", 0), ("Dear Juan Pérez, hello", 5), ("-juan pérez-", 1)],
)
def test_pattern_matches_next_to_punctuation(text: str, expected_start: int) -> None:
    match = build_term_pattern("Juan Pérez").search(text)
    assert match is not None
    assert match.start() == expected_start
    assert match.group(0).casefold() == "juan pérez"


def test_surface_with_regex_metacharacters_is_matched_literally() -> None:
    pattern = build_term_pattern("A+B (C)")
    assert pattern.search("see A+B (C) now") is not None
    assert pattern.search("see AAB C now") is None
    assert pattern.search("see AB (C) now") is None


def test_surrounding_whitespace_of_the_surface_is_ignored() -> None:
    assert build_term_pattern("  ACME Corporation\n").fullmatch("acme corporation") is not None


def test_single_token_surface_does_not_require_whitespace() -> None:
    pattern = build_term_pattern("ACME")
    assert pattern.fullmatch("acme") is not None
    assert pattern.search("ACMEs") is None


@pytest.mark.parametrize("surface", ["", " ", "\t\n", "\u00a0"])
def test_surface_without_non_whitespace_characters_raises(surface: str) -> None:
    with pytest.raises(ValueError, match="whitespace"):
        build_term_pattern(surface)


_SURFACES = st.text(alphabet=st.characters(codec="utf-8"), min_size=1, max_size=20).filter(
    lambda s: s.strip() != ""
)


@given(_SURFACES.filter(lambda s: folded(visible(s)).strip() != ""))
def test_pattern_always_matches_its_own_folded_visible_stripped_surface(surface: str) -> None:
    assert build_term_pattern(surface).fullmatch(folded(visible(surface)).strip()) is not None


@given(st.lists(st.text(alphabet="abcÉé+.(", min_size=1, max_size=5), min_size=1, max_size=4))
def test_pattern_matches_any_whitespace_between_tokens(tokens: list[str]) -> None:
    pattern = build_term_pattern(" ".join(tokens))
    assert pattern.fullmatch("\n \t".join(tokens)) is not None


# Slice 36: a + between the words of a term, as forms and logs write a space.


@pytest.mark.parametrize(
    "text", ["Juan+Ruiz+Gil", "Juan Ruiz+Gil", "JUAN+RUIZ+GIL", "juan+ruiz\ngil"]
)
def test_pattern_matches_a_plus_between_words(text: str) -> None:
    assert build_term_pattern("Juan Ruiz Gil").fullmatch(text) is not None


@pytest.mark.parametrize(
    "text", ["Juan +Ruiz Gil", "Juan+ Ruiz Gil", "Juan++Ruiz Gil", "JuanRuiz Gil"]
)
def test_pattern_does_not_match_a_plus_next_to_a_space_or_two_of_them(text: str) -> None:
    assert build_term_pattern("Juan Ruiz Gil").search(text) is None


@given(
    st.lists(st.text(alphabet="abcÉé+.(", min_size=1, max_size=5), min_size=1, max_size=4),
    st.lists(st.sampled_from([" ", "\n\t", "+"]), min_size=3, max_size=3),
)
def test_pattern_matches_any_whitespace_run_or_a_plus_between_tokens(
    tokens: list[str], joiners: list[str]
) -> None:
    pattern = build_term_pattern(" ".join(tokens))
    joined = tokens[0] + "".join(j + t for j, t in zip(joiners, tokens[1:], strict=False))
    assert pattern.fullmatch(joined) is not None


# Slice 17: a whole term is never followed by 't and the end of a word.


@pytest.mark.parametrize("text", ["Don't", "Don\u2019t", "DON'T", "don't go"])
def test_a_term_does_not_match_before_an_apostrophe_t_that_ends_the_word(text: str) -> None:
    assert build_term_pattern("Don").search(text) is None


@pytest.mark.parametrize("text", ["Don's", "Don,", "Don.", "Don 't", "Don'tcha"])
def test_a_term_still_matches_before_other_endings(text: str) -> None:
    match = build_term_pattern("Don").search(text)
    assert match is not None
    assert match.span() == (0, 3)


def test_the_boundary_applies_to_every_term_and_keeps_inner_apostrophes() -> None:
    assert build_term_pattern("Can").search("I can't") is None
    assert build_term_pattern("Won").search("it won\u2019t") is None
    assert build_term_pattern("O'Connor").fullmatch("O'Connor") is not None
    assert build_term_pattern("Juan Pérez").search("Juan Pérez't") is None


def test_the_shared_boundaries_are_the_ones_build_term_pattern_uses() -> None:
    pattern = build_term_pattern("Don")
    assert pattern.pattern == f"(?=D){TERM_START}(?:Don){TERM_END}"
    assert TERM_START == WORD_START
    assert WORD_START == r"(?<![^\W_])(?<![^\W_]_)(?<![^\W_]__)(?<![^\W_]___)"
    assert WORD_END == r"(?!_{0,3}[^\W_])"
    assert TERM_END == WORD_END + "(?!['\u2019]t(?!\\w))"


# The marks of Markdown's emphasis (slice 49) -------------------------------------------------


@pytest.mark.parametrize("count", range(1, 7))
def test_a_run_of_underscores_at_the_edge_of_a_word_bounds_a_term(count: int) -> None:
    marks = "_" * count
    pattern = build_term_pattern("Juan Pérez")
    for text in (f"{marks}Juan Pérez{marks}", f"a {marks}Juan Pérez b", f"a Juan Pérez{marks}, b"):
        match = pattern.search(text)
        assert match is not None
        assert match.group() == "Juan Pérez"


@pytest.mark.parametrize("count", [1, 2, 3])
@pytest.mark.parametrize("char", ["x", "7", "é"])
def test_an_underscore_inside_an_identifier_bounds_no_term(char: str, count: int) -> None:
    marks = "_" * count
    pattern = build_term_pattern("Quintanova")
    assert pattern.search(f"{char}{marks}quintanova") is None
    assert pattern.search(f"quintanova{marks}{char}") is None
    assert pattern.search(f"_{char}{marks}quintanova_") is None


def test_a_line_to_fill_in_bounds_a_term_whatever_is_on_its_other_side() -> None:
    assert build_term_pattern("Ana").search("Name____Ana____Date") is not None


@given(
    _SURFACES.filter(lambda s: folded(visible(s)).strip() != ""),
    st.lists(st.sampled_from(["_", " ", "a", "-", "\u2011", "'t", "{}", "+"]), max_size=8),
)
def test_the_first_character_check_changes_no_match(surface: str, pieces: list[str]) -> None:
    text = "".join(surface if piece == "{}" else piece for piece in pieces)
    plain = re.compile(f"{TERM_START}(?:{term_body(surface)}){TERM_END}", re.IGNORECASE)
    pattern = build_term_pattern(surface)
    assert [m.span() for m in pattern.finditer(text)] == [m.span() for m in plain.finditer(text)]


# Hyphens and dashes (slice 30) ---------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Ana\u2011María López",
        "ana\u2013maría lópez",
        "Ana\u2212María  López",
        "ANA\uff0dMARÍA LÓPEZ",
    ],
)
def test_a_hyphen_in_a_term_matches_any_hyphen_or_dash(text: str) -> None:
    assert build_term_pattern("Ana-María López").fullmatch(text) is not None


@pytest.mark.parametrize("text", ["AnaMaría López", "Ana María López", "Ana\u00adMaría López"])
def test_a_hyphen_in_a_term_matches_neither_nothing_a_space_nor_a_soft_hyphen(text: str) -> None:
    assert build_term_pattern("Ana-María López").fullmatch(text) is None


def test_a_dash_in_a_term_matches_the_hyphen_minus() -> None:
    assert build_term_pattern("Ana\u2013María").fullmatch("Ana-María") is not None


# Invisible characters (slice 31) -----------------------------------------------------------


def test_a_term_with_a_soft_hyphen_matches_it_written_without() -> None:
    pattern = build_term_pattern("L\u00f3\u00adpez")
    assert pattern.fullmatch("L\u00f3pez") is not None
    assert pattern.fullmatch("l\u00f3pez") is not None
    assert pattern.fullmatch("L\u00f3 pez") is None


@pytest.mark.parametrize("surface", ["\u200b", "\u00ad \u2060", " \ufeff\t"])
def test_a_surface_of_invisible_characters_and_whitespace_raises(surface: str) -> None:
    with pytest.raises(ValueError, match="whitespace"):
        build_term_pattern(surface)


# Other forms of digits and letters (slice 33) ---------------------------------------------


def test_a_term_with_a_ligature_matches_it_written_without() -> None:
    pattern = build_term_pattern(ligatures("Oficina"))
    assert pattern.fullmatch("Oficina") is not None
    assert pattern.fullmatch("oficina") is not None


def test_a_term_with_digits_of_another_script_matches_them_written_in_ascii() -> None:
    written = digits_in(DIGIT_FORMS["arabic-indic"], "4111 1111 1111 1111")
    assert build_term_pattern(written).fullmatch("4111 1111 1111 1111") is not None


def test_a_term_in_mathematical_letters_matches_them_written_in_ascii() -> None:
    assert build_term_pattern(mathematical("Ana", MATH_BOLD)).fullmatch("ana") is not None
