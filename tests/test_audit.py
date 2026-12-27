import json
import re
import unicodedata
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from aliasgate.audit import AuditResult, audit_outbound
from aliasgate.forms import folded as read_as_ascii
from aliasgate.mapping import Entity, Mapping
from aliasgate.terms import TERM_END, TERM_START, build_term_pattern, term_body
from test_forms import DIGIT_FORMS, MATH_BOLD, digits_in, full_width, mathematical

SURFACES = ("Juan Pérez", "ACME Corporation", "juan.perez@example.com")


def _mapping(*entities: tuple[str, str]) -> Mapping:
    mapping = Mapping()
    for entity_type, surface in entities:
        mapping.assign(entity_type, surface)
    return mapping


MAPPING_ENTITIES = (("PERSON", "Juan Pérez"), ("ORG", "ACME Corporation"))


def _clean_body() -> dict[str, Any]:
    return {
        "model": "gpt-example",
        "messages": [
            {"role": "system", "content": "You help [PERSON_1]."},
            {"role": "user", "content": [{"type": "text", "text": "Write to [ORG_1] today."}]},
        ],
        "temperature": 0.2,
        "stream": False,
        "n": None,
    }


def test_a_clean_payload_has_no_leak() -> None:
    result = audit_outbound(_clean_body(), _mapping(*MAPPING_ENTITIES), min_length=3)
    assert result == AuditResult(leaked_entities=0, leaked_types=())


def test_a_surface_left_in_a_field_no_dialect_processes_is_found() -> None:
    body = _clean_body()
    body["metadata"] = {"notes": ["see the file of Juan Pérez"]}
    result = audit_outbound(body, _mapping(*MAPPING_ENTITIES), min_length=3)
    assert result == AuditResult(leaked_entities=1, leaked_types=("PERSON",))


def test_a_value_in_another_reading_of_a_string_is_found() -> None:
    body = _clean_body()
    mapping = _mapping(("ORG", "Strau" + chr(0xDF) + "-Werke"))
    assert audit_outbound(body, mapping, min_length=3).leaked_entities == 0
    result = audit_outbound(body, mapping, min_length=3, readings=["x", "^STRAUSS%2DWERKE$"])
    assert result == AuditResult(1, ("ORG",))


def test_leaked_types_are_sorted_and_deduplicated() -> None:
    mapping = _mapping(("PERSON", "Juan Pérez"), ("ORG", "ACME Corporation"), ("PERSON", "Alice"))
    body = {"a": "Alice and Juan Pérez", "b": {"c": "ACME Corporation", "d": "Juan Pérez"}}
    assert audit_outbound(body, mapping, min_length=3) == AuditResult(3, ("ORG", "PERSON"))


@pytest.mark.parametrize(
    "text",
    ["JUAN PÉREZ", "juan pérez", "Juan\n  Pérez", "(Juan\tPérez)", "Juan Pérez."],
    ids=["upper", "lower", "newline", "tab-in-brackets", "full-stop"],
)
def test_matching_ignores_case_and_whitespace_runs(text: str) -> None:
    result = audit_outbound({"x": text}, _mapping(("PERSON", "Juan Pérez")), min_length=3)
    assert result.leaked_entities == 1


@pytest.mark.parametrize("text", ["Banana", "Anabel", "ana_lyst", "Ana1"])
def test_only_whole_terms_match(text: str) -> None:
    result = audit_outbound({"x": text}, _mapping(("PERSON", "Ana")), min_length=3)
    assert result.leaked_entities == 0


def test_a_detected_value_in_a_key_is_found() -> None:
    body = {"Juan Pérez": "[PERSON_1]", "nested": [{"ACME Corporation": 1}]}
    assert audit_outbound(body, _mapping(*MAPPING_ENTITIES), min_length=3).leaked_entities == 2


def test_a_key_holding_the_folded_form_of_an_entity_is_found() -> None:
    body = {"address": {"STRASSE": "[ADDRESS_1]"}}
    result = audit_outbound(body, _mapping(("ADDRESS", "Straße")), min_length=3)
    assert result == AuditResult(1, ("ADDRESS",))


def test_a_key_is_skipped_when_the_entity_is_shorter_than_the_minimum() -> None:
    mapping = _mapping(("PERSON", "Al"))
    assert audit_outbound({"Al": "x"}, mapping, min_length=3).leaked_entities == 0
    assert audit_outbound({"Al": "x"}, mapping, min_length=2).leaked_entities == 1


def test_entities_shorter_than_the_minimum_are_skipped() -> None:
    mapping = _mapping(("PERSON", "Al"), ("PERSON", "Juan Pérez"))
    assert audit_outbound({"x": "Al wrote"}, mapping, min_length=3).leaked_entities == 0
    assert audit_outbound({"x": "Al wrote"}, mapping, min_length=2).leaked_entities == 1


def test_literal_entities_are_skipped() -> None:
    mapping = Mapping()
    mapping.assign("LITERAL", "[PERSON_1]", key="\x00literal:[PERSON_1]")
    assert (
        audit_outbound({"x": "[PERSON_1] [LITERAL_1]"}, mapping, min_length=3).leaked_entities == 0
    )


def test_placeholders_never_match_an_entity_named_like_their_type() -> None:
    mapping = _mapping(("ORG", "Person"), ("PERSON", "Org"))
    body = {"x": "[PERSON_1] and [ORG_1] and [PERSON_12]"}
    assert audit_outbound(body, mapping, min_length=3).leaked_entities == 0


def test_a_variants_surface_anywhere_in_the_body_is_reported_with_its_type() -> None:
    mapping = Mapping()
    mapping.assign("ORG", "ACME Corporation", link="dictionary:1")
    mapping.assign("ORG", "ACME", link="dictionary:1")
    mapping.assign("PERSON", "Juan Pérez")
    clean = {"x": "[ORG_1] and [ORG_1_B] wrote to [PERSON_1]", "y": ["[org 1 b]"]}
    assert audit_outbound(clean, mapping, min_length=3) == AuditResult(0, ())
    leaked = {"x": "[ORG_1] and [ORG_1_B]", "deep": {"notes": ["paid by Acme"]}}
    assert audit_outbound(leaked, mapping, min_length=3) == AuditResult(1, ("ORG",))


def test_an_empty_mapping_finds_nothing() -> None:
    assert audit_outbound({"x": "Juan Pérez"}, Mapping(), min_length=3) == AuditResult(0, ())


@pytest.mark.parametrize("payload", ["Juan Pérez", ["Juan Pérez"], [[{"x": ["Juan Pérez"]}]]])
def test_any_json_value_is_walked(payload: object) -> None:
    result = audit_outbound(payload, _mapping(("PERSON", "Juan Pérez")), min_length=3)
    assert result.leaked_entities == 1


def test_a_deeply_nested_payload_is_walked_without_recursion() -> None:
    payload: Any = "Juan Pérez"
    for _ in range(5000):
        payload = {"x": [payload]}
    result = audit_outbound(payload, _mapping(("PERSON", "Juan Pérez")), min_length=3)
    assert result.leaked_entities == 1


# Folding (decided with the maintainer): a value is reported when the case-insensitive term
# pattern finds it, or when its key is found in the NFKC-normalised, case-folded text. Variants
# with the same key that propagation cannot find are rejected rather than forwarded.


def _nfd(text: str) -> str:
    return text.replace("é", "e" + chr(0x301))


FULL_WIDTH_ACME = "".join(chr(0xFF21 + ord(char) - ord("A")) for char in "ACME")
DOTTED_CAPITAL_I = chr(0x130)
DOTLESS_SMALL_I = chr(0x131)


@pytest.mark.parametrize(
    ("surface", "text"),
    [
        ("Straße", "STRASSE"),
        ("Straße", "strasse"),
        ("STRASSE", "Straße"),
        ("Juan Pérez", _nfd("Juan Pérez")),
        ("ACME", FULL_WIDTH_ACME),
        ("Ivan", DOTTED_CAPITAL_I + "van"),
        ("Ivan", DOTLESS_SMALL_I + "van"),
    ],
    ids=["eszett-upper", "eszett-lower", "eszett-reverse", "decomposed", "full-width",
         "dotted-capital-i", "dotless-small-i"],
)  # fmt: skip
def test_folding_variants_are_found_either_way(surface: str, text: str) -> None:
    result = audit_outbound({"x": f"Hello {text}."}, _mapping(("PERSON", surface)), min_length=3)
    assert result.leaked_entities == 1


def test_the_term_pattern_alone_misses_the_folded_variants() -> None:
    # Pins why the audit folds: propagation's pattern does not find these.
    assert build_term_pattern("Straße").search("STRASSE") is None
    assert build_term_pattern("Juan Pérez").search(_nfd("Juan Pérez")) is None
    assert build_term_pattern("ACME").search(FULL_WIDTH_ACME) is None


def test_the_result_and_its_repr_hold_no_surface() -> None:
    body = {"x": "Juan Pérez of ACME Corporation"}
    result = audit_outbound(body, _mapping(*MAPPING_ENTITIES), min_length=3)
    assert result.leaked_entities == 2
    for text in (repr(result), str(result)):
        for surface in ("Juan", "Pérez", "ACME", "Corporation"):
            assert surface not in text


_JSON: st.SearchStrategy[Any] = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(alphabet="abc []_1", max_size=12),
    lambda children: (
        st.lists(children, max_size=4) | st.dictionaries(st.text(max_size=5), children, max_size=4)
    ),
    max_leaves=20,
)


# Capitalised entities (slice 16): a person's name word that nobody detected is replaced only
# where it starts with an upper-case letter, so the audit looks for it only there.


def _with_capitalised(*words: str) -> Mapping:
    mapping = Mapping()
    person = mapping.assign("PERSON", "Pedro Mesa Lucía")
    for word in words:
        mapping.assign("PERSON", word, variant_of=person, capitalised=True)
    return mapping


@pytest.mark.parametrize("text", ["Mesa dijo que no.", "Según MESA, no.", "(Mesa)"])
def test_a_capitalised_entity_is_reported_where_its_word_is_capitalised(text: str) -> None:
    result = audit_outbound({"metadata": {"note": text}}, _with_capitalised("Mesa"), min_length=3)
    assert result == AuditResult(1, ("PERSON",))


@pytest.mark.parametrize(
    "text",
    ["la mesa está rota", "mESA", "Luci" + chr(0x301) + "a"],
    ids=["lower-case", "lower-first", "decomposed"],
)
def test_a_capitalised_entity_is_not_reported_for_a_lower_case_or_folded_form(text: str) -> None:
    mapping = _with_capitalised("Mesa", "Lucía")
    assert audit_outbound({"x": text}, mapping, min_length=3) == AuditResult(0, ())


@pytest.mark.parametrize(
    "text",
    [full_width("MESA"), mathematical("Mesa", MATH_BOLD)],
    ids=["full-width", "mathematical"],
)
def test_a_capitalised_entity_is_reported_written_in_full_width_or_mathematical_capitals(
    text: str,
) -> None:
    # Read as ASCII since slice 33, they start with a capital.
    mapping = _with_capitalised("Mesa", "Lucía")
    assert audit_outbound({"x": text}, mapping, min_length=3) == AuditResult(1, ("PERSON",))


def test_other_entities_are_audited_exactly_as_before_next_to_capitalised_ones() -> None:
    mapping = _with_capitalised("Mesa")
    mapping.assign("ADDRESS", "Straße")
    body = {"a": "la mesa", "b": "STRASSE 5", "c": "pedro mesa lucía"}
    assert audit_outbound(body, mapping, min_length=3) == AuditResult(2, ("ADDRESS", "PERSON"))


def test_a_mapping_of_capitalised_entities_only_is_audited_by_the_term_pattern() -> None:
    mapping = Mapping()
    mapping.assign("PERSON", "Mesa", capitalised=True)
    assert audit_outbound({"x": "la mesa"}, mapping, min_length=3) == AuditResult(0, ())
    assert audit_outbound({"x": "La Mesa"}, mapping, min_length=3) == AuditResult(1, ("PERSON",))


# Slice 17: the whole-term boundary excludes a following 't, and a person's name word that is
# replaced in lower case too (`capitalised=False`) is audited like any entity.


@pytest.mark.parametrize("capitalised", [False, True])
def test_dont_is_not_reported_for_an_entity_don_by_either_search(capitalised: bool) -> None:
    mapping = Mapping()
    mapping.assign("PERSON", "Don", capitalised=capitalised)
    for text in ("Don't close it", "DON'T", "don\u2019t", "Don\u2019t worry"):
        assert audit_outbound({"metadata": {"note": text}}, mapping, min_length=3) == AuditResult(
            0, ()
        )
    assert audit_outbound({"x": "Don's form"}, mapping, min_length=3) == AuditResult(1, ("PERSON",))


@pytest.mark.parametrize(
    "text", ["thanks lucía", "LUCÍA", "luci" + chr(0x301) + "a", "gracias Lucía"]
)
def test_a_lower_case_eligible_name_word_is_reported_in_any_case_and_by_its_folded_key(
    text: str,
) -> None:
    mapping = Mapping()
    person = mapping.assign("PERSON", "Lucía Romero")
    mapping.assign("PERSON", "Lucía", variant_of=person, capitalised=False)
    assert audit_outbound({"x": text}, mapping, min_length=3) == AuditResult(1, ("PERSON",))


def _insert(value: Any, path: list[int], surface: str) -> Any:
    """Put `surface` into one string, list or dict of `value`, chosen by `path`."""
    if isinstance(value, str):
        return f"{value} {surface} {value}"
    if isinstance(value, list) and value:
        index = path[0] % len(value) if path else 0
        copy = list(value)
        copy[index] = _insert(value[index], path[1:], surface)
        return copy
    if isinstance(value, dict) and value:
        key = sorted(value)[path[0] % len(value) if path else 0]
        return {**value, key: _insert(value[key], path[1:], surface)}
    return [value, surface]


@given(
    _JSON, st.lists(st.integers(min_value=0, max_value=10), max_size=6), st.sampled_from(SURFACES)
)
def test_property_a_surface_anywhere_in_a_payload_is_found(
    payload: Any, path: list[int], surface: str
) -> None:
    mapping = _mapping(("PERSON", "Juan Pérez"), ("ORG", "ACME Corporation"),
                       ("EMAIL", "juan.perez@example.com"))  # fmt: skip
    assert audit_outbound(payload, mapping, min_length=3).leaked_entities == 0
    leaked = _insert(payload, path, surface)
    assert surface in json.dumps(leaked, ensure_ascii=False)
    result = audit_outbound(leaked, mapping, min_length=3)
    assert result.leaked_entities >= 1
    assert all(re.fullmatch(r"[A-Z][A-Z_]*", kind) for kind in result.leaked_types)


def _reference(payload: list[str], mapping: Mapping, min_length: int) -> AuditResult:
    """Each entity searched on its own, both ways, or only by capitalised matches of its term
    pattern for a capitalised entity: what the audit must be equal to."""
    folded = [unicodedata.normalize("NFKC", text).casefold() for text in payload]
    # Term patterns read other forms as ASCII, as the decoded forms the audit searches (slice 33).
    read = [*payload, *(read_as_ascii(text) for text in payload)]

    def found(entity: Entity) -> bool:
        matches = [
            match.group()
            for text in read
            for match in build_term_pattern(entity.surface).finditer(text)
        ]
        if entity.capitalised:
            return any(match[0].isupper() or match[0].istitle() for match in matches)
        return bool(matches) or any(
            re.search(rf"{TERM_START}(?:{term_body(entity.key)}){TERM_END}", text)
            for text in folded
        )

    leaked = [
        entity
        for entity in mapping.entities()
        if entity.entity_type != "LITERAL" and len(entity.key) >= min_length and found(entity)
    ]
    return AuditResult(len(leaked), tuple(sorted({entity.entity_type for entity in leaked})))


_WORDS = st.sampled_from(["Ana", "ana", "Banana", "Straße", "STRASSE", "Juan", "Pérez", "J.P.",
                          "a+b", "x", "[ORG_1]", FULL_WIDTH_ACME, "ACME", "acme-co", "Don",
                          "Don't", "DON'T", "don's"])  # fmt: skip
_PHRASE = st.lists(_WORDS, min_size=1, max_size=3).map(" ".join)


@given(
    st.lists(st.tuples(st.sampled_from(["PERSON", "ORG"]), _PHRASE, st.booleans()), max_size=8),
    st.lists(st.lists(_WORDS, max_size=6).map(" ".join), max_size=4),
    st.integers(min_value=1, max_value=6),
)
def test_property_the_combined_search_equals_searching_each_entity_alone(
    entities: list[tuple[str, str, bool]], payload: list[str], min_length: int
) -> None:
    mapping = Mapping()
    for entity_type, surface, capitalised in entities:
        mapping.assign(entity_type, surface, capitalised=capitalised)
    assert audit_outbound(payload, mapping, min_length=min_length) == _reference(
        payload, mapping, min_length
    )


# The model compared as a whole value (slice 24) ----------------------------------------------

_CLAUDE = (("PERSON", "Claude"),)


@pytest.mark.parametrize("model", ["claude-sonnet-5-5", "gpt-4.1-mini", "ft:gpt-4.1:claude:x"])
def test_a_detected_word_inside_a_whole_field_is_not_reported(model: str) -> None:
    body = {"model": model, "messages": [{"role": "user", "content": "You are [PERSON_1]."}]}
    result = audit_outbound(body, _mapping(*_CLAUDE), min_length=3, whole_fields=("model",))
    assert result == AuditResult(0, ())


_FULL_WIDTH_CLAUDE = "".join(chr(ord(char) + 0xFEE0) for char in "Claude")


@pytest.mark.parametrize("model", ["Claude", "CLAUDE", " claude ", _FULL_WIDTH_CLAUDE])
def test_a_whole_field_equal_to_a_detected_value_is_reported(model: str) -> None:
    result = audit_outbound(
        {"model": model}, _mapping(*_CLAUDE), min_length=3, whole_fields=("model",)
    )
    assert result == AuditResult(1, ("PERSON",))


def test_a_whole_field_equal_to_a_multi_word_value_is_reported() -> None:
    mapping = _mapping(*MAPPING_ENTITIES)
    result = audit_outbound(
        {"model": "Juan  Pérez"}, mapping, min_length=3, whole_fields=("model",)
    )
    assert result == AuditResult(1, ("PERSON",))


@pytest.mark.parametrize(
    "body",
    [
        {"x": {"model": "claude-x"}},
        {"model": ["claude-x"]},
        {"model": {"name": "claude-x"}},
        {"model": "claude-x", "system": "Ask Claude."},
        {"model": "gpt-x", "claude": 1},
    ],
)
def test_everything_but_a_top_level_whole_string_is_searched_as_before(
    body: dict[str, Any],
) -> None:
    result = audit_outbound(body, _mapping(*_CLAUDE), min_length=3, whole_fields=("model",))
    assert result == AuditResult(1, ("PERSON",))


def test_a_payload_that_is_not_an_object_is_searched_as_before() -> None:
    result = audit_outbound(["claude-x"], _mapping(*_CLAUDE), min_length=3, whole_fields=("model",))
    assert result == AuditResult(1, ("PERSON",))


def test_without_whole_fields_the_model_is_searched_as_before() -> None:
    result = audit_outbound({"model": "claude-sonnet-5-5"}, _mapping(*_CLAUDE), min_length=3)
    assert result == AuditResult(1, ("PERSON",))


def test_a_whole_field_skips_entities_shorter_than_the_minimum_and_literals() -> None:
    mapping = _mapping(("PERSON", "Al"), ("LITERAL", "[PERSON_9]"))
    for model in ("Al", "[PERSON_9]"):
        result = audit_outbound({"model": model}, mapping, min_length=3, whole_fields=("model",))
        assert result == AuditResult(0, ())


def test_the_key_of_a_whole_field_is_still_searched() -> None:
    mapping = _mapping(("PERSON", "Model"))
    result = audit_outbound({"model": "gpt-x"}, mapping, min_length=3, whole_fields=("model",))
    assert result == AuditResult(1, ("PERSON",))


# Numbers (slice 26) -------------------------------------------------------------------------

_PHONE = (("PHONE", "612345678"),)


@pytest.mark.parametrize(
    "body",
    [
        {"x_note": 612345678},
        {"x_note": 612345678.0},
        {"x_note": -612345678},
        {"a": [{"b": [1, {"c": 612345678}]}]},
        {"seed": 612345678, "x_note": 612345678},
    ],
    ids=["int", "integral float", "negative", "nested", "twice"],
)
def test_a_detected_value_in_a_number_is_found_once_anywhere(body: dict[str, Any]) -> None:
    assert audit_outbound(body, _mapping(*_PHONE), min_length=3) == AuditResult(1, ("PHONE",))


@pytest.mark.parametrize(
    "body",
    [{"x_note": 34612345678}, {"x_note": 6123456789}, {"x_note": True}, {"x_note": 0.5}],
    ids=["longer before", "longer after", "boolean", "fraction"],
)
def test_a_number_that_does_not_hold_the_value_is_not_reported(body: dict[str, Any]) -> None:
    assert audit_outbound(body, _mapping(*_PHONE), min_length=3) == AuditResult(0, ())


def test_a_boolean_is_never_read_as_a_number() -> None:
    mapping = _mapping(("PERSON", "True"), ("PERSON", "False"))
    result = audit_outbound({"flag": True, "off": False}, mapping, min_length=3)
    assert result == AuditResult(0, ())


def test_an_entity_shorter_than_the_minimum_is_not_searched_in_numbers() -> None:
    result = audit_outbound({"x_note": 4242}, _mapping(("PHONE", "4242")), min_length=5)
    assert result == AuditResult(0, ())


def test_a_numeric_model_is_searched_as_a_number_not_compared_whole() -> None:
    result = audit_outbound(
        {"model": 612345678}, _mapping(*_PHONE), min_length=3, whole_fields=("model",)
    )
    assert result == AuditResult(1, ("PHONE",))


# Values written with JSON escapes (slice 28) -------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Jos\\u00e9 P\\u00e9rez",
        "note:\\nJuan Ruiz",
        "id\\tJuan Ruiz",
        '{\\"customer\\": \\"Jos\\\\u00e9 P\\\\u00e9rez\\"}',
    ],
    ids=["unicode-escapes", "after-line-break", "after-tab", "nested-document"],
)
def test_an_entity_written_with_escapes_in_an_unread_field_is_reported(text: str) -> None:
    mapping = _mapping(("PERSON", "José Pérez"), ("PERSON", "Juan Ruiz"))
    body = {"messages": [{"role": "user", "content": "[PERSON_1]"}], "x_note": text}
    assert audit_outbound(body, mapping, min_length=3).leaked_entities == 1


def test_an_escaped_key_holding_an_entity_is_reported() -> None:
    body = {"x_note": {"Jos\\u00e9 P\\u00e9rez": 1}}
    result = audit_outbound(body, _mapping(("PERSON", "José Pérez")), min_length=3)
    assert result == AuditResult(1, ("PERSON",))


@pytest.mark.parametrize(
    "text", ["Jos\\u00e9 Ruiz", "line one\\nline two", "C:\\\\Users\\\\[PERSON_1]", "\\u00e9"]
)
def test_escapes_without_an_entity_are_not_reported(text: str) -> None:
    mapping = _mapping(("PERSON", "José Pérez"), ("PERSON", "Juan Ruiz"))
    assert audit_outbound({"x_note": text}, mapping, min_length=3).leaked_entities == 0


def test_a_value_that_decoding_would_hide_is_still_found_in_the_string_as_written() -> None:
    # Decoded, \b is a backspace and `bob` disappears; the string as written still holds it.
    body = {"x_note": "C:\\Users\\bob"}
    assert audit_outbound(body, _mapping(("PERSON", "Bob")), min_length=3).leaked_entities == 1


# Values written with percent-encoding or HTML character references (slice 29) ---------------


@pytest.mark.parametrize(
    "text",
    [
        "https://example.com/?who=Jos%C3%A9%20P%C3%A9rez",
        "?who=Jos%C3%A9+P%C3%A9rez&x=1",
        "<td>Jos&eacute;&nbsp;P&eacute;rez</td>",
        "<td>Jos&#233; P&#xE9;rez</td>",
        "Jos&amp;#233; P&amp;#233;rez",
    ],
    ids=["percent", "form", "named", "numeric", "escaped-twice"],
)
def test_an_entity_written_with_encodings_in_an_unread_field_is_reported(text: str) -> None:
    mapping = _mapping(("PERSON", "José Pérez"), ("PERSON", "Juan Ruiz"))
    body = {"messages": [{"role": "user", "content": "[PERSON_1]"}], "x_note": text}
    assert audit_outbound(body, mapping, min_length=3).leaked_entities == 1


@pytest.mark.parametrize(
    "text", ["?who=Jos%C3%A9%20Ruiz", "R&amp;D 50%25", "Jos&eacute; Ruiz", "%5BPERSON_1%5D"]
)
def test_encodings_without_an_entity_are_not_reported(text: str) -> None:
    mapping = _mapping(("PERSON", "José Pérez"), ("PERSON", "Juan Ruiz"))
    assert audit_outbound({"x_note": text}, mapping, min_length=3).leaked_entities == 0


# Hyphens and dashes (slice 30) ---------------------------------------------------------------


@pytest.mark.parametrize("char", ["\u2011", "\u2013"], ids=["nb-hyphen", "en-dash"])
def test_an_entity_written_with_another_hyphen_in_an_unread_field_is_reported(char: str) -> None:
    mapping = _mapping(("PERSON", "Ana-María López"), ("PERSON", "Juan Ruiz"))
    body = {
        "messages": [{"role": "user", "content": "[PERSON_1]"}],
        "x_note": f"Ana{char}María López",
    }
    assert audit_outbound(body, mapping, min_length=3).leaked_entities == 1


def test_an_entity_detected_with_a_dash_is_reported_where_it_is_written_with_a_hyphen() -> None:
    mapping = _mapping(("NATIONAL_ID", "078\u201305\u20131120"))
    assert audit_outbound({"x_note": "SSN 078-05-1120"}, mapping, min_length=3).leaked_entities == 1


@pytest.mark.parametrize("text", ["Ana María López", "Ana Ruiz-López", "SSN 078-05-1121"])
def test_hyphens_and_dashes_without_an_entity_are_not_reported(text: str) -> None:
    mapping = _mapping(("PERSON", "Ana-María López"), ("NATIONAL_ID", "078\u201305\u20131120"))
    assert audit_outbound({"x_note": text}, mapping, min_length=3).leaked_entities == 0


# Invisible characters (slice 31) -----------------------------------------------------------


@pytest.mark.parametrize("char", ["\u200b", "\u200e"], ids=["zero-width-space", "lrm"])
@pytest.mark.parametrize(
    ("entity", "written"),
    [
        (("PERSON", "Ana María López"), "Ana María Ló{}pez"),
        (("CREDIT_CARD", "4111 1111 1111 1111"), "4111 11{}11 1111 1111"),
    ],
    ids=["person", "card"],
)
def test_an_entity_with_an_invisible_character_inside_in_an_unread_field_is_reported(
    entity: tuple[str, str], written: str, char: str
) -> None:
    mapping = _mapping(entity, ("PERSON", "Juan Ruiz"))
    body = {"messages": [{"role": "user", "content": "[X]"}], "x_note": written.format(char)}
    assert audit_outbound(body, mapping, min_length=3).leaked_entities == 1
    clean = {"messages": [{"role": "user", "content": "[X]"}], "x_note": "nothing here"}
    assert audit_outbound(clean, mapping, min_length=3).leaked_entities == 0


# Other forms of digits and letters (slice 33) ---------------------------------------------


@pytest.mark.parametrize(
    ("entity", "written", "unrelated"),
    [
        (
            ("PERSON", "Ana María López"),
            mathematical("Ana María López", MATH_BOLD),
            mathematical("Nada que ver", MATH_BOLD),
        ),
        (
            ("CREDIT_CARD", "4111 1111 1111 1111"),
            digits_in(DIGIT_FORMS["arabic-indic"], "4111 1111 1111 1111"),
            digits_in(DIGIT_FORMS["arabic-indic"], "Pedido 2024"),
        ),
    ],
    ids=["person", "card"],
)
def test_an_entity_written_in_another_form_in_an_unread_field_is_reported(
    entity: tuple[str, str], written: str, unrelated: str
) -> None:
    mapping = _mapping(entity, ("PERSON", "Juan Ruiz"))
    body = {"messages": [{"role": "user", "content": "[X]"}], "x_note": written}
    assert audit_outbound(body, mapping, min_length=3).leaked_entities == 1
    clean = {"messages": [{"role": "user", "content": "[X]"}], "x_note": unrelated}
    assert audit_outbound(clean, mapping, min_length=3).leaked_entities == 0


# A + for a space in a URL query or a form body (slice 34) ------------------------------------


def test_an_iban_written_with_plus_in_a_query_or_in_prose_in_an_unread_field_is_reported() -> None:
    mapping = _mapping(("IBAN", "ES91 2100 0418 4502 0005 1332"))
    url = "https://example.com/pay?iban=ES91+2100+0418+4502+0005+1332&ok=1"
    assert audit_outbound({"x_note": url}, mapping, min_length=3).leaked_entities == 1
    prose = "Datos: ES91+2100+0418+4502+0005+1332 gracias"
    assert audit_outbound({"x_note": prose}, mapping, min_length=3).leaked_entities == 1


# A + between the words of a term (slice 36) ---------------------------------------------------


def test_a_person_written_with_plus_between_words_in_an_unread_field_is_reported() -> None:
    mapping = _mapping(("PERSON", "Juan Ruiz Gil"))
    result = audit_outbound({"x_note": "Ask Juan+Ruiz+Gil today"}, mapping, min_length=3)
    assert result.leaked_entities == 1


# A backslash before punctuation or a space (slice 48) ---------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "^ana" + chr(92) + ".vidal@example" + chr(92) + ".org$",
        "ana.vidal" + chr(92) * 2 + "@example.org",
        "ana.vidal%5C@example.org",
    ],
    ids=["regular-expression", "nested", "percent-escaped-backslash"],
)
def test_an_entity_written_with_backslashes_in_an_unread_field_is_reported(text: str) -> None:
    mapping = Mapping()
    mapping.assign("EMAIL", "ana.vidal@example.org")
    assert audit_outbound({"pattern": text}, mapping, min_length=3).leaked_types == ("EMAIL",)
    assert audit_outbound({text: 1}, mapping, min_length=3).leaked_types == ("EMAIL",)


def test_an_entity_that_only_a_kept_backslash_bounds_is_reported() -> None:
    mapping = Mapping()
    mapping.assign("ORG", "Quintanova")
    text = chr(92) + "nQuintanova" + chr(92) + "_"
    assert audit_outbound([text], mapping, min_length=3).leaked_entities == 1
    # Since slice 49 a `_` with nothing after it bounds a word: here a letter follows it.
    assert audit_outbound([text + "x"], mapping, min_length=3).leaked_entities == 1


# Markdown's marks of emphasis (slice 49) -----------------------------------------------------


@pytest.mark.parametrize("text", ["_Quintanova_", "__quintanova__", "see _Quintanova or_ x"])
def test_an_entity_between_underscores_in_an_unread_field_is_reported(text: str) -> None:
    mapping = _mapping(("ORG", "Quintanova"))
    assert audit_outbound({"x_note": text}, mapping, min_length=3).leaked_types == ("ORG",)


@pytest.mark.parametrize("text", ["cliente_quintanova", "quintanova_id", "x__quintanova__y"])
def test_an_entity_inside_an_identifier_is_not_reported(text: str) -> None:
    mapping = _mapping(("ORG", "Quintanova"))
    assert audit_outbound({"x_note": text}, mapping, min_length=3).leaked_entities == 0
