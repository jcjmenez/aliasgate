import itertools
import json
import re
import string
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Sequence

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import aliasgate.engine as engine_module
from aliasgate.audit import audit_outbound
from aliasgate.common_words import COMMON_WORDS, ROLE_WORDS
from aliasgate.dashes import hyphen_minus
from aliasgate.detectors.dictionary import DictionaryDetector, Term
from aliasgate.detectors.rules import DEFAULT_RULE_TYPES, RuleDetector
from aliasgate.engine import (
    DetectionError,
    PseudonymizedBatch,
    Pseudonymizer,
    _replaced_inside,
    count_unresolved,
    restore,
)
from aliasgate.escapes import Decoded, decode, decodings
from aliasgate.eval.metrics import expected_restoration
from aliasgate.forms import DIGIT_ZEROS, folded
from aliasgate.invisible import visible
from aliasgate.mapping import normalize_key
from aliasgate.names import PARTICLES, TITLES, is_person, name_parts, name_words
from aliasgate.orgs import CONNECTORS, LEGAL_FORMS, OrgWordKind, org_words
from aliasgate.resolve import absorb_overlaps
from aliasgate.terms import build_term_pattern
from aliasgate.types import (
    CREDIT_CARD,
    EMAIL,
    PRIORITY_DICTIONARY,
    PRIORITY_LITERAL,
    PRIORITY_ML,
    PRIORITY_PROPAGATION,
    PRIORITY_RULE,
    Span,
)
from fakes import FailingDetector, WordListDetector
from oracles import propagation_oracle
from test_forms import (
    DIGIT_FORMS,
    ESCAPED_WAYS,
    FORM_VALUES,
    FORM_WAYS,
    MATH_BOLD,
    digits_in,
    form_context,
    full_width,
    ligatures,
    mathematical,
)
from test_invisible import REPRODUCED

WORDS = {"Alice": "PERSON", "Bob": "PERSON", "ACME": "ORG"}


def _engine(**kwargs: object) -> Pseudonymizer:
    return Pseudonymizer([WordListDetector(WORDS)], **kwargs)  # type: ignore[arg-type]


def _texts(texts: list[str], **kwargs: object) -> tuple[str, ...]:
    return _engine(**kwargs).pseudonymize(texts).texts


def _restored(batch: PseudonymizedBatch) -> list[str]:
    return [restore(text, batch.mapping) for text in batch.texts]


class _ScriptedDetector:
    def __init__(self, spans: list[object], name: str = "scripted") -> None:
        self.name = name
        self._spans = spans

    def detect(self, text: str) -> list[Span]:
        return self._spans  # type: ignore[return-value]


def _person(start: int, end: int) -> Span:
    return Span(start, end, "PERSON", 0.9, "scripted", PRIORITY_ML)


def test_detected_values_become_numbered_placeholders() -> None:
    assert _texts(["Alice met Bob at ACME."]) == ("[PERSON_1] met [PERSON_2] at [ORG_1].",)


def test_the_same_value_twice_in_one_text_gets_the_same_placeholder() -> None:
    assert _texts(["Alice called Alice."]) == ("[PERSON_1] called [PERSON_1].",)


def test_the_same_value_in_two_texts_gets_the_same_placeholder_numbered_in_batch_order() -> None:
    assert _texts(["Bob called.", "Alice called Bob."]) == (
        "[PERSON_1] called.",
        "[PERSON_2] called [PERSON_1].",
    )


def test_propagation_replaces_undetected_case_variants() -> None:
    assert _texts(["Alice called.", "alice called again."]) == (
        "[PERSON_1] called.",
        "[PERSON_1] called again.",
    )


def test_propagation_respects_word_boundaries() -> None:
    assert _texts(["Alice and Alicent", "ALICE_X, xalice"]) == (
        "[PERSON_1] and Alicent",
        "ALICE_X, xalice",
    )


def test_without_propagation_undetected_variants_stay() -> None:
    assert _texts(["Alice called.", "alice called again."], propagate=False) == (
        "[PERSON_1] called.",
        "alice called again.",
    )


def test_short_entities_are_replaced_where_detected_but_not_propagated() -> None:
    detector = WordListDetector({"Al": "PERSON"})
    assert Pseudonymizer([detector]).pseudonymize(["Al met al."]).texts == ("[PERSON_1] met al.",)
    assert Pseudonymizer([detector], min_propagation_length=2).pseudonymize(
        ["Al met al."]
    ).texts == ("[PERSON_1] met [PERSON_1].",)


@pytest.mark.parametrize("length", [0, -1])
def test_min_propagation_length_below_one_is_rejected(length: int) -> None:
    with pytest.raises(ValueError, match="min_propagation_length"):
        _engine(min_propagation_length=length)


def test_longest_canonical_surface_is_propagated_first() -> None:
    detector = WordListDetector({"Juan Pérez García": "PERSON", "Juan Pérez": "PERSON"})
    texts = ["Juan Pérez García firmó.", "Juan Pérez llamó.", "juan pérez garcía respondió."]
    assert Pseudonymizer([detector]).pseudonymize(texts).texts == (
        "[PERSON_1] firmó.",
        "[PERSON_2] llamó.",
        "[PERSON_1] respondió.",
    )


def test_longest_first_does_not_depend_on_numbering() -> None:
    detector = WordListDetector({"Juan Pérez García": "PERSON", "Juan Pérez": "PERSON"})
    texts = ["Juan Pérez llamó.", "Juan Pérez García firmó.", "juan  pérez\ngarcía respondió."]
    assert Pseudonymizer([detector]).pseudonymize(texts).texts == (
        "[PERSON_1] llamó.",
        "[PERSON_2] firmó.",
        "[PERSON_2] respondió.",
    )


def test_propagation_never_adds_entities_or_changes_numbering() -> None:
    texts = ["alice and bob", "Bob met Alice", "ALICE, BOB"]
    propagated = _engine().pseudonymize(texts)
    plain = _engine(propagate=False).pseudonymize(texts)
    assert propagated.mapping.entities() == plain.mapping.entities()
    assert [entity.placeholder for entity in plain.mapping.entities()] == [
        "[PERSON_1]",
        "[PERSON_2]",
    ]
    assert propagated.texts == (
        "[PERSON_2] and [PERSON_1]",
        "[PERSON_1] met [PERSON_2]",
        "[PERSON_2], [PERSON_1]",
    )


@pytest.mark.parametrize("allow_list", [["ACME"], ["  acme "], ["Acme", "ACME"]])
def test_allow_listed_terms_stay_in_place(allow_list: list[str]) -> None:
    assert _texts(["ACME and acme hired Alice."], allow_list=allow_list) == (
        "ACME and acme hired [PERSON_1].",
    )


def test_allow_list_never_drops_placeholder_literals() -> None:
    batch = _engine(allow_list=["[PERSON_1]", "[person_1]"]).pseudonymize(["[PERSON_1]"])
    assert batch.texts == ("[LITERAL_1]",)


def test_placeholder_literal_in_the_input_is_pseudonymised_and_restored() -> None:
    batch = _engine().pseudonymize(["Use [PERSON_1] for Alice"])
    assert batch.texts == ("Use [LITERAL_1] for [PERSON_1]",)
    assert _restored(batch) == ["Use [PERSON_1] for Alice"]


def test_literals_are_exact_and_restore_byte_for_byte() -> None:
    texts = ["[PERSON_1] and [person_1]", "\\[org 2\\] then [ ORG_2 ]"]
    batch = _engine().pseudonymize(texts)
    assert batch.texts == ("[LITERAL_1] and [LITERAL_2]", "[LITERAL_3] then [LITERAL_4]")
    assert _restored(batch) == texts


def test_literals_are_not_propagated() -> None:
    texts = ["[ PERSON_1 ]", "[\nPERSON_1\n]"]
    batch = _engine().pseudonymize(texts)
    assert batch.texts == ("[LITERAL_1]", "[\nPERSON_1\n]")


def test_propagation_does_not_reach_into_literals() -> None:
    batch = _engine().pseudonymize(["Alice", "[alice 1] and alice"])
    assert batch.texts == ("[PERSON_1]", "[LITERAL_1] and [PERSON_1]")
    assert _restored(batch) == ["Alice", "[alice 1] and Alice"]


@pytest.mark.parametrize(
    "text", ["\\Alice", "\\Alice\\", "\\[Alice\\]", "[Alice]", "\\\\[PERSON_1\\]"]
)
def test_backslashes_and_brackets_around_values_round_trip(text: str) -> None:
    batch = _engine().pseudonymize([text])
    assert _restored(batch) == [text]


def test_first_occurrence_decides_the_entity_type() -> None:
    detectors = [
        WordListDetector({"ACME": "ORG"}),
        WordListDetector({"Acme": "PERSON"}, name="other"),
    ]
    batch = Pseudonymizer(detectors).pseudonymize(["ACME", "Acme"])
    assert batch.texts == ("[ORG_1]", "[ORG_1]")
    assert _restored(batch) == ["ACME", "ACME"]


def test_whitespace_only_spans_are_dropped() -> None:
    detector = _ScriptedDetector([_person(5, 8)])
    assert Pseudonymizer([detector]).pseudonymize(["Alice   Bob"]).texts == ("Alice   Bob",)


def test_failing_detector_raises_detection_error_without_text() -> None:
    engine = Pseudonymizer([WordListDetector(WORDS), FailingDetector()])
    with pytest.raises(DetectionError) as excinfo:
        engine.pseudonymize(["Alice Johnson lives at juan.perez@example.com"])
    message = str(excinfo.value)
    assert "failing" in message
    assert "Alice" not in message
    assert "example.com" not in message
    assert excinfo.value.detector_name == "failing"
    assert isinstance(excinfo.value.__cause__, RuntimeError)


@pytest.mark.parametrize(
    "spans",
    [[_person(0, 99)], ["not a span"], [None]],
    ids=["out-of-range", "not-a-span", "none"],
)
def test_detector_returning_an_invalid_span_raises_detection_error(spans: list[object]) -> None:
    with pytest.raises(DetectionError, match="scripted") as excinfo:
        Pseudonymizer([_ScriptedDetector(spans)]).pseudonymize(["Alice"])
    assert "Alice" not in str(excinfo.value)


def test_empty_batch_and_empty_strings() -> None:
    empty = _engine().pseudonymize([])
    assert empty.texts == ()
    assert len(empty.mapping) == 0
    assert _texts(["", "Alice", ""]) == ("", "[PERSON_1]", "")


def test_pseudonymize_is_deterministic() -> None:
    texts = ["Alice met Bob at ACME.", "acme, alice, [PERSON_1]"]
    first, second = _engine().pseudonymize(texts), _engine().pseudonymize(texts)
    assert first.texts == second.texts
    assert first.mapping.entities() == second.mapping.entities()


def test_detectors_may_be_any_sequence_and_texts_any_sequence() -> None:
    engine = Pseudonymizer((WordListDetector(WORDS),))
    assert engine.pseudonymize(("Alice",)).texts == ("[PERSON_1]",)


# Property tests -------------------------------------------------------------------------------

_TOKENS = st.sampled_from(
    [
        "Alice", "Bob", "ACME", "alice", "ALICE", "bob", "acme", "Acme",
        "[", "]", "\\", "_", " ", "  ", "\n", "\t", "1", "0", "9",
        "PERSON", "person", "ORG", "LITERAL", "x", ".", "-",
    ]
)  # fmt: skip
_TEXT = st.lists(_TOKENS, max_size=14).map("".join)
_BATCH = st.lists(_TEXT, max_size=4)
_PROPERTY = settings(max_examples=300, deadline=None)


@_PROPERTY
@given(_BATCH)
def test_round_trip_without_propagation_restores_the_exact_input(texts: list[str]) -> None:
    batch = _engine(propagate=False).pseudonymize(texts)
    assert _restored(batch) == texts


@_PROPERTY
@given(_BATCH)
def test_round_trip_with_propagation_renders_variants_as_the_canonical_surface(
    texts: list[str],
) -> None:
    batch = _engine().pseudonymize(texts)
    assert _restored(batch) == propagation_oracle(texts, batch)


@_PROPERTY
@given(_BATCH)
def test_no_detected_surface_remains_in_the_output(texts: list[str]) -> None:
    batch = _engine().pseudonymize(texts)
    for entity in batch.mapping.entities():
        if entity.entity_type != "LITERAL" and len(entity.key) >= 3:
            pattern = build_term_pattern(entity.surface)
            assert not any(pattern.search(text) for text in batch.texts)


@_PROPERTY
@given(_BATCH, _BATCH)
def test_appending_texts_keeps_earlier_entities_and_texts(
    first: list[str], appended: list[str]
) -> None:
    short = _engine(propagate=False).pseudonymize(first)
    long = _engine(propagate=False).pseudonymize(first + appended)
    assert long.texts[: len(first)] == short.texts
    for entity in short.mapping.entities():
        assert long.mapping.get(entity.key) == entity
    with_propagation = _engine().pseudonymize(first + appended)
    for entity in _engine().pseudonymize(first).mapping.entities():
        assert with_propagation.mapping.get(entity.key) == entity


def test_stats_count_replaced_occurrences_by_entity_type_and_source() -> None:
    engine = Pseudonymizer([WordListDetector({"Alice": "PERSON"}, name="words")])
    batch = engine.pseudonymize(["Alice met alice.", "ALICE and [PERSON_1]", "nobody"])
    assert dict(batch.stats.entities_by_type_and_source) == {
        ("PERSON", "words"): 1,
        ("PERSON", "propagation"): 2,
        ("LITERAL", "literal"): 1,
    }


def test_stats_use_the_entity_type_of_the_first_occurrence() -> None:
    first = WordListDetector({"Alice": "PERSON"}, name="first")
    second = WordListDetector({"ALICE": "ORG"}, name="second")
    batch = Pseudonymizer([first, second], propagate=False).pseudonymize(["Alice", "x ALICE"])
    assert batch.texts == ("[PERSON_1]", "x [PERSON_1]")
    assert dict(batch.stats.entities_by_type_and_source) == {
        ("PERSON", "first"): 1,
        ("PERSON", "second"): 1,
    }


def test_stats_time_every_detector_including_the_literal_one() -> None:
    engine = Pseudonymizer(
        [WordListDetector(WORDS, name="words"), WordListDetector({}, name="empty")]
    )
    seconds = engine.pseudonymize(["Alice", "Bob"]).stats.detector_seconds
    assert set(seconds) == {"literal", "words", "empty"}
    assert all(value >= 0.0 for value in seconds.values())


def test_stats_of_an_empty_batch_are_empty_counts() -> None:
    batch = _engine().pseudonymize([])
    assert dict(batch.stats.entities_by_type_and_source) == {}
    assert set(batch.stats.detector_seconds) == {"literal", "fake"}


def test_the_detectors_are_exposed_in_the_order_they_run() -> None:
    words = WordListDetector(WORDS)
    detectors = Pseudonymizer([words]).detectors
    assert [detector.name for detector in detectors] == ["literal", "fake"]
    assert detectors[1] is words


# analyze (slice 11) ---------------------------------------------------------------------------


def test_analyze_returns_the_final_spans_of_each_text_without_replacing() -> None:
    engine = Pseudonymizer([WordListDetector({"Alice": "PERSON", "ACME": "ORG"}, name="words")])
    assert engine.analyze(["Alice joined ACME.", "alice left"]) == [
        [
            Span(0, 5, "PERSON", 0.9, "words", PRIORITY_ML),
            Span(13, 17, "ORG", 0.9, "words", PRIORITY_ML),
        ],
        [Span(0, 5, "PERSON", 1.0, "propagation", PRIORITY_PROPAGATION)],
    ]


def test_analyze_without_propagation_reports_only_detected_spans() -> None:
    assert _engine(propagate=False).analyze(["Alice and alice"]) == [
        [Span(0, 5, "PERSON", 0.9, "fake", PRIORITY_ML)]
    ]


def test_analyze_reports_placeholder_literals_and_drops_allow_listed_values() -> None:
    spans = _engine(allow_list=["ACME"]).analyze(["[PERSON_1] at ACME"])
    assert spans == [[Span(0, 10, "LITERAL", 1.0, "literal", PRIORITY_LITERAL)]]


def test_analyze_spans_carry_the_type_of_their_entity() -> None:
    first = WordListDetector({"Alice": "PERSON"}, name="first")
    second = WordListDetector({"ALICE": "ORG"}, name="second")
    engine = Pseudonymizer([first, second], propagate=False)
    assert engine.analyze(["Alice", "x ALICE"]) == [
        [Span(0, 5, "PERSON", 0.9, "first", PRIORITY_ML)],
        [Span(2, 7, "PERSON", 0.9, "second", PRIORITY_ML)],
    ]


def test_analyze_of_an_empty_batch_is_empty() -> None:
    assert _engine().analyze([]) == []
    assert _engine().analyze([""]) == [[]]


def test_analyze_fails_closed_like_pseudonymize() -> None:
    with pytest.raises(DetectionError):
        Pseudonymizer([FailingDetector()]).analyze(["Alice"])


@_PROPERTY
@given(_BATCH, st.booleans())
def test_pseudonymize_replaces_exactly_the_spans_that_analyze_reports(
    texts: list[str], propagate: bool
) -> None:
    engine = _engine(propagate=propagate)
    batch = engine.pseudonymize(texts)
    analyzed = engine.analyze(texts)
    for text, spans, output in zip(texts, analyzed, batch.texts, strict=True):
        assert spans == sorted(spans, key=lambda span: span.start)
        pattern, position = [], 0
        for span in spans:
            pattern.append(re.escape(text[position : span.start]))
            pattern.append(rf"\[{span.entity_type}_[1-9][0-9]*\]")
            position = span.end
        pattern.append(re.escape(text[position:]))
        assert re.fullmatch("".join(pattern), output)
    counts = Counter((span.entity_type, span.source) for spans in analyzed for span in spans)
    assert dict(batch.stats.entities_by_type_and_source) == dict(counts)


# Dictionary aliases and variant placeholders (slice 13) --------------------------------------

ALIASED = [Term("ACME Corporation", "ORG", ("ACME",)), Term("Globex S.L.", "ORG", ("Globex",))]


def _aliased(**kwargs: object) -> Pseudonymizer:
    return Pseudonymizer([DictionaryDetector(ALIASED)], **kwargs)  # type: ignore[arg-type]


def test_a_term_and_its_alias_share_a_number_and_restore_as_written() -> None:
    texts = ["ACME Corporation signed.", "ACME paid."]
    batch = _aliased().pseudonymize(texts)
    assert batch.texts == ("[ORG_1] signed.", "[ORG_1_B] paid.")
    assert _restored(batch) == texts


def test_the_first_surface_seen_has_no_letter_even_when_it_is_the_alias() -> None:
    texts = ["ACME paid.", "ACME Corporation signed."]
    batch = _aliased().pseudonymize(texts)
    assert batch.texts == ("[ORG_1] paid.", "[ORG_1_B] signed.")
    assert _restored(batch) == texts


def test_a_case_variant_of_an_alias_restores_as_the_first_form_of_that_alias() -> None:
    batch = _aliased().pseudonymize(["ACME Corporation and ACME.", "Acme again."])
    assert batch.texts == ("[ORG_1] and [ORG_1_B].", "[ORG_1_B] again.")
    assert _restored(batch) == ["ACME Corporation and ACME.", "ACME again."]


def test_propagation_gives_a_variants_placeholder_to_an_occurrence_the_detector_missed() -> None:
    detector = WordListDetector(
        {"ACME Corporation": "ORG", "ACME": "ORG"},
        links={"ACME Corporation": "fake:1", "ACME": "fake:1"},
    )
    batch = Pseudonymizer([detector]).pseudonymize(["ACME Corporation hired ACME.", "acme paid."])
    assert batch.texts == ("[ORG_1] hired [ORG_1_B].", "[ORG_1_B] paid.")
    assert _restored(batch) == ["ACME Corporation hired ACME.", "ACME paid."]


def test_two_entries_give_two_families() -> None:
    batch = _aliased().pseudonymize(["ACME Corporation and ACME met Globex.", "Globex S.L. left."])
    assert batch.texts == ("[ORG_1] and [ORG_1_B] met [ORG_2].", "[ORG_2_B] left.")


def test_an_allow_listed_alias_stays_in_place_while_its_term_is_replaced() -> None:
    assert _aliased(allow_list=["ACME"]).pseudonymize(["ACME Corporation and ACME."]).texts == (
        "[ORG_1] and ACME.",
    )


def test_a_variant_placeholder_in_the_input_becomes_a_literal_and_is_restored() -> None:
    texts = ["Use [ORG_1_B] for ACME", "and [org 1 c]"]
    batch = _aliased().pseudonymize(texts)
    assert batch.texts == ("Use [LITERAL_1] for [ORG_1]", "and [LITERAL_2]")
    assert _restored(batch) == texts


def test_a_model_answer_with_both_variants_restores_both_surfaces() -> None:
    batch = _aliased().pseudonymize(["ACME Corporation signed.", "ACME paid."])
    answer = "[ORG_1_B] paid [ORG_1], then [org 1 b] and [ORG_1_F]."
    assert restore(answer, batch.mapping) == (
        "ACME paid ACME Corporation, then ACME and [ORG_1_F]."
    )
    assert count_unresolved(answer, batch.mapping) == 1


def test_analyze_returns_dictionary_spans_with_their_link() -> None:
    assert _aliased().analyze(["ACME Corporation and ACME", "acme corporation"]) == [
        [
            Span(0, 16, "ORG", 1.0, "dictionary", PRIORITY_DICTIONARY, "dictionary:1"),
            Span(21, 25, "ORG", 1.0, "dictionary", PRIORITY_DICTIONARY, "dictionary:1"),
        ],
        [Span(0, 16, "ORG", 1.0, "dictionary", PRIORITY_DICTIONARY, "dictionary:1")],
    ]


def test_propagated_spans_carry_no_link() -> None:
    detector = WordListDetector({"ACME": "ORG"}, links={"ACME": "fake:1"})
    assert Pseudonymizer([detector]).analyze(["ACME", "acme"]) == [
        [Span(0, 4, "ORG", 0.9, "fake", PRIORITY_ML, "fake:1")],
        [Span(0, 4, "ORG", 1.0, "propagation", PRIORITY_PROPAGATION)],
    ]


def test_a_linked_surface_never_joins_an_unlinked_entity() -> None:
    detectors = [
        WordListDetector({"ACME": "ORG"}, name="plain"),
        WordListDetector(
            {"ACME Corporation": "ORG"}, name="linked", links={"ACME Corporation": "x:1"}
        ),
    ]
    batch = Pseudonymizer(detectors).pseudonymize(["ACME", "ACME Corporation"])
    assert batch.texts == ("[ORG_1]", "[ORG_2]")


_LINKED_WORDS = {
    "Alice": "PERSON",
    "Ally": "PERSON",
    "Alicia": "PERSON",
    "Bob": "PERSON",
    "ACME": "ORG",
    "Acme Corp": "ORG",
    "ACME Inc": "ORG",
    "Initech": "ORG",
}
_LINKS = {
    "Alice": "fake:1",
    "Ally": "fake:1",
    "Alicia": "fake:1",
    "ACME": "fake:2",
    "Acme Corp": "fake:2",
    "ACME Inc": "fake:2",
}
_LINKS_WITH_SHARED_ID = {**_LINKS, "Initech": "fake:1"}
# Whole words come with a trailing space, so that most texts hold several detected surfaces and
# the linked ones become variants; the other tokens build placeholder-shaped text and partial
# words.
_LINKED_WORD_TOKENS = st.sampled_from(
    [
        "Alice ", "Ally ", "Alicia ", "Bob ", "ACME ", "Acme Corp ", "ACME Inc ", "Initech ",
        "alice ", "ally ", "ALLY ", "acme ", "acme corp ", "initech ",
    ]
)  # fmt: skip
_LINKED_OTHER_TOKENS = st.sampled_from(
    [
        "Acme", "Corp", "Ally", "[", "]", "\\", "_", " ", "\n", "1", "2", "B", "b", "C",
        "PERSON", "ORG", "LITERAL", "x", ".",
    ]
)  # fmt: skip
_LINKED_TOKENS = st.one_of(
    _LINKED_WORD_TOKENS, _LINKED_WORD_TOKENS, _LINKED_WORD_TOKENS, _LINKED_OTHER_TOKENS
)
_LINKED_BATCH = st.lists(
    st.lists(_LINKED_TOKENS, min_size=2, max_size=16).map("".join), min_size=1, max_size=4
)


def _linked(**kwargs: object) -> Pseudonymizer:
    detector = WordListDetector(_LINKED_WORDS, links=_LINKS_WITH_SHARED_ID)
    return Pseudonymizer([detector], **kwargs)  # type: ignore[arg-type]


@_PROPERTY
@given(_LINKED_BATCH)
def test_round_trip_with_linked_spans_restores_the_exact_input(texts: list[str]) -> None:
    batch = _linked(propagate=False).pseudonymize(texts)
    assert _restored(batch) == texts


@_PROPERTY
@given(_LINKED_BATCH)
def test_no_linked_surface_remains_in_the_output(texts: list[str]) -> None:
    batch = _linked().pseudonymize(texts)
    for entity in batch.mapping.entities():
        if entity.entity_type != "LITERAL" and len(entity.key) >= 3:
            pattern = build_term_pattern(entity.surface)
            assert not any(pattern.search(text) for text in batch.texts)


@_PROPERTY
@given(_LINKED_BATCH, _LINKED_BATCH, st.booleans())
def test_appending_texts_keeps_every_placeholder_variant_and_surface(
    first: list[str], appended: list[str], propagate: bool
) -> None:
    short = _linked(propagate=propagate).pseudonymize(first)
    long = _linked(propagate=propagate).pseudonymize(first + appended)
    if not propagate:
        assert long.texts[: len(first)] == short.texts
    for entity in short.mapping.entities():
        kept = long.mapping.get(entity.key)
        assert kept == entity
        assert kept is not None
        assert (kept.placeholder, kept.variant, kept.surface) == (
            entity.placeholder,
            entity.variant,
            entity.surface,
        )


def test_with_url_enabled_a_url_holding_an_email_is_replaced_whole() -> None:
    text = (
        "Reset at https://example.com/r?u=juan.perez@example.com "
        "or write to juan.perez@example.com."
    )
    engine = Pseudonymizer([RuleDetector(enabled_types=DEFAULT_RULE_TYPES | {"URL"})])
    batch = engine.pseudonymize([text])
    # Propagation of the email does not reach inside the URL: the URL span has the higher
    # priority.
    assert batch.texts == ("Reset at [URL_1] or write to [EMAIL_1].",)
    assert restore(batch.texts[0], batch.mapping) == text


# A URL absorbs the spans that overlap it (slice 25) ------------------------------------------

_GLOBEX = Term("Globex S.L.", "ORG", ("Globex",))
_URL_WITH_ALIAS = "See https://crm.example.com/Globex/contacts?email=ana.lopez@example.org now"


def _with_url(*, url: bool = True) -> Pseudonymizer:
    types = DEFAULT_RULE_TYPES | {"URL"} if url else DEFAULT_RULE_TYPES
    return Pseudonymizer([DictionaryDetector([_GLOBEX]), RuleDetector(enabled_types=types)])


def test_a_url_holding_a_dictionary_alias_and_an_email_is_replaced_whole() -> None:
    engine = _with_url()
    batch = engine.pseudonymize([_URL_WITH_ALIAS])
    assert batch.texts == ("See [URL_1] now",)
    # Since slice 44 (decision 3, approved by the maintainer) the values inside the URL are
    # entities without an occurrence.
    assert [(entity.entity_type, entity.surface) for entity in batch.mapping.entities()] == [
        ("URL", "https://crm.example.com/Globex/contacts?email=ana.lopez@example.org"),
        ("ORG", "Globex"),
        ("EMAIL", "ana.lopez@example.org"),
    ]
    (spans,) = engine.analyze([_URL_WITH_ALIAS])
    assert [(span.entity_type, span.score, span.source, span.priority) for span in spans] == [
        ("URL", 0.9, "rules", PRIORITY_RULE)
    ]
    assert restore(batch.texts[0], batch.mapping) == _URL_WITH_ALIAS


def test_a_url_and_a_phone_that_goes_on_after_it_are_replaced_as_one_url() -> None:
    text = "Call https://example.com/call/+34 612 345 678 today"
    batch = _with_url().pseudonymize([text])
    assert batch.texts == ("Call [URL_1] today",)
    assert restore(batch.texts[0], batch.mapping) == text


def test_a_placeholder_looking_text_inside_a_url_is_restored_byte_for_byte() -> None:
    text = "https://crm.example.com/[PERSON_1]/x"
    batch = _with_url().pseudonymize([text])
    assert batch.texts == ("[URL_1]/x",)
    assert [(entity.entity_type, entity.surface) for entity in batch.mapping.entities()] == [
        ("URL", "https://crm.example.com/[PERSON_1]")
    ]
    assert restore(batch.texts[0], batch.mapping) == text


# A URL password written again after the URL (slice 44) -----------------------------------------

# A synthetic password, assembled so that no URL with credentials is written in the source.
_URL_PASSWORD = "Zq7v" + "Px3L" + "m9Kd"
_AGAIN = "Authentication failed for password {} (code 28P01)"


def _url_again(url: str, password: str, engine: Pseudonymizer | None = None) -> list[str]:
    """The URL and the password written again, as the engine sends them; both restore."""
    batch = (engine or Pseudonymizer([RuleDetector()])).pseudonymize([url, _AGAIN.format(password)])
    assert _restored(batch) == [url, _AGAIN.format(password)]
    assert all(password not in text for text in batch.texts)
    return list(batch.texts)


@pytest.mark.parametrize("mark", ["#", "/", "?"])
def test_a_url_password_with_a_delimiter_is_replaced_where_it_is_written_again(mark: str) -> None:
    password = "Zq7vPx3L" + mark + "m9Kd"
    url = "https://app:" + password + "@db.example.com/api"
    assert _url_again(url, password) == [
        "https://app:[SECRET_1]/api",
        _AGAIN.format("[SECRET_2]"),
    ]


@pytest.mark.parametrize(
    ("rest", "expected"),
    [
        ("db.example.com/i?to=ana.vidal@example.org", "https://app:[SECRET_1]"),
        ("localhost/u/@ana", "https://app:[SECRET_1]@ana"),
    ],
    ids=["query", "path"],
)
def test_a_url_password_before_a_later_at_is_replaced_where_it_is_written_again(
    rest: str, expected: str
) -> None:
    url = "https://app:" + _URL_PASSWORD + "@" + rest
    assert _url_again(url, _URL_PASSWORD) == [expected, _AGAIN.format("[SECRET_2]")]


@pytest.mark.parametrize(
    ("user", "host", "expected"),
    [
        ("ana.vidal@example.org", "mail:587", "smtp://[EMAIL_1]:[SECRET_1]@mail:587"),
        (
            "ana.vidal@example.org",
            "mail.example.com:587",
            "smtp://[EMAIL_1]:[SECRET_1]@mail.example.com:587",
        ),
        ("app@myserver", "localhost:5432", "smtp://app@myserver:[SECRET_1]@localhost:5432"),
    ],
)
def test_a_url_password_after_a_user_with_an_at_is_replaced_where_it_is_written_again(
    user: str, host: str, expected: str
) -> None:
    url = "smtp://" + user + ":" + _URL_PASSWORD + "@" + host
    assert _url_again(url, _URL_PASSWORD) == [expected, _AGAIN.format("[SECRET_1]")]


@pytest.mark.parametrize(
    ("url", "value", "placeholder"),
    [
        ("https://app:" + _URL_PASSWORD + "@db.example.com/api", _URL_PASSWORD, "[SECRET_1]"),
        (
            "https://api.example.com/v1/items?api_key=" + "9f3c" * 10 + "&q=x",
            "9f3c" * 10,
            "[SECRET_1]",
        ),
        ("https://hr.example.com/employee?ssn=078051120&tab=1", "078051120", "[NATIONAL_ID_1]"),
    ],
    ids=["password", "query-key", "ssn"],
)
def test_with_url_enabled_a_value_inside_a_url_is_replaced_where_it_is_written_again(
    url: str, value: str, placeholder: str
) -> None:
    assert _url_again(url, value, _with_url()) == ["[URL_1]", _AGAIN.format(placeholder)]


_OTHER_PASSWORD = "Xr4w" + "Nq8T" + "b2Hs"


@pytest.mark.parametrize(
    ("url", "password"),
    [
        (
            "amqp://guest@rabbit1.example.org;amqp://app:" + _URL_PASSWORD + "@h2.example.org",
            _URL_PASSWORD,
        ),
        (
            "amqp://guest@h1.example.org:5672;amqp://app:" + _URL_PASSWORD + "@h2.example.org:5672",
            _URL_PASSWORD,
        ),
        (
            "amqp://app:" + _URL_PASSWORD + "@h1.example.org;amqp://app:" + _OTHER_PASSWORD + "@h2",
            _OTHER_PASSWORD,
        ),
        ("https://app:Zq7vPx3L#m9Kd@db.example.com/i?to=ana.vidal@example.org", "Zq7vPx3L#m9Kd"),
        (
            "amqp://guest@h1.example.org" + chr(0x548C) + "amqp://app:" + _URL_PASSWORD + "@h2",
            _URL_PASSWORD,
        ),
        ("redis://cache1.example.org;redis://app:" + _URL_PASSWORD + "@cache2", _URL_PASSWORD),
        ("postgres://app:2024-Spring@db.example.com/app", "2024-Spring"),
        ("smb://CORP;ana:" + _URL_PASSWORD + "@fs.example.org/share", _URL_PASSWORD),
        (
            "postgres://app:" + _URL_PASSWORD + "@db.example.com,ana.vidal@example.org",
            _URL_PASSWORD,
        ),
    ],
    ids=[
        "user-with-an-at-then-url",
        "port-then-url",
        "second-password",
        "delimiter-and-a-later-at",
        "joined-without-a-space",
        "list-without-a-user",
        "digits-and-a-hyphen",
        "smb-domain-and-user",
        "address-after-the-host",
    ],
)
def test_a_password_of_a_url_list_or_with_a_later_at_is_replaced_where_it_is_written_again(
    url: str, password: str
) -> None:
    texts = _url_again(url, password)
    assert texts[1] != _AGAIN.format(password)


@pytest.mark.parametrize(
    "text",
    [
        "smtp://relay@example.org:587,ana.vidal@vidal.example.org",
        "https://www.example.org;email:ana.vidal@vidal.example.org",
    ],
    ids=["after-a-port", "after-a-list-separator"],
)
def test_an_address_after_a_port_or_a_list_separator_is_replaced_whole(text: str) -> None:
    batch = Pseudonymizer([RuleDetector()]).pseudonymize([text])
    assert "vidal.example.org" not in batch.texts[0]
    assert _restored(batch) == [text]


def test_a_secret_of_the_rules_that_a_winning_span_covers_stays_an_entity() -> None:
    text = "password=Zq7vPx3Lm9Kd@db.example.com and the rest"
    secret = Span(9, 21, "SECRET", 0.9, "rules", PRIORITY_RULE)
    address = Span(9, 36, EMAIL, 1.0, "rules", PRIORITY_RULE)
    engine = Pseudonymizer([_SpansOf({text: [secret, address]})])
    batch = engine.pseudonymize([text, "Zq7vPx3Lm9Kd again"])
    assert batch.texts == ("password=[EMAIL_1] and the rest", "[SECRET_1] again")
    assert _restored(batch) == [text, "Zq7vPx3Lm9Kd again"]


@pytest.mark.parametrize(
    ("text", "engine"),
    [
        ('{"dsn": "postgres://app:[SECRET_1]@db.example.com/app"}', None),
        ('password="postgres://app:[SECRET_1]@db/app"', None),
        ("See https://app:[SECRET_1]@db.example.com/api", "url"),
        # An escape elsewhere gives a decoded form, which finds the literal a second time.
        ("postgres://app:[SECRET_1]@db.example.com/app caf" + chr(92) + "u00e9", None),
    ],
    ids=["url-password", "named-secret-holding-a-url", "url-enabled", "with-an-escape"],
)
def test_a_placeholder_already_in_a_value_is_no_entity_and_passes_the_audit(
    text: str, engine: str | None
) -> None:
    # A client that keeps placeholders in its history (usage §7) sends them back: the value
    # that holds one is no entity of its own, or the audit would find the placeholder.
    pseudonymizer = _with_url() if engine == "url" else Pseudonymizer([RuleDetector()])
    batch = pseudonymizer.pseudonymize(["DB password=" + _URL_PASSWORD, text])
    assert all(
        entity.entity_type == "LITERAL"
        for entity in batch.mapping.entities()
        if entity.surface == "[SECRET_1]"
    )
    audit = audit_outbound({"texts": list(batch.texts)}, batch.mapping, min_length=3)
    assert audit.leaked_entities == 0


def test_many_urls_in_one_run_give_one_long_reading() -> None:
    # The reading to a run's last @ once per run: once per URL, each URL's reading would be an
    # entity as long as the run, and recording them takes minutes.
    engine = Pseudonymizer([RuleDetector()])
    started = time.perf_counter()
    batch = engine.pseudonymize(["a://b:" * 5_000 + "@h"])
    assert time.perf_counter() - started < 15.0
    assert batch.texts == ("a://b:[SECRET_1]@h",)
    assert len(batch.mapping.entities()) == 1


def test_many_secrets_found_by_their_name_are_resolved_in_linear_time() -> None:
    # Building the set of kept spans once per secret, as a first version did, takes seconds here
    # and minutes at a megabyte.
    engine = Pseudonymizer([RuleDetector()])
    started = time.perf_counter()
    batch = engine.pseudonymize(["pwd=a1;" * 60_000])
    assert time.perf_counter() - started < 15.0
    assert batch.texts[0].count("[SECRET_1]") == 60_000


def test_with_url_enabled_an_ml_span_inside_a_url_is_no_entity() -> None:
    engine = Pseudonymizer(
        [
            WordListDetector({"Quintanova": "ORG"}, priority=PRIORITY_ML),
            RuleDetector(enabled_types=DEFAULT_RULE_TYPES | {"URL"}),
        ]
    )
    url = "https://crm.example.com/Quintanova/report"
    batch = engine.pseudonymize([f"See {url} now"])
    assert batch.texts == ("See [URL_1] now",)
    assert [(entity.entity_type, entity.surface) for entity in batch.mapping.entities()] == [
        ("URL", url)
    ]


class _SpansOf:
    """A detector that reports the given spans for the given texts only."""

    name = "by-text"

    def __init__(self, spans: dict[str, list[Span]]) -> None:
        self._spans = spans

    def detect(self, text: str) -> list[Span]:
        return self._spans.get(text, [])


@pytest.mark.parametrize(
    ("other", "merged"),
    [
        (Span(13, 23, "ORG", 1.0, "dictionary", PRIORITY_DICTIONARY), "[SECRET_1]"),
        (Span(13, 31, EMAIL, 1.0, "rules", PRIORITY_RULE), "[SECRET_1]"),
    ],
    ids=["higher-layer", "same-layer"],
)
def test_a_secret_of_the_rules_that_an_absorption_lengthens_stays_an_entity(
    other: Span, merged: str
) -> None:
    text = "password=Zq7vPx3Lm9Kd and the rest of it"
    secret = Span(9, 21, "SECRET", 1.0, "rules", PRIORITY_RULE)
    engine = Pseudonymizer([_SpansOf({text: [secret, other]})])
    batch = engine.pseudonymize([text, "Zq7vPx3Lm9Kd again"])
    assert batch.texts[1] == "[SECRET_2] again"
    assert ("SECRET", "Zq7vPx3Lm9Kd") in [
        (entity.entity_type, entity.surface) for entity in batch.mapping.entities()
    ]
    assert batch.texts[0].startswith("password=" + merged)


def test_without_the_url_rule_overlapping_values_are_replaced_as_before() -> None:
    batch = _with_url(url=False).pseudonymize(
        [_URL_WITH_ALIAS, "Call https://example.com/call/+34 612 345 678 today"]
    )
    assert batch.texts == (
        "See https://crm.example.com/[ORG_1]/contacts?email=[EMAIL_1] now",
        "Call https://example.com/call/[PHONE_1] today",
    )


# Person name tokens (slice 16)----------------------------------------------------------------

ALICE = "Alice Johnson opened the ticket. Ms. Johnson replied. Alice called."


def _people(*names: str, extra: dict[str, str] | None = None, **kwargs: object) -> Pseudonymizer:
    """An engine whose fake detector finds the given full names, case-sensitively, as PERSON."""
    words = dict.fromkeys(names, "PERSON") | (extra or {})
    options: dict[str, object] = {"person_tokens": True, **kwargs}
    return Pseudonymizer([WordListDetector(words)], **options)  # type: ignore[arg-type]


def test_shorter_forms_of_a_detected_name_become_its_variants_and_restore_as_written() -> None:
    batch = _people("Alice Johnson").pseudonymize([ALICE])
    assert batch.texts == (
        "[PERSON_1] opened the ticket. Ms. [PERSON_1_B] replied. [PERSON_1_C] called.",
    )
    assert _restored(batch) == [ALICE]
    # Neither word is a common word, so both are replaced in lower case too (slice 17).
    assert [(e.surface, e.capitalised) for e in batch.mapping.entities()] == [
        ("Alice Johnson", False),
        ("Johnson", False),
        ("Alice", False),
    ]


def test_the_spanish_first_surname_is_a_variant_of_the_full_name() -> None:
    text = "Juan Pérez García abrió la incidencia. Según el Sr. Pérez, falta la firma."
    batch = _people("Juan Pérez García").pseudonymize([text])
    assert batch.texts == (
        "[PERSON_1] abrió la incidencia. Según el Sr. [PERSON_1_B], falta la firma.",
    )
    assert _restored(batch) == [text]


@pytest.mark.parametrize(
    ("full", "shorter", "text"),
    [
        ("Juan Pérez García", "Pérez", "Juan Pérez García llamó. Pérez pagó."),
        ("Juan Pérez García", "Juan Pérez", "Juan Pérez García llamó. Juan Pérez pagó."),
        ("Alice Johnson", "Dr. Alice Johnson", "Alice Johnson called. Dr. Alice Johnson paid."),
    ],
    ids=["surname", "run", "title"],
)
def test_a_detected_shorter_form_links_instead_of_getting_its_own_number(
    full: str, shorter: str, text: str
) -> None:
    batch = _people(full, shorter).pseudonymize([text])
    entities = batch.mapping.entities()
    assert [(e.surface, e.placeholder, e.capitalised) for e in entities] == [
        (full, "[PERSON_1]", False),
        (shorter, "[PERSON_1_B]", False),
    ]
    assert _restored(batch) == [text]


def test_a_detected_form_that_skips_a_word_does_not_link() -> None:
    batch = _people("Juan Pérez García", "Juan García").pseudonymize(
        ["Juan Pérez García llamó. Juan García pagó."]
    )
    assert batch.texts == ("[PERSON_1] llamó. [PERSON_2] pagó.",)


def test_a_detected_word_of_two_persons_gets_its_own_number() -> None:
    batch = _people("Bob Smith", "Alice Smith", "Smith").pseudonymize(
        ["Bob Smith and Alice Smith called. Smith paid."]
    )
    assert batch.texts == ("[PERSON_1] and [PERSON_2] called. [PERSON_3] paid.",)


def test_a_dictionary_span_with_a_link_keeps_its_group_even_if_it_is_a_persons_word() -> None:
    terms = [Term("Alice Johnson", "PERSON"), Term("Alice", "PERSON", ("Ally",))]
    engine = Pseudonymizer([DictionaryDetector(terms)], person_tokens=True)
    batch = engine.pseudonymize(["Alice Johnson wrote. Alice and Ally called."])
    assert batch.texts == ("[PERSON_1] wrote. [PERSON_2] and [PERSON_2_B] called.",)


def test_a_detected_span_of_another_type_is_never_linked_to_a_person() -> None:
    batch = _people("Alice Johnson", extra={"Johnson": "ORG"}).pseudonymize(
        ["Alice Johnson met Johnson."]
    )
    assert batch.texts == ("[PERSON_1] met [ORG_1].",)


@pytest.mark.parametrize(
    ("full", "surname"),
    [
        ("Dr. Smith", "Smith"),
        ("J. Smith", "Smith"),
        ("Mr Smith", "Smith"),
        ("J. R. Smith", "Smith"),
        ("Sr. Pérez", "Pérez"),
    ],
)
def test_a_name_with_one_name_token_and_a_title_or_an_initial_is_a_person(
    full: str, surname: str
) -> None:
    # Slice 16 left the surname as written (a known gap); slice 17 makes it a variant.
    text = f"{full} called. {surname} wants it."
    batch = _people(full).pseudonymize([text])
    assert batch.texts == ("[PERSON_1] called. [PERSON_1_B] wants it.",)
    assert _restored(batch) == [text]


def test_a_detected_surname_after_a_title_and_surname_links_to_it() -> None:
    batch = _people("Dr. Smith", "Smith").pseudonymize(["Dr. Smith called. Smith wants it."])
    assert [(e.surface, e.placeholder, e.capitalised) for e in batch.mapping.entities()] == [
        ("Dr. Smith", "[PERSON_1]", False),
        ("Smith", "[PERSON_1_B]", False),
    ]


def test_a_name_that_is_also_a_common_word_is_replaced_only_where_capitalised() -> None:
    text = "Rose Brown sent it. Brown says the brown box is damaged."
    batch = _people("Rose Brown").pseudonymize([text])
    assert batch.texts == ("[PERSON_1] sent it. [PERSON_1_B] says the brown box is damaged.",)
    assert _restored(batch) == [text]


LARRY = "Larry Thompson wrote earlier about the refund. thanks larry, got it"


def test_a_lower_case_shorter_form_is_replaced_and_restored_as_written() -> None:
    # Slice 16 left "larry" as written; slice 17 replaces it, since it is no common word.
    batch = _people("Larry Thompson").pseudonymize([LARRY])
    assert batch.texts == (
        "[PERSON_1] wrote earlier about the refund. thanks [PERSON_1_B], got it",
    )
    assert _restored(batch) == [LARRY]
    assert [(e.surface, e.capitalised) for e in batch.mapping.entities()] == [
        ("Larry Thompson", False),
        ("larry", False),
    ]


def test_a_capitalised_common_word_equal_to_a_name_word_is_replaced_too() -> None:
    # The expected false positive of decision 1: "Will" starts a question here.
    batch = _people("Will Stone").pseudonymize(["Will Stone sent the file. Will you check it?"])
    assert batch.texts == ("[PERSON_1] sent the file. [PERSON_1_B] you check it?",)


def test_a_word_two_persons_share_in_one_text_gets_its_own_number() -> None:
    text = "Bob Smith and Alice Smith called. Smith paid; Bob and Alice left."
    batch = _people("Bob Smith", "Alice Smith").pseudonymize([text])
    assert batch.texts == (
        "[PERSON_1] and [PERSON_2] called. [PERSON_3] paid; [PERSON_1_B] and [PERSON_2_B] left.",
    )
    assert _restored(batch) == [text]


def test_a_person_in_a_later_text_never_changes_an_earlier_link() -> None:
    texts = ["Bob Smith called. Smith paid.", "Alice Smith called. Smith left."]
    batch = _people("Bob Smith", "Alice Smith").pseudonymize(texts)
    assert batch.texts == (
        "[PERSON_1] called. [PERSON_1_B] paid.",
        "[PERSON_2] called. [PERSON_1_B] left.",
    )


def test_a_shorter_form_before_the_full_name_in_the_same_text_is_linked() -> None:
    text = "Alice called on Monday. Later, Alice Johnson sent the form."
    batch = _people("Alice Johnson").pseudonymize([text])
    assert batch.texts == ("[PERSON_1_B] called on Monday. Later, [PERSON_1] sent the form.",)
    assert _restored(batch) == [text]


def test_a_shorter_form_in_an_earlier_text_is_replaced_once_a_later_text_names_the_person() -> None:
    engine = _people("Alice Johnson")
    assert engine.pseudonymize(["Johnson called.", "Alice Johnson sent the form."]).texts == (
        "[PERSON_1_B] called.",
        "[PERSON_1] sent the form.",
    )
    assert engine.pseudonymize(["Johnson called."]).texts == ("Johnson called.",)


@pytest.mark.parametrize(
    ("full", "after"),
    [
        ("Sr. Juan Pérez", " Sr. Ruiz did not."),
        ("María del Mar Rosa", " Del Valle did not."),
        ("Alice J. Johnson", " J. did not."),
        ("Wei Li Zhang", " Li did not."),
    ],
    ids=["title", "particle", "initial", "short"],
)
def test_titles_particles_initials_and_short_words_never_become_entities(
    full: str, after: str
) -> None:
    batch = _people(full).pseudonymize([f"{full} wrote.{after}"])
    assert batch.texts == (f"[PERSON_1] wrote.{after}",)
    assert len(batch.mapping) == 1


def test_an_allow_listed_name_word_is_not_replaced() -> None:
    text = "Alice Mary Johnson wrote. Johnson and Mary called."
    batch = _people("Alice Mary Johnson", allow_list=["johnson"]).pseudonymize([text])
    assert batch.texts == ("[PERSON_1] wrote. Johnson and [PERSON_1_B] called.",)


def test_a_name_word_whose_key_is_already_an_organisation_stays_that_entity() -> None:
    text = "JOHNSON shipped it. Alice Johnson called. Johnson paid."
    batch = _people("Alice Johnson", extra={"JOHNSON": "ORG"}).pseudonymize([text])
    assert batch.texts == ("[ORG_1] shipped it. [PERSON_1] called. [ORG_1] paid.",)
    assert len(batch.mapping) == 2


def test_without_propagation_only_detected_shorter_forms_are_linked() -> None:
    text = "Juan Pérez García llamó. Pérez pagó; Juan se fue."
    batch = _people("Juan Pérez García", "Pérez", propagate=False).pseudonymize([text])
    assert batch.texts == ("[PERSON_1] llamó. [PERSON_1_B] pagó; Juan se fue.",)
    assert len(batch.mapping) == 2


def test_a_common_word_that_is_a_name_word_is_replaced_only_where_capitalised() -> None:
    text = "Juan Para Gómez llamó. Es para mañana, dijo Para."
    batch = _people("Juan Para Gómez").pseudonymize([text])
    assert batch.texts == ("[PERSON_1] llamó. Es para mañana, dijo [PERSON_1_B].",)
    assert [(e.surface, e.capitalised) for e in batch.mapping.entities()][1] == ("Para", True)
    assert _restored(batch) == [text]


def test_a_name_detected_in_lower_case_gives_no_lower_case_replacement() -> None:
    text = "larry thompson wrote. thanks larry. Larry will call."
    batch = _people("larry thompson").pseudonymize([text])
    assert batch.texts == ("[PERSON_1] wrote. thanks larry. [PERSON_1_B] will call.",)
    assert [(e.surface, e.capitalised) for e in batch.mapping.entities()][1] == ("Larry", True)


def test_a_lower_case_form_before_the_capitalised_one_gives_one_entity_written_in_lower_case() -> (
    None
):
    text = "Larry Thompson wrote. thanks larry. Larry said yes."
    batch = _people("Larry Thompson").pseudonymize([text])
    assert batch.texts == ("[PERSON_1] wrote. thanks [PERSON_1_B]. [PERSON_1_B] said yes.",)
    assert [e.surface for e in batch.mapping.entities()] == ["Larry Thompson", "larry"]
    assert _restored(batch) == ["Larry Thompson wrote. thanks larry. larry said yes."]


def test_a_particle_alone_does_not_make_a_detected_name_a_person() -> None:
    text = "El cliente llamó. El cliente quiere el reembolso; Cliente nuevo, cliente feliz."
    batch = _people("El cliente").pseudonymize([text])
    assert batch.texts == (
        "[PERSON_1] llamó. [PERSON_1] quiere el reembolso; Cliente nuevo, cliente feliz.",
    )
    assert len(batch.mapping) == 1


def test_each_part_of_a_hyphenated_name_is_a_variant_but_not_a_word_of_a_run() -> None:
    text = "Anne-Marie Fowler called. Anne paid, Marie signed and Fowler left."
    batch = _people("Anne-Marie Fowler").pseudonymize([text])
    assert batch.texts == (
        "[PERSON_1] called. [PERSON_1_B] paid, [PERSON_1_C] signed and [PERSON_1_D] left.",
    )
    assert _restored(batch) == [text]
    detected = _people("Anne-Marie Fowler", "Anne Fowler").pseudonymize(
        ["Anne-Marie Fowler called. Anne Fowler paid."]
    )
    assert detected.texts == ("[PERSON_1] called. [PERSON_2] paid.",)


def test_a_detected_run_that_starts_with_a_part_is_not_linked() -> None:
    text = "María-José Romero llamó. José Romero pagó."
    batch = _people("María-José Romero", "José Romero").pseudonymize([text])
    assert batch.texts == ("[PERSON_1] llamó. [PERSON_2] pagó.",)


def test_a_detected_part_links_to_a_one_word_hyphenated_name() -> None:
    batch = _people("María-José", "José").pseudonymize(["María-José llamó. José pagó."])
    assert batch.texts == ("[PERSON_1] llamó. [PERSON_1_B] pagó.",)
    undetected = _people("María-José").pseudonymize(["María-José llamó. José pagó."])
    assert undetected.texts == ("[PERSON_1] llamó. [PERSON_1_B] pagó.",)


def test_don_is_a_first_name_before_one_other_name_word_but_never_in_dont() -> None:
    text = "Don Draper called. Don wants a copy, and Draper will sign it. Don't worry."
    batch = _people("Don Draper").pseudonymize([text])
    assert batch.texts == (
        "[PERSON_1] called. [PERSON_1_B] wants a copy, and [PERSON_1_C] will sign it. Don't worry.",
    )
    assert _restored(batch) == [text]


def test_don_before_two_name_words_stays_a_title() -> None:
    text = "Don Juan Pérez llamó. Don Pedro no sabe nada."
    batch = _people("Don Juan Pérez").pseudonymize([text])
    assert batch.texts == ("[PERSON_1] llamó. Don Pedro no sabe nada.",)


def test_without_propagation_no_lower_case_word_nobody_detected_is_replaced() -> None:
    batch = _people("Larry Thompson", propagate=False).pseudonymize([LARRY])
    assert batch.texts == ("[PERSON_1] wrote earlier about the refund. thanks larry, got it",)
    assert len(batch.mapping) == 1


def test_with_person_tokens_off_the_lower_case_form_stays() -> None:
    batch = _people("Larry Thompson", person_tokens=False).pseudonymize([LARRY])
    assert batch.texts == ("[PERSON_1] wrote earlier about the refund. thanks larry, got it",)


def test_an_allow_listed_word_never_decides_whether_a_name_is_a_person() -> None:
    # Decided with the maintainer for slice 17: the allow list removes forms, it does not make
    # a detected name less of a person. Slice 16 left "Michael" as written here.
    text = "Michael Jordan called. Michael paid; Jordan is a country."
    batch = _people("Michael Jordan", allow_list=["jordan"]).pseudonymize([text])
    assert batch.texts == ("[PERSON_1] called. [PERSON_1_B] paid; Jordan is a country.",)


def test_an_allow_listed_part_is_not_replaced() -> None:
    text = "Anne-Marie Fowler called. Anne paid, Marie signed."
    batch = _people("Anne-Marie Fowler", allow_list=["anne"]).pseudonymize([text])
    assert batch.texts == ("[PERSON_1] called. Anne paid, [PERSON_1_B] signed.",)


def test_with_person_tokens_off_the_output_is_that_of_slice_15() -> None:
    assert _people("Alice Johnson", person_tokens=False).pseudonymize([ALICE]).texts == (
        "[PERSON_1] opened the ticket. Ms. Johnson replied. Alice called.",
    )
    detected = _people("Juan Pérez García", "Pérez", person_tokens=False)
    assert detected.pseudonymize(["Juan Pérez García llamó. Pérez pagó."]).texts == (
        "[PERSON_1] llamó. [PERSON_2] pagó.",
    )


def test_person_tokens_are_off_by_default() -> None:
    engine = Pseudonymizer([WordListDetector({"Alice Johnson": "PERSON"})])
    assert engine.pseudonymize([ALICE]).texts == (
        "[PERSON_1] opened the ticket. Ms. Johnson replied. Alice called.",
    )


def test_a_dictionary_persons_words_take_letters_after_the_aliases_seen_so_far() -> None:
    dictionary = DictionaryDetector([Term("Alice Johnson", "PERSON", ("AJ", "A. Johnson"))])
    engine = Pseudonymizer([dictionary], person_tokens=True)
    texts = ["Alice Johnson wrote. AJ called. Johnson paid.", "A. Johnson replied."]
    batch = engine.pseudonymize(texts)
    assert batch.texts == (
        "[PERSON_1] wrote. [PERSON_1_B] called. [PERSON_1_C] paid.",
        "[PERSON_1_D] replied.",
    )
    assert _restored(batch) == texts


def test_placeholder_literals_next_to_a_full_name_stay_literals() -> None:
    text = "[PERSON_1] is not Alice Johnson. Johnson knows."
    batch = _people("Alice Johnson").pseudonymize([text])
    assert batch.texts == ("[LITERAL_1] is not [PERSON_1]. [PERSON_1_B] knows.",)
    assert _restored(batch) == [text]


def test_analyze_reports_undetected_shorter_forms_as_propagation() -> None:
    spans = _people("Alice Johnson").analyze([ALICE])[0]
    assert [(span.start, span.end, span.source) for span in spans] == [
        (0, 13, "fake"),
        (37, 44, "propagation"),
        (54, 59, "propagation"),
    ]


def test_a_name_words_entity_may_exist_without_a_replaced_occurrence() -> None:
    # Its only occurrence on its own lies inside a repeat of the full name that the detector
    # missed, and propagation gives that whole repeat to the full name first.
    text = "Alice Johnson wrote. ALICE JOHNSON again."
    batch = _people("Alice Johnson").pseudonymize([text])
    assert batch.texts == ("[PERSON_1] wrote. [PERSON_1] again.",)
    assert [e.placeholder for e in batch.mapping.entities()] == [
        "[PERSON_1]",
        "[PERSON_1_B]",
        "[PERSON_1_C]",
    ]


# Properties of person name tokens.

_BASE_NAMES = (
    "Alice Johnson",
    "Bob Smith",
    "Alice Smith",
    "Will Stone",
    "Juan Pérez García",
    "Juan Pérez",
    "Ana Pérez",
    "Dr. Lucía Romero",
    "Lucía Romero",
    "Mary Ann Lee",
    "Liam O'Connor",
)
# Slice 17: one name word with a title or an initial, hyphenated names and `Don`, with their
# shorter forms, drawn on their own so that most batches hold one of these persons and a form.
_FORM_NAMES = ("Dr. Holloway", "J. Fowler", "Anne-Marie Fowler", "María-José", "Don Draper",
               "Don Juan Pérez")  # fmt: skip
_FORMS = ("Holloway", "Fowler", "Anne", "Marie", "José", "Don", "Draper", "holloway", "anne",
          "josé", "draper", "Don't")  # fmt: skip
_NAMES = (*_BASE_NAMES, *_FORM_NAMES)
# Slice 19: organisations of both language shapes, two sharing a distinctive word, two sharing a
# generic word, one whose word is a common word, and two that share a word with a person.
_ORG_NAMES = ("Brightwater Logistics Ltd", "Brightwater Analytics LLC",
              "Transportes Ventisquero S.L.", "Albarrán y Ledesma S.A.", "Welch Logistics LLC",
              "Pitts Logistics Ltd", "Hale, Mercer and Quill LLP", "Grupo Peñalver",
              "Stone Logistics Ltd", "Romero Logistics Ltd", "Johnson Freight PLC")  # fmt: skip
_ORG_FORMS = ("Brightwater", "Ventisquero", "Albarrán", "Ledesma", "Welch", "Pitts", "Hale",
              "Mercer", "Quill", "Peñalver", "Romero", "Johnson", "Brightwater Logistics",
              "Transportes Ventisquero", "Albarrán y Ledesma", "Stone Logistics", "Logistics",
              "Transportes", "Grupo", "Analytics", "Freight", "Ltd", "S.L.", "LLC")  # fmt: skip
# Pairs drawn together, so that many batches hold a word of two organisations, or of a person
# and an organisation, next to that word alone.
_ORG_PAIRS = (
    "Brightwater Logistics Ltd and Brightwater Analytics LLC",
    "Alice Johnson at Johnson Freight PLC",
    "Johnson Freight PLC and Alice Johnson",
    "Lucía Romero, Romero Logistics Ltd",
    "Welch Logistics LLC and Pitts Logistics Ltd",
)
_ORG_CASES = sorted(
    {form for word in _ORG_FORMS for form in (word, word.lower(), word.upper(), word.swapcase())}
)
_NAME_WORDS = sorted(
    {word for name in _NAMES for word in name.split() if len(word) >= 3}
    | {part for name in _NAMES for word in name.split() for part in word.split("-")[1:]}
    | {word.split("-")[0] for name in _NAMES for word in name.split() if "-" in word}
)
_CASES = sorted(
    {form for word in _NAME_WORDS for form in (word, word.lower(), word.upper(), word.swapcase())}
)
_PERSON_TOKENS = st.one_of(
    st.sampled_from([f"{name} " for name in _NAMES]),
    st.sampled_from([f"{name} " for name in _FORM_NAMES]),
    st.sampled_from([f"{form} " for form in _FORMS]),
    st.sampled_from([f"{form} " for form in _CASES]),
    st.sampled_from([f"{form} " for form in _CASES]),
    st.sampled_from([f"{name} " for name in _ORG_NAMES]),
    st.sampled_from([f"{pair} " for pair in _ORG_PAIRS]),
    st.sampled_from([f"{form} " for form in _ORG_FORMS]),
    st.sampled_from([f"{form} " for form in _ORG_CASES]),
    st.sampled_from(
        [
            "the ", "said ", ". ", ", ", "\n", "'s ", "(", ") ", "Sr. ", "Ms. ", "de ", "x",
            "[", "]", "_", "1", "PERSON", "-", "", "'t ", "Don't ", "J. ", "Mr ",
        ]
    ),
)  # fmt: skip
_PERSON_BATCH = st.lists(
    st.lists(_PERSON_TOKENS, min_size=1, max_size=14).map("".join), min_size=1, max_size=4
)
_PERSON_PROPERTY = settings(max_examples=300, deadline=None)


def _named(*, propagate: bool = True) -> Pseudonymizer:
    orgs = dict.fromkeys(_ORG_NAMES, "ORG")
    return _people(*_NAMES, extra=orgs, propagate=propagate, org_tokens=True)


def _starts_upper(text: str) -> bool:
    return text[:1].isupper() or text[:1].istitle()


@_PERSON_PROPERTY
@given(_PERSON_BATCH)
def test_property_round_trip_with_person_tokens_gives_the_expected_restoration(
    texts: list[str],
) -> None:
    engine = _named()
    batch = engine.pseudonymize(texts)
    spans = engine.analyze(texts)
    for text, done, found in zip(texts, batch.texts, spans, strict=True):
        expected = expected_restoration(text, found, batch.mapping)
        assert expected is not None
        assert restore(done, batch.mapping) == expected


def _one_word_forms(surface: str) -> dict[str, str]:
    """The keys of a person's name tokens and name parts, with each as written."""
    forms: dict[str, str] = {}
    for key, word in name_words(surface, min_length=3):
        forms.setdefault(key, word)
        for part_key, part in name_parts(word, min_length=3):
            forms.setdefault(part_key, part)
    return forms


@_PERSON_PROPERTY
@given(_PERSON_BATCH)
def test_property_no_name_word_of_a_person_is_left_on_its_own(texts: list[str]) -> None:
    # Capitalised, or in any case when it is lower-case eligible (slice 17): every name written
    # in `_NAMES` is capitalised, so a word is eligible unless it is a common word.
    batch = _named().pseudonymize(texts)
    written: dict[str, str] = {}
    for entity in batch.mapping.entities():
        if entity.entity_type == "PERSON" and is_person(entity.surface, min_length=3):
            for key, word in _one_word_forms(entity.surface).items():
                written.setdefault(key, word)
    for key, word in written.items():
        eligible = key not in COMMON_WORDS and _starts_upper(word)
        for text in batch.texts:
            for match in build_term_pattern(key).finditer(text):
                assert not (
                    (eligible or _starts_upper(match.group()))
                    and normalize_key(match.group()) == key
                ), "a name word was left in the output"


@_PERSON_PROPERTY
@given(_PERSON_BATCH)
def test_property_no_distinctive_word_of_an_organisation_is_left_on_its_own(
    texts: list[str],
) -> None:
    # Capitalised, or in any case when the first organisation that has it writes it capitalised
    # (slice 19). A word that is also a person's goes to the person, which replaces it too.
    batch = _named().pseudonymize(texts)
    written: dict[str, str] = {}
    for entity in batch.mapping.entities():
        if entity.entity_type == "ORG":
            for org_word in org_words(entity.surface, min_length=3):
                if org_word.kind is OrgWordKind.DISTINCTIVE:
                    written.setdefault(org_word.key, org_word.word)
    for key, word in written.items():
        for text in batch.texts:
            for match in build_term_pattern(key).finditer(text):
                assert not (
                    (_starts_upper(word) or _starts_upper(match.group()))
                    and normalize_key(match.group()) == key
                ), "a distinctive word was left in the output"


@_PERSON_PROPERTY
@given(_PERSON_BATCH, _PERSON_BATCH, st.booleans())
def test_property_appending_texts_keeps_every_entity_with_person_tokens(
    first: list[str], appended: list[str], propagate: bool
) -> None:
    short = _named(propagate=propagate).pseudonymize(first)
    long = _named(propagate=propagate).pseudonymize(first + appended)
    if not propagate:
        assert long.texts[: len(first)] == short.texts
    for entity in short.mapping.entities():
        kept = long.mapping.get(entity.key)
        assert kept is not None
        assert (kept.placeholder, kept.variant, kept.surface, kept.capitalised) == (
            entity.placeholder,
            entity.variant,
            entity.surface,
            entity.capitalised,
        )


@_PERSON_PROPERTY
@given(_PERSON_BATCH)
def test_property_person_tokens_are_deterministic(texts: list[str]) -> None:
    first = _named().pseudonymize(texts)
    second = _named().pseudonymize(texts)
    assert first.texts == second.texts
    assert first.mapping.entities() == second.mapping.entities()


class _RunDetector:
    """Finds every two-word name made of the letters this test generates, with one regex."""

    name = "names"
    _PATTERN = re.compile(r"\bXa[a-z]+ Yb[a-z]+\b")

    def detect(self, text: str) -> list[Span]:
        return [
            Span(match.start(), match.end(), "PERSON", 0.9, self.name, PRIORITY_ML)
            for match in self._PATTERN.finditer(text)
        ]


def _letters(number: int) -> str:
    digits = []
    for _ in range(4):
        number, digit = divmod(number, 26)
        digits.append(chr(ord("a") + digit))
    return "".join(digits)


def test_words_nobody_detected_are_searched_once_per_text() -> None:
    # 1,000 texts, each naming a new person whose words never stand alone, so every candidate
    # stays pending. Searching every pending candidate in every earlier text after each text
    # would be cubic and take far longer than the bound (slice 16 pull request).
    texts = [
        f"Ticket {index}: Xa{_letters(index)} Yb{_letters(index)} called." for index in range(1000)
    ]
    engine = Pseudonymizer([_RunDetector()], person_tokens=True)
    started = time.perf_counter()
    batch = engine.pseudonymize(texts)
    elapsed = time.perf_counter() - started
    assert len(batch.mapping) == 1000
    assert elapsed < 15


# Organisation name forms (slice 19) -----------------------------------------------------------

BRIGHTWATER = (
    "We signed with Brightwater Logistics Ltd, as agreed. Brightwater will send the invoice."
)


def _orgs(*names: str, extra: dict[str, str] | None = None, **kwargs: object) -> Pseudonymizer:
    """An engine whose fake detector finds the given full names, case-sensitively, as ORG."""
    words = dict.fromkeys(names, "ORG") | (extra or {})
    options: dict[str, object] = {"person_tokens": True, "org_tokens": True, **kwargs}
    return Pseudonymizer([WordListDetector(words)], **options)  # type: ignore[arg-type]


def test_a_distinctive_word_of_a_detected_organisation_becomes_its_variant() -> None:
    batch = _orgs("Brightwater Logistics Ltd").pseudonymize([BRIGHTWATER])
    assert batch.texts == ("We signed with [ORG_1], as agreed. [ORG_1_B] will send the invoice.",)
    assert _restored(batch) == [BRIGHTWATER]
    assert [(e.surface, e.placeholder, e.capitalised) for e in batch.mapping.entities()] == [
        ("Brightwater Logistics Ltd", "[ORG_1]", False),
        ("Brightwater", "[ORG_1_B]", False),
    ]


def test_a_spanish_distinctive_word_after_the_generic_word_becomes_a_variant() -> None:
    text = "Transportes Ventisquero S.L. firmó. Ventisquero enviará la factura."
    batch = _orgs("Transportes Ventisquero S.L.").pseudonymize([text])
    assert batch.texts == ("[ORG_1] firmó. [ORG_1_B] enviará la factura.",)
    assert _restored(batch) == [text]


def test_the_name_without_its_legal_form_is_a_variant_of_its_own() -> None:
    text = "Brightwater Logistics Ltd signed. Brightwater Logistics will pay."
    batch = _orgs("Brightwater Logistics Ltd").pseudonymize([text])
    assert batch.texts == ("[ORG_1] signed. [ORG_1_C] will pay.",)
    # Both forms start at the same place; the word sorts first and propagation gives the range
    # to the longer surface.
    assert [(e.surface, e.placeholder, e.capitalised) for e in batch.mapping.entities()] == [
        ("Brightwater Logistics Ltd", "[ORG_1]", False),
        ("Brightwater", "[ORG_1_B]", False),
        ("Brightwater Logistics", "[ORG_1_C]", True),
    ]
    assert _restored(batch) == [text]


def test_a_distinctive_word_that_is_not_the_first_is_a_variant() -> None:
    text = "Albarrán y Ledesma S.A. reclama. Ledesma quiere la factura."
    batch = _orgs("Albarrán y Ledesma S.A.").pseudonymize([text])
    assert batch.texts == ("[ORG_1] reclama. [ORG_1_B] quiere la factura.",)
    assert _restored(batch) == [text]


@pytest.mark.parametrize(
    ("full", "text", "key"),
    [
        (
            "Andrews Consulting Inc.",
            "Andrews Consulting Inc. sent it. Consulting costs rose.",
            "consulting",
        ),
        (
            "Brightwater Logistics Ltd",
            "Brightwater Logistics Ltd signed. Ltd means limited.",
            "ltd",
        ),
        ("The Brightwater Company", "The Brightwater Company signed. The invoice is late.", "the"),
        ("Stone Logistics Ltd", "Stone Logistics Ltd shipped. Stone says it is complete.", "stone"),
    ],
    ids=["generic", "legal", "connector", "common"],
)
def test_a_generic_word_legal_form_connector_or_common_word_alone_stays(
    full: str, text: str, key: str
) -> None:
    batch = _orgs(full).pseudonymize([text])
    assert batch.texts == (text.replace(full, "[ORG_1]"),)
    assert batch.mapping.get(key) is None
    assert len(batch.mapping) == 1


def test_two_organisations_with_the_same_generic_word_keep_their_own_words() -> None:
    text = (
        "Welch Logistics LLC and Pitts Logistics Ltd both sent a bid. Welch offered less than "
        "Pitts. Logistics is a hard business."
    )
    batch = _orgs("Welch Logistics LLC", "Pitts Logistics Ltd").pseudonymize([text])
    assert batch.texts == (
        "[ORG_1] and [ORG_2] both sent a bid. [ORG_1_B] offered less than [ORG_2_B]. Logistics "
        "is a hard business.",
    )


def test_a_distinctive_word_of_two_organisations_gets_its_own_number() -> None:
    text = "Brightwater Logistics Ltd and Brightwater Analytics LLC replied. Brightwater called."
    batch = _orgs("Brightwater Logistics Ltd", "Brightwater Analytics LLC").pseudonymize([text])
    assert batch.texts == ("[ORG_1] and [ORG_2] replied. [ORG_3] called.",)
    # The same when a detector finds the word.
    detected = _orgs("Brightwater Logistics Ltd", "Brightwater Analytics LLC", "Brightwater")
    assert detected.pseudonymize([text]).texts == ("[ORG_1] and [ORG_2] replied. [ORG_3] called.",)


def test_a_lower_case_distinctive_word_is_replaced_and_restored_as_written() -> None:
    text = "Brightwater Logistics Ltd confirmed. thanks, brightwater will call."
    batch = _orgs("Brightwater Logistics Ltd").pseudonymize([text])
    assert batch.texts == ("[ORG_1] confirmed. thanks, [ORG_1_B] will call.",)
    assert _restored(batch) == [text]


def test_an_organisation_detected_in_lower_case_gives_no_lower_case_replacement() -> None:
    text = "brightwater logistics ltd confirmed. thanks, brightwater will call. Brightwater did."
    batch = _orgs("brightwater logistics ltd").pseudonymize([text])
    assert batch.texts == ("[ORG_1] confirmed. thanks, brightwater will call. [ORG_1_B] did.",)
    assert batch.mapping.get("brightwater").capitalised  # type: ignore[union-attr]


def test_the_name_without_its_legal_form_is_not_replaced_in_lower_case() -> None:
    text = "Brightwater Logistics Ltd signed. brightwater logistics will pay."
    batch = _orgs("Brightwater Logistics Ltd").pseudonymize([text])
    assert batch.texts == ("[ORG_1] signed. [ORG_1_B] logistics will pay.",)


def test_a_name_that_is_its_own_bare_name_has_only_its_distinctive_word() -> None:
    batch = _orgs("Grupo Peñalver").pseudonymize(["Grupo Peñalver firmó. Peñalver paga."])
    assert batch.texts == ("[ORG_1] firmó. [ORG_1_B] paga.",)
    assert len(batch.mapping) == 2


def test_a_part_of_a_hyphenated_organisation_name_is_not_a_form() -> None:
    batch = _orgs("Yang-Clark Ltd").pseudonymize(["Yang-Clark Ltd signed. Yang paid."])
    assert batch.texts == ("[ORG_1] signed. Yang paid.",)


VIDAL = "Lucía Vidal works at Vidal Logistics. Vidal will send the quote."


@pytest.mark.parametrize("org_tokens", [True, False])
def test_a_word_of_a_person_and_an_organisation_goes_to_the_person(org_tokens: bool) -> None:
    engine = _orgs("Vidal Logistics", extra={"Lucía Vidal": "PERSON"}, org_tokens=org_tokens)
    batch = engine.pseudonymize([VIDAL])
    assert batch.texts == ("[PERSON_1] works at [ORG_1]. [PERSON_1_B] will send the quote.",)


def test_a_word_goes_to_the_person_even_when_the_organisation_comes_first() -> None:
    text = "Vidal Logistics signed with Lucía Vidal. Vidal will call."
    batch = _orgs("Vidal Logistics", extra={"Lucía Vidal": "PERSON"}).pseudonymize([text])
    assert batch.texts == ("[ORG_1] signed with [PERSON_1]. [PERSON_1_B] will call.",)
    assert batch.mapping.get("vidal").entity_type == "PERSON"  # type: ignore[union-attr]


def test_a_word_a_person_gets_later_in_the_walk_is_never_the_organisations() -> None:
    # The organisation's word is lower-case eligible, the person's is not (a name detected in
    # lower case), so only the organisation's candidate occurs on its own: it is dropped all the
    # same, and the person rules of slice 17 leave the lower-case word as written.
    text = "Vidal Logistics signed with lucía vidal. thanks, vidal will call."
    batch = _orgs("Vidal Logistics", extra={"lucía vidal": "PERSON"}).pseudonymize([text])
    assert batch.texts == ("[ORG_1] signed with [PERSON_1]. thanks, vidal will call.",)
    assert batch.mapping.get("vidal") is None


def test_without_a_person_the_word_goes_to_the_organisation() -> None:
    batch = _orgs("Vidal Logistics Ltd").pseudonymize(
        ["Vidal Logistics Ltd signed. Vidal will call."]
    )
    assert batch.texts == ("[ORG_1] signed. [ORG_1_B] will call.",)


def test_a_common_word_is_no_organisation_form_in_any_case() -> None:
    text = "Banks Logistics Ltd signed. Banks will call; banks are closed."
    batch = _orgs("Banks Logistics Ltd").pseudonymize([text])
    assert batch.texts == ("[ORG_1] signed. Banks will call; banks are closed.",)
    assert batch.mapping.get("banks") is None


def test_an_organisation_word_assigned_earlier_stays_an_organisation_when_a_person_has_it() -> None:
    texts = ["Vidal Logistics Ltd signed. Vidal will call.", "Lucía Vidal called. Vidal again."]
    batch = _orgs("Vidal Logistics Ltd", extra={"Lucía Vidal": "PERSON"}).pseudonymize(texts)
    assert batch.texts == (
        "[ORG_1] signed. [ORG_1_B] will call.",
        "[PERSON_1] called. [ORG_1_B] again.",
    )
    assert batch.mapping.get("vidal").entity_type == "ORG"  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("detected", "expected"),
    [
        ("Brightwater", "[ORG_1_B]"),
        ("Brightwater Logistics", "[ORG_1_B]"),
        ("Brightwater Logistics Limited", "[ORG_1_B]"),
        ("Logistics", "[ORG_2]"),
    ],
    ids=["word", "bare", "other-legal-form", "generic"],
)
def test_a_detected_shorter_form_of_an_organisation_links_to_it(
    detected: str, expected: str
) -> None:
    text = f"Brightwater Logistics Ltd signed. {detected} paid."
    batch = _orgs("Brightwater Logistics Ltd", detected).pseudonymize([text])
    assert batch.texts == (f"[ORG_1] signed. {expected} paid.",)
    assert _restored(batch) == [text]


def test_a_detected_name_that_shares_only_some_words_does_not_link() -> None:
    text = "Pacific Marine Ltd signed. Pacific Logistics paid."
    batch = _orgs("Pacific Marine Ltd", "Pacific Logistics").pseudonymize([text])
    assert batch.texts == ("[ORG_1] signed. [ORG_2] paid.",)


@pytest.mark.parametrize("person_tokens", [True, False])
def test_a_detected_person_span_never_links_to_an_organisation(person_tokens: bool) -> None:
    text = "Brightwater Logistics Ltd signed. Brightwater paid."
    engine = _orgs(
        "Brightwater Logistics Ltd", extra={"Brightwater": "PERSON"}, person_tokens=person_tokens
    )
    assert engine.pseudonymize([text]).texts == ("[ORG_1] signed. [PERSON_1] paid.",)


def test_a_form_in_an_earlier_text_is_replaced_once_a_later_text_names_the_organisation() -> None:
    engine = _orgs("Brightwater Logistics Ltd")
    texts = ["Brightwater will call.", "Brightwater Logistics Ltd signed."]
    assert engine.pseudonymize(texts).texts == ("[ORG_1_B] will call.", "[ORG_1] signed.")
    assert engine.pseudonymize(texts[:1]).texts == ("Brightwater will call.",)


def test_without_propagation_only_detected_organisation_forms_are_linked() -> None:
    batch = _orgs("Brightwater Logistics Ltd", propagate=False).pseudonymize([BRIGHTWATER])
    assert batch.texts == ("We signed with [ORG_1], as agreed. Brightwater will send the invoice.",)
    assert len(batch.mapping) == 1
    detected = _orgs("Brightwater Logistics Ltd", "Brightwater", propagate=False)
    assert detected.pseudonymize([BRIGHTWATER]).texts == (
        "We signed with [ORG_1], as agreed. [ORG_1_B] will send the invoice.",
    )


def test_an_allow_listed_distinctive_word_or_bare_name_is_not_replaced() -> None:
    engine = _orgs("Brightwater Logistics Ltd", allow_list=["brightwater"])
    assert engine.pseudonymize([BRIGHTWATER]).texts == (
        "We signed with [ORG_1], as agreed. Brightwater will send the invoice.",
    )
    # A bare name made of a common word and a generic word, so that no word of it is a form.
    text = "Stone Logistics Ltd shipped. Stone Logistics will pay."
    assert _orgs("Stone Logistics Ltd").pseudonymize([text]).texts == (
        "[ORG_1] shipped. [ORG_1_B] will pay.",
    )
    allowed = _orgs("Stone Logistics Ltd", allow_list=["Stone  Logistics"])
    assert allowed.pseudonymize([text]).texts == ("[ORG_1] shipped. Stone Logistics will pay.",)


def test_an_allow_listed_word_is_no_word_of_a_run() -> None:
    # Without its allow-listed word, the detected span has the content words of a run that the
    # organisation does not have.
    text = "Brightwater Logistics Ltd signed. Pacific Brightwater paid."
    engine = _orgs("Brightwater Logistics Ltd", "Pacific Brightwater", allow_list=["pacific"])
    assert engine.pseudonymize([text]).texts == ("[ORG_1] signed. [ORG_1_B] paid.",)


def test_a_dictionary_organisations_words_take_letters_after_the_aliases_seen_so_far() -> None:
    dictionary = DictionaryDetector([Term("Brightwater Logistics Ltd", "ORG", ("BWL",))])
    engine = Pseudonymizer([dictionary], person_tokens=True, org_tokens=True)
    texts = [
        "Brightwater Logistics Ltd wrote. BWL called. Brightwater paid.",
        "Brightwater Logistics replied.",
    ]
    batch = engine.pseudonymize(texts)
    assert batch.texts == (
        "[ORG_1] wrote. [ORG_1_B] called. [ORG_1_C] paid.",
        "[ORG_1_D] replied.",
    )
    assert _restored(batch) == texts


def test_with_org_tokens_off_the_output_is_that_of_slice_17() -> None:
    assert _orgs("Brightwater Logistics Ltd", org_tokens=False).pseudonymize(
        [BRIGHTWATER]
    ).texts == ("We signed with [ORG_1], as agreed. Brightwater will send the invoice.",)
    detected = _orgs("Brightwater Logistics Ltd", "Brightwater", org_tokens=False)
    assert detected.pseudonymize(["Brightwater Logistics Ltd signed. Brightwater paid."]).texts == (
        "[ORG_1] signed. [ORG_2] paid.",
    )


def test_org_tokens_are_off_by_default() -> None:
    engine = Pseudonymizer(
        [WordListDetector({"Brightwater Logistics Ltd": "ORG"})], person_tokens=True
    )
    assert engine.pseudonymize([BRIGHTWATER]).texts == (
        "We signed with [ORG_1], as agreed. Brightwater will send the invoice.",
    )


def test_with_person_tokens_off_only_organisation_words_are_linked() -> None:
    text = "Alice Johnson works at Brightwater Logistics Ltd. Johnson says Brightwater pays."
    words = {"Alice Johnson": "PERSON", "Brightwater Logistics Ltd": "ORG"}
    engine = Pseudonymizer([WordListDetector(words)], org_tokens=True)
    assert engine.pseudonymize([text]).texts == (
        "[PERSON_1] works at [ORG_1]. Johnson says [ORG_1_B] pays.",
    )


def test_analyze_reports_undetected_organisation_forms_as_propagation() -> None:
    spans = _orgs("Brightwater Logistics Ltd").analyze([BRIGHTWATER])[0]
    assert [(span.start, span.end, span.entity_type, span.source) for span in spans] == [
        (15, 40, "ORG", "fake"),
        (53, 64, "ORG", "propagation"),
    ]


class _OrgDetector:
    """Finds every two-word organisation with `Ltd` made of the letters this test generates."""

    name = "orgs"
    _PATTERN = re.compile(r"\bXa[a-z]+ Yb[a-z]+ Ltd\b")

    def detect(self, text: str) -> list[Span]:
        return [
            Span(match.start(), match.end(), "ORG", 0.9, self.name, PRIORITY_ML)
            for match in self._PATTERN.finditer(text)
        ]


def test_organisation_words_nobody_detected_are_searched_once_per_text() -> None:
    # 1,000 texts, each naming a new organisation whose words and bare name never stand alone,
    # so every candidate stays pending (as the person test above).
    texts = [
        f"Ticket {index}: Xa{_letters(index)} Yb{_letters(index)} Ltd called."
        for index in range(1000)
    ]
    engine = Pseudonymizer([_OrgDetector()], org_tokens=True)
    started = time.perf_counter()
    batch = engine.pseudonymize(texts)
    elapsed = time.perf_counter() - started
    assert len(batch.mapping) == 1000
    assert elapsed < 15


# Label slots and contextual detectors (slice 21) ---------------------------------------------


class _Recording:
    """Wraps a detector and records, in a shared log, the name and text of every call."""

    def __init__(self, detector: WordListDetector | RuleDetector, log: list[tuple[str, str]]):
        self.name = detector.name
        self._detector = detector
        self._log = log

    def detect(self, text: str) -> list[Span]:
        self._log.append((self.name, text))
        return list(self._detector.detect(text))


def _contextual(log: list[tuple[str, str]] | None = None) -> _Recording:
    words = WordListDetector({"Ana Ruiz": "PERSON"}, name="context")
    return _Recording(words, [] if log is None else log)


def test_contextual_detectors_run_after_the_others_on_text_slots_only() -> None:
    log: list[tuple[str, str]] = []
    words = _Recording(WordListDetector(WORDS, name="words"), log)
    engine = Pseudonymizer([words], contextual=[_contextual(log)])
    engine.pseudonymize(["text one", "label", "text two"], labels={1})
    assert log == [
        ("words", "text one"),
        ("context", "text one"),
        ("words", "label"),
        ("words", "text two"),
        ("context", "text two"),
    ]


def test_a_label_that_only_a_contextual_detector_would_find_is_not_replaced() -> None:
    engine = Pseudonymizer([], contextual=[_contextual()])
    assert engine.pseudonymize(["Ana Ruiz"], labels=[0]).texts == ("Ana Ruiz",)
    assert engine.pseudonymize(["Ana Ruiz"]).texts == ("[PERSON_1]",)


def test_a_label_is_replaced_by_propagation_when_a_text_slot_holds_the_same_value() -> None:
    engine = Pseudonymizer([], contextual=[_contextual()])
    batch = engine.pseudonymize(["Ana Ruiz", "Asigna el ticket a Ana Ruiz"], labels={0})
    assert batch.texts == ("[PERSON_1]", "Asigna el ticket a [PERSON_1]")
    assert dict(batch.stats.entities_by_type_and_source) == {
        ("PERSON", "propagation"): 1,
        ("PERSON", "context"): 1,
    }


def test_the_dictionary_and_the_rules_run_on_label_slots() -> None:
    engine = Pseudonymizer(
        [DictionaryDetector([Term("Juan Pérez", "PERSON")]), RuleDetector()],
        contextual=[_contextual()],
    )
    batch = engine.pseudonymize(["maria.lopez@example.org", "Juan Pérez"], labels={0, 1})
    assert batch.texts == ("[EMAIL_1]", "[PERSON_1]")


def test_person_linking_reaches_label_slots() -> None:
    engine = Pseudonymizer(
        [DictionaryDetector([Term("Juan Pérez", "PERSON")])],
        person_tokens=True,
        contextual=[_contextual()],
    )
    batch = engine.pseudonymize(["Escribe a Juan Pérez.", "Juan"], labels={1})
    assert batch.texts == ("Escribe a [PERSON_1].", "[PERSON_1_B]")


@pytest.mark.parametrize("labels", [{1}, {-1}, {0, 5}])
def test_a_label_outside_the_texts_raises_value_error_without_text(labels: set[int]) -> None:
    engine = Pseudonymizer([], contextual=[_contextual()])
    with pytest.raises(ValueError, match="labels") as excinfo:
        engine.pseudonymize(["Ana Ruiz"], labels=labels)
    assert "Ana" not in str(excinfo.value)
    with pytest.raises(ValueError, match="labels"):
        engine.analyze(["Ana Ruiz"], labels=labels)


def test_without_labels_a_contextual_detector_gives_the_output_of_an_ordinary_one() -> None:
    texts = ["Ana Ruiz met Alice at ACME.", "ana ruiz and Bob", "Ana Ruiz"]
    plain = Pseudonymizer([WordListDetector(WORDS), WordListDetector({"Ana Ruiz": "PERSON"})])
    split = Pseudonymizer(
        [WordListDetector(WORDS)], contextual=[WordListDetector({"Ana Ruiz": "PERSON"})]
    )
    assert split.pseudonymize(texts).texts == plain.pseudonymize(texts).texts
    assert (
        split.pseudonymize(texts).mapping.entities() == plain.pseudonymize(texts).mapping.entities()
    )
    assert split.pseudonymize(texts, labels=()).texts == plain.pseudonymize(texts).texts


def test_detectors_lists_the_literal_detector_then_detectors_then_contextual() -> None:
    words = WordListDetector(WORDS, name="words")
    contextual = _contextual()
    detectors = Pseudonymizer([words], contextual=[contextual]).detectors
    assert [detector.name for detector in detectors] == ["literal", "words", "context"]
    assert detectors[1] is words
    assert detectors[2] is contextual


def test_a_contextual_detector_is_timed_even_when_every_text_is_a_label() -> None:
    log: list[tuple[str, str]] = []
    engine = Pseudonymizer([WordListDetector(WORDS)], contextual=[_contextual(log)])
    batch = engine.pseudonymize(["Ana Ruiz"], labels={0})
    assert log == []
    assert set(batch.stats.detector_seconds) == {"literal", "fake", "context"}
    assert batch.stats.detector_seconds["context"] == 0.0


def test_a_failing_contextual_detector_fails_closed() -> None:
    engine = Pseudonymizer([], contextual=[FailingDetector()])
    with pytest.raises(DetectionError):
        engine.pseudonymize(["Ana Ruiz"])
    assert engine.pseudonymize(["Ana Ruiz"], labels={0}).texts == ("Ana Ruiz",)


def test_analyze_with_labels_gives_the_spans_pseudonymize_replaces() -> None:
    engine = Pseudonymizer([RuleDetector()], contextual=[_contextual()])
    texts = ["Ana Ruiz", "maria.lopez@example.org", "Asigna a Ana Ruiz"]
    spans = engine.analyze(texts, labels={0, 1})
    assert spans == [
        [Span(0, 8, "PERSON", 1.0, "propagation", PRIORITY_PROPAGATION)],
        [Span(0, 23, "EMAIL", 1.0, "rules", PRIORITY_RULE)],
        [Span(9, 17, "PERSON", 0.9, "context", PRIORITY_ML)],
    ]
    batch = engine.pseudonymize(texts, labels={0, 1})
    assert batch.texts == ("[PERSON_1]", "[EMAIL_1]", "Asigna a [PERSON_1]")


# Role words (slice 23) -----------------------------------------------------------------------


def _full_width(word: str) -> str:
    return "".join(chr(ord(char) + 0xFEE0) for char in word)


_ROLE_FORMS = sorted(
    form for word in ROLE_WORDS for form in (word, word.capitalize(), word.upper())
)


def _role_detector(*words: str, name: str = "context", score: float = 0.9) -> WordListDetector:
    return WordListDetector(dict.fromkeys(words, "PERSON"), name=name, score=score)


@pytest.mark.parametrize("word", _ROLE_FORMS)
def test_a_contextual_span_whose_key_is_a_role_word_is_not_replaced(word: str) -> None:
    engine = Pseudonymizer([], contextual=[_role_detector(word)])
    text = f"Ask the {word} now."
    assert engine.pseudonymize([text]).texts == (text,)
    assert engine.analyze([text]) == [[]]


@pytest.mark.parametrize("word", sorted(ROLE_WORDS))
def test_a_role_word_found_by_an_ordinary_detector_is_replaced(word: str) -> None:
    engine = Pseudonymizer([_role_detector(word, name="words")])
    assert engine.pseudonymize([f"Ask the {word} now."]).texts == ("Ask the [PERSON_1] now.",)


def test_a_longer_contextual_span_holding_a_role_word_is_replaced() -> None:
    words = {"the user": "PERSON", "User Group Ltd": "ORG"}
    engine = Pseudonymizer([], contextual=[WordListDetector(words, name="context")])
    batch = engine.pseudonymize(["Ask the user at User Group Ltd."])
    assert batch.texts == ("Ask [PERSON_1] at [ORG_1].",)


def test_a_dropped_role_word_span_hides_no_other_span() -> None:
    user = _role_detector("user", score=0.95)
    longer = _role_detector("user Ana Ruiz", name="longer")
    engine = Pseudonymizer([], contextual=[user, longer])
    assert engine.pseudonymize(["Ask the user Ana Ruiz."]).texts == ("Ask the [PERSON_1].",)


def test_a_role_word_of_a_person_is_replaced_only_where_capitalised() -> None:
    engine = Pseudonymizer([DictionaryDetector([Term("Ana Tool", "PERSON")])], person_tokens=True)
    batch = engine.pseudonymize(["Ana Tool called.", "Tool said the tool is ready."])
    assert batch.texts == ("[PERSON_1] called.", "[PERSON_1_B] said the tool is ready.")


def test_a_role_word_never_stands_alone_for_an_organisation() -> None:
    engine = Pseudonymizer([DictionaryDetector([Term("User Group Ltd", "ORG")])], org_tokens=True)
    batch = engine.pseudonymize(
        ["User Group Ltd signed.", "User Group and User said the user agreed."]
    )
    assert batch.texts == ("[ORG_1] signed.", "[ORG_1_B] and User said the user agreed.")


_ROLE_TOKENS = st.sampled_from(sorted(ROLE_WORDS)).flatmap(
    lambda word: st.sampled_from(
        [word, word.capitalize(), word.upper(), _full_width(word), _full_width(word.upper())]
    )
)
# Near misses: plurals, longer words and words that start like a role word.
_OTHER_TOKENS = st.sampled_from(
    ["Ana", "Ruiz", "ticket", "users", "Tooling", "systems", "functional", "Userland", "ACME"]
)


@settings(max_examples=300, deadline=None)
@given(st.lists(st.one_of(_ROLE_TOKENS, _OTHER_TOKENS), min_size=1, max_size=12))
def test_a_contextual_detector_that_reports_every_word_never_replaces_a_role_word(
    words: list[str],
) -> None:
    engine = Pseudonymizer([], contextual=[_role_detector(*words)])
    output = engine.pseudonymize([" ".join(words)]).texts[0].split(" ")
    assert len(output) == len(words)
    for word, written in zip(words, output, strict=True):
        if normalize_key(word) in ROLE_WORDS:
            assert written == word
        else:
            assert re.fullmatch(r"\[PERSON_\d+\]", written)


# Identifiers (slice 24) ----------------------------------------------------------------------

_CANAL = "Llama a Ana Canal y confirma el canal."
_STATUS = "Ship with Status Logistics Ltd and report the status."


def _canal() -> Pseudonymizer:
    return Pseudonymizer([DictionaryDetector([Term("Ana Canal", "PERSON")])], person_tokens=True)


def _status() -> Pseudonymizer:
    terms = [Term("Status Logistics Ltd", "ORG")]
    return Pseudonymizer([DictionaryDetector(terms)], org_tokens=True)


def test_an_identifier_word_of_a_person_is_replaced_only_where_capitalised() -> None:
    texts = [_CANAL, "canal", "Canal ya lo sabe."]
    batch = _canal().pseudonymize(texts, labels={1}, identifiers={"canal"})
    assert batch.texts == (
        "Llama a [PERSON_1] y confirma el canal.",
        "canal",
        "[PERSON_1_B] ya lo sabe.",
    )
    assert _restored(batch) == texts


def test_without_identifiers_a_person_word_is_replaced_in_lower_case_too() -> None:
    batch = _canal().pseudonymize([_CANAL, "canal"], labels={1})
    assert batch.texts == ("Llama a [PERSON_1] y confirma el [PERSON_1_B].", "[PERSON_1_B]")


def test_an_identifier_word_of_an_organisation_is_replaced_only_where_capitalised() -> None:
    texts = [_STATUS, "Status confirmed it."]
    batch = _status().pseudonymize(texts, identifiers={"status"})
    assert batch.texts == ("Ship with [ORG_1] and report the status.", "[ORG_1_B] confirmed it.")
    assert _restored(batch) == texts
    assert _status().pseudonymize(texts).texts == (
        "Ship with [ORG_1] and report the [ORG_1_B].",
        "[ORG_1_B] confirmed it.",
    )


@pytest.mark.parametrize("identifier", ["canal", "CANAL", "Canal", _full_width("canal")])
def test_identifiers_are_compared_by_key(identifier: str) -> None:
    batch = _canal().pseudonymize([_CANAL], identifiers={identifier})
    assert batch.texts == ("Llama a [PERSON_1] y confirma el canal.",)


def test_a_contextual_span_whose_key_is_an_identifier_is_still_replaced() -> None:
    engine = Pseudonymizer([], contextual=[_role_detector("manager")])
    batch = engine.pseudonymize(["The manager to look up."], identifiers={"manager"})
    assert batch.texts == ("The [PERSON_1] to look up.",)


@pytest.mark.parametrize("written", ["create_user", "Create_User", "CREATE_USER"])
def test_a_contextual_span_that_is_a_tool_name_with_an_underscore_is_not_replaced(
    written: str,
) -> None:
    engine = Pseudonymizer([], contextual=[_role_detector(written)])
    text = f"Call {written} first."
    assert engine.pseudonymize([text], tool_names={"create_user"}).texts == (text,)
    assert engine.analyze([text], tool_names={"create_user"}) == [[]]


@pytest.mark.parametrize("tool_name", ["Create_User", "CREATE_USER"])
def test_tool_names_are_compared_by_key(tool_name: str) -> None:
    engine = Pseudonymizer([], contextual=[_role_detector("create_user")])
    text = "Call create_user first."
    assert engine.pseudonymize([text], tool_names={tool_name}).texts == (text,)


def test_a_tool_name_found_by_an_ordinary_detector_is_replaced() -> None:
    engine = Pseudonymizer([_role_detector("create_user", name="words")])
    batch = engine.pseudonymize(["Call create_user first."], tool_names={"create_user"})
    assert batch.texts == ("Call [PERSON_1] first.",)


@pytest.mark.parametrize("name", ["CreateUser", "searchOrders", "create-user"])
def test_a_contextual_span_that_is_a_tool_name_without_an_underscore_is_replaced(
    name: str,
) -> None:
    engine = Pseudonymizer([], contextual=[_role_detector(name)])
    batch = engine.pseudonymize([f"Call {name} first."], tool_names={name})
    assert batch.texts == ("Call [PERSON_1] first.",)


def test_a_longer_contextual_span_holding_a_tool_name_is_replaced() -> None:
    engine = Pseudonymizer([], contextual=[_role_detector("the create_user tool")])
    batch = engine.pseudonymize(["Use the create_user tool."], tool_names={"create_user"})
    assert batch.texts == ("Use [PERSON_1].",)


def test_a_dropped_tool_name_span_hides_no_other_span() -> None:
    tool = _role_detector("create_user", score=0.95)
    longer = _role_detector("create_user Ana Ruiz", name="longer")
    engine = Pseudonymizer([], contextual=[tool, longer])
    batch = engine.pseudonymize(["Ask create_user Ana Ruiz."], tool_names={"create_user"})
    assert batch.texts == ("Ask [PERSON_1].",)


def test_a_tool_name_that_is_only_an_identifier_is_replaced() -> None:
    engine = Pseudonymizer([], contextual=[_role_detector("create_user")])
    batch = engine.pseudonymize(["Call create_user first."], identifiers={"create_user"})
    assert batch.texts == ("Call [PERSON_1] first.",)


def test_analyze_and_pseudonymize_agree_with_identifiers_and_tool_names() -> None:
    engine = Pseudonymizer(
        [DictionaryDetector([Term("Ana Canal", "PERSON")])],
        contextual=[_role_detector("create_user")],
        person_tokens=True,
    )
    texts = [_CANAL, "Call create_user first.", "Canal ya lo sabe."]
    batch = engine.pseudonymize(texts, identifiers={"canal"}, tool_names={"create_user"})
    spans = engine.analyze(texts, identifiers={"canal"}, tool_names={"create_user"})
    assert batch.texts == (
        "Llama a [PERSON_1] y confirma el canal.",
        "Call create_user first.",
        "[PERSON_1_B] ya lo sabe.",
    )
    found = [[text[span.start : span.end] for span in spans[i]] for i, text in enumerate(texts)]
    assert found == [["Ana Canal"], [], ["Canal"]]


_PERSONS = ("Ana Canal", "Lucia Estrada", "Marta Vidal", "Pablo Ortega")
_FILLERS = ("ticket", "invoice", "Ruiz", "order_id", "ACME")
# Identifiers never written in the texts below.
_UNUSED_IDENTIFIERS = ("quantity", "zeta_tool", "unit_price", "Region", "delivery_date")


def _linking_engine() -> Pseudonymizer:
    return Pseudonymizer(
        [DictionaryDetector([Term(name, "PERSON") for name in _PERSONS])],
        contextual=[_role_detector("order_id", "Ruiz")],
        person_tokens=True,
        org_tokens=True,
    )


_NAME_WORDS = sorted({word for name in _PERSONS for word in name.split()})
_LINKING_TEXTS = st.lists(
    st.lists(
        st.sampled_from([*_PERSONS, *_FILLERS, *_NAME_WORDS]).flatmap(
            lambda word: st.sampled_from([word, word.lower()])
        ),
        min_size=1,
        max_size=6,
    ).map(" ".join),
    min_size=1,
    max_size=5,
)


@settings(max_examples=200, deadline=None)
@given(
    _LINKING_TEXTS,
    st.lists(st.sampled_from(_UNUSED_IDENTIFIERS), max_size=3),
    st.lists(st.sampled_from(_UNUSED_IDENTIFIERS), max_size=3),
)
def test_identifiers_and_tool_names_absent_from_the_texts_change_nothing(
    texts: list[str], identifiers: list[str], tool_names: list[str]
) -> None:
    engine = _linking_engine()
    expected = engine.pseudonymize(texts)
    for batch in (
        engine.pseudonymize(texts, identifiers=(), tool_names=()),
        engine.pseudonymize(texts, identifiers=identifiers, tool_names=tool_names),
    ):
        assert batch.texts == expected.texts
        assert batch.mapping.entities() == expected.mapping.entities()


@settings(max_examples=300, deadline=None)
@given(
    st.sampled_from(_PERSONS).flatmap(
        lambda person: st.tuples(
            st.just(person),
            st.lists(st.sampled_from(person.split()), max_size=2, unique=True),
            st.lists(
                st.sampled_from(person.split()).flatmap(
                    lambda word: st.sampled_from([word, word.lower()])
                ),
                min_size=1,
                max_size=8,
            ),
        )
    )
)
def test_an_identifier_name_word_on_its_own_is_replaced_only_where_capitalised(
    case: tuple[str, list[str], list[str]],
) -> None:
    person, identifiers, tokens = case
    engine = Pseudonymizer(
        [DictionaryDetector([Term(person, "PERSON")])], person_tokens=True, org_tokens=True
    )
    batch = engine.pseudonymize([f"{person} called.", *tokens], identifiers=identifiers)
    keys = {normalize_key(identifier) for identifier in identifiers}
    assert batch.texts[0] == "[PERSON_1] called."
    for token, written in zip(tokens, batch.texts[1:], strict=True):
        if normalize_key(token) in keys and not token[0].isupper():
            assert written == token
        else:
            assert re.fullmatch(r"\[PERSON_1_[B-Z]\]", written), (token, written)


# Values written with JSON escapes (slice 28) -------------------------------------------------

_ESCAPE_TERMS = [Term("José Pérez", "PERSON"), Term("Ana Ruiz", "PERSON"), Term("Bob", "PERSON")]


def _escape_engine(**kwargs: object) -> Pseudonymizer:
    detectors = [DictionaryDetector(_ESCAPE_TERMS), RuleDetector()]
    return Pseudonymizer(detectors, person_tokens=True, org_tokens=True, **kwargs)  # type: ignore[arg-type]


def test_a_dictionary_term_written_with_escapes_is_replaced_and_restored_decoded() -> None:
    batch = _escape_engine().pseudonymize(['{"customer": "Jos\\u00e9 P\\u00e9rez"}'])
    assert batch.texts == ('{"customer": "[PERSON_1]"}',)
    assert _restored(batch) == ['{"customer": "José Pérez"}']


def test_a_value_written_plainly_and_with_escapes_is_one_entity() -> None:
    batch = _escape_engine().pseudonymize(
        ["Customer José Pérez asked.", '{"customer": "Jos\\u00e9 P\\u00e9rez"}']
    )
    assert batch.texts == ("Customer [PERSON_1] asked.", '{"customer": "[PERSON_1]"}')
    assert len(batch.mapping) == 1


def test_values_after_an_escaped_line_break_or_tab_are_replaced_without_the_escape() -> None:
    text = (
        '{"note": "Hello,\\nAna Ruiz will call. IBAN:\\nES91 2100 0418 4502 0005 1332",'
        ' "row": "dni\\t12345678Z", "mail": "Mail:\\nana.ruiz@example.com"}'
    )
    batch = _escape_engine().pseudonymize([text])
    assert batch.texts == (
        '{"note": "Hello,\\n[PERSON_1] will call. IBAN:\\n[IBAN_1]",'
        ' "row": "dni\\t[NATIONAL_ID_1]", "mail": "Mail:\\n[EMAIL_1]"}',
    )
    assert _restored(batch) == [text]


def test_an_email_with_escaped_letters_is_replaced_whole() -> None:
    batch = _escape_engine().pseudonymize(
        ['{"email": "mar\\u00eda.n\\u00fa\\u00f1ez@example.com"}']
    )
    assert batch.texts == ('{"email": "[EMAIL_1]"}',)
    assert _restored(batch) == ['{"email": "maría.núñez@example.com"}']


def test_a_nested_document_is_decoded_level_after_level() -> None:
    texts = [
        '{"payload": "{\\"customer\\": \\"Jos\\\\u00e9 P\\\\u00e9rez\\"}"}',
        '{"payload": "{\\"note\\": \\"Hi\\\\nAna Ruiz\\"}"}',
    ]
    batch = _escape_engine().pseudonymize(texts)
    assert batch.texts == (
        '{"payload": "{\\"customer\\": \\"[PERSON_1]\\"}"}',
        '{"payload": "{\\"note\\": \\"Hi\\\\n[PERSON_2]\\"}"}',
    )
    assert _restored(batch)[0] == '{"payload": "{\\"customer\\": \\"José Pérez\\"}"}'


def test_a_shorter_form_written_with_escapes_is_a_variant_of_the_person() -> None:
    batch = _escape_engine().pseudonymize(
        ["Customer José Pérez asked.", '{"contact": "Sr. P\\u00e9rez"}']
    )
    assert batch.texts[1] == '{"contact": "Sr. [PERSON_1_B]"}'
    assert _restored(batch)[1] == '{"contact": "Sr. Pérez"}'


class _OnlyIn:
    """Test detector: the words of a WordListDetector, reported in one text only."""

    def __init__(self, text: str, words: dict[str, str]) -> None:
        self.name = "only-in"
        self._text = text
        self._words = WordListDetector(words, name=self.name)

    def detect(self, text: str) -> list[Span]:
        return self._words.detect(text) if text == self._text else []


def test_propagation_replaces_a_value_written_with_escapes() -> None:
    first = "Customer Lucía Núñez asked."
    engine = Pseudonymizer([_OnlyIn(first, {"Lucía Núñez": "PERSON"})])
    texts = [first, '{"customer": "Luc\\u00eda N\\u00fa\\u00f1ez"}']
    analysis = engine.analyze(texts)
    escaped = "Luc\\u00eda N\\u00fa\\u00f1ez"
    start = texts[1].index(escaped)
    assert [(span.start, span.end, span.source) for span in analysis[1]] == [
        (start, start + len(escaped), "propagation")
    ]
    assert engine.pseudonymize(texts).texts[1] == '{"customer": "[PERSON_1]"}'


def test_a_placeholder_written_with_escapes_becomes_a_literal_restored_as_written() -> None:
    text = '{"note": "ask [PERSON\\u005f1]"}'
    batch = _escape_engine().pseudonymize(["José Pérez called.", text])
    assert batch.texts[1] == '{"note": "ask [LITERAL_1]"}'
    assert _restored(batch)[1] == text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("C:\\Users\\bob\\notes", "C:\\Users\\[PERSON_1]\\notes"),
        ("Bob\\bob", "[PERSON_1]\\[PERSON_1]"),
        ('{"path": "C:\\\\Users\\\\bob"}', '{"path": "C:\\\\Users\\\\[PERSON_1]"}'),
    ],
)
def test_a_value_after_a_backslash_is_still_found_in_the_text_as_written(
    text: str, expected: str
) -> None:
    assert _escape_engine().pseudonymize([text]).texts == (expected,)


def test_a_text_without_escapes_is_detected_once_as_written() -> None:
    log: list[tuple[str, str]] = []
    words = _Recording(WordListDetector(WORDS, name="words"), log)
    rules = _Recording(RuleDetector(), log)
    engine = Pseudonymizer([words, rules], contextual=[_contextual(log)])
    text = "Alice wrote to ana@example.com\nfrom C:/Users/Bob."
    batch = engine.pseudonymize([text])
    assert log == [("words", text), ("rules", text), ("context", text)]
    assert batch.texts == ("[PERSON_1] wrote to [EMAIL_1]\nfrom C:/Users/[PERSON_2].",)


def test_a_text_with_escapes_is_detected_as_written_and_decoded_but_labels_skip_contextual() -> (
    None
):
    log: list[tuple[str, str]] = []
    words = _Recording(WordListDetector(WORDS, name="words"), log)
    engine = Pseudonymizer([words], contextual=[_contextual(log)])
    text, label = '{"a": "Alice\\nBob"}', "Bob\\tAlice"
    engine.pseudonymize([text, label], labels={1})
    assert log == [
        ("words", text),
        ("context", text),
        ("words", '{"a": "Alice\nBob"}'),
        ("context", '{"a": "Alice\nBob"}'),
        ("words", label),
        ("words", "Bob\tAlice"),
    ]


def test_analyze_returns_ranges_of_the_text_as_written() -> None:
    text = '{"c": "Jos\\u00e9 P\\u00e9rez", "d": "x\\nAna Ruiz"}'
    spans = _escape_engine().analyze([text])[0]
    assert [text[span.start : span.end] for span in spans] == [
        "Jos\\u00e9 P\\u00e9rez",
        "Ana Ruiz",
    ]


def test_an_artefact_of_reading_an_escape_as_characters_loses_to_the_decoded_span() -> None:
    # As written, the rule reads "nana.ruiz@example.com" and "u00f1ez@example.com"; both start
    # inside an escape sequence and overlap the decoded form's spans, so they are dropped.
    texts = ["Mail:\\nana.ruiz@example.com", "mu\\u00f1ez@example.com"]
    batch = _escape_engine().pseudonymize(texts)
    assert batch.texts == ("Mail:\\n[EMAIL_1]", "[EMAIL_2]")
    keys = sorted(entity.key for entity in batch.mapping.entities())
    assert keys == ["ana.ruiz@example.com", "muñez@example.com"]


class _PerText:
    """Test detector: fixed spans for each text it is given, none for any other."""

    def __init__(self, spans: dict[str, list[Span]]) -> None:
        self.name = "per-text"
        self._spans = spans

    def detect(self, text: str) -> list[Span]:
        return self._spans.get(text, [])


def test_a_span_that_ends_inside_an_escape_loses_to_the_decoded_span() -> None:
    raw, decoded = "ab\\u00e9cd", "abécd"
    detector = _PerText(
        {
            raw: [Span(0, 4, "PERSON", 0.99, "per-text", PRIORITY_ML)],  # ends inside the escape
            decoded: [Span(0, 5, "PERSON", 0.5, "per-text", PRIORITY_ML)],
        }
    )
    batch = Pseudonymizer([detector]).pseudonymize([raw])
    assert batch.texts == ("[PERSON_1]",)
    assert _restored(batch) == ["abécd"]


def test_the_contextual_filter_reads_the_decoded_surface() -> None:
    contextual = WordListDetector({"user": "PERSON"}, name="context")
    engine = Pseudonymizer([], contextual=[contextual])
    assert engine.pseudonymize(["Creates a us\\u0065r."]).texts == ("Creates a us\\u0065r.",)


def test_the_allow_list_reads_the_decoded_surface() -> None:
    engine = Pseudonymizer(
        [DictionaryDetector([Term("José Pérez", "PERSON")])], allow_list=["José Pérez"]
    )
    text = '{"customer": "Jos\\u00e9 P\\u00e9rez"}'
    assert engine.pseudonymize([text]).texts == (text,)


def test_a_capitalised_name_word_written_with_an_escaped_capital_is_replaced() -> None:
    engine = Pseudonymizer([DictionaryDetector([Term("Rose Brown", "PERSON")])], person_tokens=True)
    batch = engine.pseudonymize(["Rose Brown called.", "\\u0042rown called back."])
    assert batch.texts == ("[PERSON_1] called.", "[PERSON_1_B] called back.")
    assert _restored(batch)[1] == "Brown called back."


_ESCAPED_TOKENS = st.sampled_from(
    [
        "Alice", "Bob", "ACME", "bob", "acme", "\\", "n", "t", "b", "u00e9", "u0041", '"',
        " ", "\n", "x", "[", "]", "PERSON_1",
    ]
)  # fmt: skip


@_PROPERTY
@given(st.lists(st.lists(_ESCAPED_TOKENS, max_size=14).map("".join), max_size=4))
def test_no_detected_surface_remains_in_the_output_or_its_decoded_form(texts: list[str]) -> None:
    batch = _engine().pseudonymize(texts)
    for entity in batch.mapping.entities():
        if entity.entity_type != "LITERAL" and len(entity.key) >= 3:
            pattern = build_term_pattern(entity.surface)
            for text in batch.texts:
                assert not pattern.search(text)
                assert not any(pattern.search(form.text) for form in decodings(text))


# Values written with percent-encoding or HTML character references (slice 29) ---------------


def test_a_percent_encoded_email_is_replaced_restored_decoded_and_one_entity_with_the_plain() -> (
    None
):
    texts = [
        "Unsubscribe: https://example.com/u?email=ana.lopez%40example.org",
        "ana.lopez@example.org",
    ]
    batch = _escape_engine().pseudonymize(texts)
    assert batch.texts == ("Unsubscribe: https://example.com/u?email=[EMAIL_1]", "[EMAIL_1]")
    assert _restored(batch)[0] == "Unsubscribe: https://example.com/u?email=ana.lopez@example.org"
    assert len(batch.mapping) == 1


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("<p>Contacto: Jos&eacute; P&eacute;rez</p>", "<p>Contacto: [PERSON_1]</p>"),
        ("<p>Contacto: Jos&#233;&#32;P&#xe9;rez</p>", "<p>Contacto: [PERSON_1]</p>"),
        ("?who=Jos%C3%A9+P%C3%A9rez&lang=es", "?who=[PERSON_1]&lang=es"),
        ("?who=Jos%C3%A9%20P%C3%A9rez", "?who=[PERSON_1]"),
        ('title="Jos&amp;#233; P&amp;#233;rez"', 'title="[PERSON_1]"'),
    ],
    ids=["named", "numeric", "form", "percent", "escaped-twice"],
)
def test_a_dictionary_term_written_with_encodings_is_replaced_whole_and_restored_decoded(
    text: str, expected: str
) -> None:
    batch = _escape_engine().pseudonymize([text])
    assert batch.texts == (expected,)
    assert _restored(batch) == [expected.replace("[PERSON_1]", "José Pérez")]


def test_a_detected_url_keeps_its_encodings_and_restores_byte_for_byte() -> None:
    url = "https://example.com/a%2Fb?c=50%25&amp;d=1&mail=ana.lopez%40example.org"
    batch = _with_url().pseudonymize([f"See {url} now"])
    assert batch.texts == ("See [URL_1] now",)
    # Since slice 44 (decision 3, approved by the maintainer) the address inside the URL is an
    # entity without an occurrence, with its decoded surface.
    assert [(entity.entity_type, entity.surface) for entity in batch.mapping.entities()] == [
        ("URL", url),
        ("EMAIL", "ana.lopez@example.org"),
    ]
    assert _restored(batch) == [f"See {url} now"]


def test_a_detected_url_still_gets_its_json_escapes_decoded() -> None:
    batch = _with_url().pseudonymize(["See https:\\/\\/example.com\\/a%2Fb now"])
    assert batch.texts == ("See [URL_1] now",)
    assert _restored(batch) == ["See https://example.com/a%2Fb now"]


@pytest.mark.parametrize("written", ["%5BPERSON_1%5D", "&#91;PERSON_1&#93;", "&lbrack;PERSON_1]"])
def test_a_placeholder_written_with_encodings_becomes_a_literal_restored_as_written(
    written: str,
) -> None:
    batch = _escape_engine().pseudonymize(["José Pérez called.", f"ask {written}"])
    assert batch.texts[1] == "ask [LITERAL_1]"
    assert _restored(batch)[1] == f"ask {written}"


def test_a_text_with_ampersands_and_percent_signs_and_nothing_to_decode_is_detected_once() -> None:
    log: list[tuple[str, str]] = []
    words = _Recording(WordListDetector(WORDS, name="words"), log)
    rules = _Recording(RuleDetector(), log)
    engine = Pseudonymizer([words, rules], contextual=[_contextual(log)])
    text = "Alice at R&D: 50% of AT&T, ana@example.com & co."
    batch = engine.pseudonymize([text])
    assert log == [("words", text), ("rules", text), ("context", text)]
    assert batch.texts == ("[PERSON_1] at R&D: 50% of AT&T, [EMAIL_1] & co.",)


def test_a_text_with_encodings_is_detected_as_written_and_decoded() -> None:
    log: list[tuple[str, str]] = []
    words = _Recording(WordListDetector(WORDS, name="words"), log)
    engine = Pseudonymizer([words], contextual=[_contextual(log)])
    text = "From &#65;lice to Bob%20Smith"
    batch = engine.pseudonymize([text])
    decoded = "From Alice to Bob Smith"
    assert log == [("words", text), ("context", text), ("words", decoded), ("context", decoded)]
    assert batch.texts == ("From [PERSON_1] to [PERSON_2]%20Smith",)


def test_a_term_written_with_plus_in_a_percent_encoded_text_is_replaced_as_written() -> None:
    batch = _escape_engine().pseudonymize(["?who=Ana+Ruiz&mail=ana.ruiz%40example.org"])
    assert batch.texts == ("?who=[PERSON_1]&mail=[EMAIL_1]",)
    assert _restored(batch) == ["?who=Ana+Ruiz&mail=ana.ruiz@example.org"]


def test_a_shorter_form_written_with_references_is_a_variant_of_the_person() -> None:
    batch = _escape_engine().pseudonymize(
        ["Customer José Pérez asked.", "<td>Sr. P&eacute;rez</td>"]
    )
    assert batch.texts == ("Customer [PERSON_1] asked.", "<td>Sr. [PERSON_1_B]</td>")
    assert _restored(batch)[1] == "<td>Sr. Pérez</td>"


@pytest.mark.parametrize(
    "text",
    [
        "José Pérez\\u004aos\\u00e9 Pérez",
        "José Pérez&#74;os&eacute; Pérez",
        "José Pérez%4Aos%C3%A9 Pérez",
    ],
    ids=["json-escapes", "references", "percent"],
)
def test_a_value_glued_to_an_encoded_occurrence_of_it_is_replaced_whole(text: str) -> None:
    # Read decoded, the two occurrences touch and neither has a word boundary between them;
    # once the first is replaced, the second would be readable.
    batch = _escape_engine().pseudonymize([text])
    assert batch.texts == ("[PERSON_1][PERSON_1]",)


def test_propagation_replaces_a_value_written_with_percent_escapes_or_references() -> None:
    first = "Alicia Gómez called."
    engine = Pseudonymizer([_OnlyIn(first, {"Alicia Gómez": "PERSON"})])
    texts = [first, "?q=Alicia%20G%C3%B3mez", "<b>Alicia G&oacute;mez</b>"]
    analysis = engine.analyze(texts)
    assert [(span.start, span.end, span.source) for span in analysis[1]] == [(3, 22, "propagation")]
    assert engine.pseudonymize(texts).texts[1:] == ("?q=[PERSON_1]", "<b>[PERSON_1]</b>")


_ENCODED_TOKENS = st.sampled_from(
    [
        "Alice", "Bob", "ACME", "bob", "lice", "A", "%41", "%40", "%C3%A9", "%20", "+", "&#65;",
        "&#64;", "&eacute;", "&nbsp;", "&amp;", "%25", " ", "x", "[", "]", "PERSON_1", "%5B",
        "%5D", "\\", "u0041",
    ]
)  # fmt: skip


@_PROPERTY
@given(st.lists(st.lists(_ENCODED_TOKENS, max_size=14).map("".join), max_size=4))
def test_no_detected_surface_remains_in_the_output_or_its_fully_decoded_form(
    texts: list[str],
) -> None:
    batch = _engine().pseudonymize(texts)
    for entity in batch.mapping.entities():
        if entity.entity_type != "LITERAL" and len(entity.key) >= 3:
            pattern = build_term_pattern(entity.surface)
            for text in batch.texts:
                assert not pattern.search(text)
                assert not any(pattern.search(form.text) for form in decodings(text))


# A value glued to a propagated occurrence (slice 39) ----------------------------------------

_GLUED_TO_PROPAGATED = [
    "alice%42ob Bob Alice",
    "alice&#66;ob Bob Alice",
    "alice" + chr(92) + "u0042ob Bob Alice",
]


def _assert_no_detected_surface_left(batch: PseudonymizedBatch) -> None:
    for entity in batch.mapping.entities():
        if entity.entity_type != "LITERAL" and len(entity.key) >= 3:
            pattern = build_term_pattern(entity.surface)
            for text in batch.texts:
                assert not pattern.search(text)
                assert not any(pattern.search(form.text) for form in decodings(text))


@pytest.mark.parametrize("text", _GLUED_TO_PROPAGATED, ids=["percent", "reference", "json"])
def test_a_value_glued_to_a_propagated_occurrence_is_replaced(text: str) -> None:
    # `alice` is found only by propagation; read decoded, `Bob` is glued to it.
    assert _texts([text]) == ("[PERSON_2][PERSON_1] [PERSON_1] [PERSON_2]",)


@pytest.mark.parametrize("text", _GLUED_TO_PROPAGATED, ids=["percent", "reference", "json"])
def test_a_value_glued_to_a_propagated_occurrence_restores_to_its_entities(text: str) -> None:
    # A propagated occurrence restores as its entity's surface, as every propagated one does.
    assert _restored(_engine().pseudonymize([text])) == ["AliceBob Bob Alice"]


def test_the_hypothesis_example_with_percent_escapes_holds_no_detected_surface() -> None:
    batch = _engine().pseudonymize(["bob%41lice%40Alice%40Bob"])
    assert batch.texts == ("[PERSON_2][PERSON_1]%40[PERSON_1]%40[PERSON_2]",)
    _assert_no_detected_surface_left(batch)


def test_a_value_glued_on_both_sides_after_propagation_is_still_no_occurrence() -> None:
    # Once `bob` is blanked, `Alice` still has `Bob` glued after it: no boundary in either form.
    assert _texts(["bob%41lice%42ob Alice Bob"]) == (
        "[PERSON_2]%41lice%42ob [PERSON_1] [PERSON_2]",
    )


def test_propagation_searches_again_until_a_pass_finds_nothing_new(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[int] = []
    masked = engine_module._masked

    def counting(text: str, spans: Sequence[Span]) -> Decoded:
        calls.append(len(spans))
        return masked(text, spans)

    monkeypatch.setattr(engine_module, "_masked", counting)
    _engine().pseudonymize(["bob%41lice Alice Bob"])
    # The detected values; then `bob` added; then `Alice` added, and a pass finds nothing new.
    assert calls == [2, 3, 4]


def test_a_text_without_escapes_is_never_searched_again(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    masked = engine_module._masked

    def counting(text: str, spans: Sequence[Span]) -> Decoded:
        calls.append(len(spans))
        return masked(text, spans)

    monkeypatch.setattr(engine_module, "_masked", counting)
    assert _texts(["bob Alice Bob alice"]) == ("[PERSON_2] [PERSON_1] [PERSON_2] [PERSON_1]",)
    assert calls == []


def test_a_variant_found_by_name_linking_and_glued_through_an_escape_is_replaced() -> None:
    terms = [Term("Ana María López", "PERSON"), Term("Quintanova", "ORG")]
    engine = Pseudonymizer([DictionaryDetector(terms)], person_tokens=True, org_tokens=True)
    batch = engine.pseudonymize(["Firma: López%51uintanova. Ana María López, de Quintanova."])
    assert batch.texts == ("Firma: [PERSON_1_B][ORG_1]. [PERSON_1], de [ORG_1].",)
    _assert_no_detected_surface_left(batch)


_GLUED_TOKENS = st.sampled_from(
    [
        "bob", "alice", "Alice", "Bob", "%41", "%42", "&#65;", "&#66;", "lice", "ob",
        "bob%41lice", "alice&#66;ob",
    ]
)  # fmt: skip
# Words of one to three tokens, between spaces: a glued pair needs a boundary on each side.
_GLUED_TEXTS = st.lists(
    st.lists(_GLUED_TOKENS, min_size=1, max_size=3).map("".join), max_size=6
).map(" ".join)


@_PROPERTY
@given(st.lists(_GLUED_TEXTS, max_size=3))
def test_no_detected_surface_remains_next_to_a_propagated_occurrence(texts: list[str]) -> None:
    _assert_no_detected_surface_left(_engine().pseudonymize(texts))


def test_glued_propagated_occurrences_cost_little_on_a_long_text() -> None:
    text = "Alice Bob " + "bob%41lice alice%42ob " * 2700  # about 60 kB
    start = time.perf_counter()
    _engine().pseudonymize([text])
    assert time.perf_counter() - start < 2.0


# Hyphens and dashes (slice 30) ---------------------------------------------------------------


def test_a_value_written_with_two_different_dashes_is_one_entity_restored_as_seen_first() -> None:
    batch = Pseudonymizer([RuleDetector()]).pseudonymize(
        ["SSN 078-05-1120", "ssn 078\u201305\u20131120"]
    )
    assert batch.texts == ("SSN [NATIONAL_ID_1]", "ssn [NATIONAL_ID_1]")
    assert _restored(batch) == ["SSN 078-05-1120", "ssn 078-05-1120"]


def test_a_dictionary_term_written_with_another_hyphen_is_the_same_entity() -> None:
    engine = Pseudonymizer([DictionaryDetector([Term("Ana-María López", "PERSON")])])
    batch = engine.pseudonymize(["Hola Ana\u2011María López", "y Ana-María López"])
    assert batch.texts == ("Hola [PERSON_1]", "y [PERSON_1]")


def test_propagation_finds_a_surface_written_with_another_hyphen() -> None:
    contextual = WordListDetector({"Jean-Pierre Dupont": "PERSON"})
    engine = Pseudonymizer([], contextual=[contextual])
    texts = ["Met Jean-Pierre Dupont.", "Then Jean\u2011Pierre Dupont left."]
    assert engine.pseudonymize(texts).texts == ("Met [PERSON_1].", "Then [PERSON_1] left.")
    sources = [span.source for span in engine.analyze(texts)[1]]
    assert sources == ["propagation"]


def test_an_allow_list_entry_drops_a_value_written_with_another_dash() -> None:
    engine = Pseudonymizer([WordListDetector({"Norte\u2013Sur": "ORG"})], allow_list=["Norte-Sur"])
    assert engine.pseudonymize(["Paid Norte\u2013Sur."]).texts == ("Paid Norte\u2013Sur.",)


# Invisible characters (slice 31) -----------------------------------------------------------

_INVISIBLE_TERMS = [
    Term("Ana María López", "PERSON"),
    Term("Logística Norte-Sur S.L.", "ORG"),
]
# (value, index inside it where the reproduction inserts a character)
_INVISIBLE_VALUES = [
    ("SSN: 078-05-1120", 10),
    ("4111 1111 1111 1111", 7),
    ("ES91 2100 0418 4502 0005 1332", 12),
    ("12345678Z", 4),
    ("+34 612 345 678", 6),
    ("ana.lopez@example.org", 6),
    ("Ana María López", 12),
    ("Logística Norte-Sur S.L.", 13),
]


def _invisible_engine(**kwargs: object) -> Pseudonymizer:
    detectors = [DictionaryDetector(_INVISIBLE_TERMS), RuleDetector()]
    return Pseudonymizer(detectors, person_tokens=True, org_tokens=True, **kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize("char", REPRODUCED, ids=[f"U+{ord(c):04X}" for c in REPRODUCED])
@pytest.mark.parametrize(("value", "at"), _INVISIBLE_VALUES, ids=lambda v: str(v)[:12])
def test_a_value_with_an_invisible_character_inside_is_replaced_whole_and_restored_as_written(
    value: str, at: int, char: str
) -> None:
    written = f"Contacto {value[:at]}{char}{value[at:]}."
    plain = _invisible_engine().pseudonymize([f"Contacto {value}."])
    batch = _invisible_engine().pseudonymize([written])
    assert batch.texts == plain.texts
    assert char not in batch.texts[0]
    assert _restored(batch) == [written]


def test_a_value_with_and_without_a_soft_hyphen_is_one_entity_restored_as_seen_first() -> None:
    batch = _invisible_engine().pseudonymize(["Hola Ana María Ló\u00adpez.", "Y Ana María López."])
    assert batch.texts == ("Hola [PERSON_1].", "Y [PERSON_1].")
    assert _restored(batch) == ["Hola Ana María Ló\u00adpez.", "Y Ana María Ló\u00adpez."]


def test_a_placeholder_written_with_a_zero_width_space_becomes_a_literal_restored_as_written() -> (
    None
):
    written = "[PERSON\u200b_1]"
    batch = _invisible_engine().pseudonymize(["Ana María López called.", f"ask {written}"])
    assert batch.texts[1] == "ask [LITERAL_1]"
    assert _restored(batch)[1] == f"ask {written}"


def test_an_allow_list_entry_drops_a_value_written_with_an_invisible_character() -> None:
    engine = _invisible_engine(allow_list=["Ana María López"])
    text = "Hola Ana María Ló\u00adpez."
    assert engine.pseudonymize([text]).texts == (text,)


def test_a_value_read_from_a_removed_invisible_character_on_loses_to_the_decoded_form() -> None:
    # As written, a card starts right after the soft hyphen (`0 4111 1111 1111 1111` passes the
    # Luhn check); read without it, the 0 ends the SSN.
    batch = _invisible_engine().pseudonymize(["SSN: 078-05-112\u00ad0 4111 1111 1111 1111"])
    assert batch.texts == ("SSN: [NATIONAL_ID_1] [CREDIT_CARD_1]",)


def test_invisible_characters_outside_every_value_change_nothing_but_themselves() -> None:
    text = "\ufeffHola\u200e Ana María López,\u2060 4111 1111 1111 1111\u200b."
    batch = _invisible_engine().pseudonymize([text])
    assert batch.texts == ("\ufeffHola\u200e [PERSON_1],\u2060 [CREDIT_CARD_1]\u200b.",)
    assert _restored(batch) == [text]


_INVISIBLE_ITEMS = st.sampled_from(
    [value for value, _ in _INVISIBLE_VALUES] + ["Hola", "pago", "y", "the", "con", "Norte"]
)
# A space or `) ` puts two numbers in one run of digit groups, where an invisible character
# before a hyphen lets a card candidate start after it and straddle both: the merge of slice 32
# replaces every digit, as the property below checks, but with fewer placeholders than the text
# without it, so no separator here is one of those.
_SEPARATORS = st.sampled_from([", ", ". ", "\n", ": ", " (", "; "])
_INSERTED = st.sampled_from([*REPRODUCED, "\U000e0041", "\u200b\u200b"])


@st.composite
def _text_with_invisible_characters(draw: st.DrawFn) -> tuple[str, str]:
    items = draw(st.lists(_INVISIBLE_ITEMS, min_size=1, max_size=6))
    text = items[0]
    for item in items[1:]:
        text += draw(_SEPARATORS) + item
    insertions = draw(
        st.lists(st.tuples(st.integers(0, len(text)), _INSERTED), min_size=1, max_size=4)
    )
    written = text
    for position, char in sorted(insertions, reverse=True):
        written = written[:position] + char + written[position:]
    return text, written


@_PROPERTY
@given(_text_with_invisible_characters())
def test_invisible_characters_anywhere_give_the_output_of_the_text_without_them(
    texts: tuple[str, str],
) -> None:
    plain, written = texts
    expected = _invisible_engine().pseudonymize([plain]).texts[0]
    batch = _invisible_engine().pseudonymize([written])
    assert visible(batch.texts[0]) == expected
    # A value written twice with other invisible characters restores as the form seen first.
    assert [visible(text) for text in _restored(batch)] == [visible(written)]


# Values next to another number (slice 32) ------------------------------------------------------


def _numbers_engine(terms: list[Term] | None = None) -> Pseudonymizer:
    detectors: list[object] = [RuleDetector()]
    if terms is not None:
        detectors.insert(0, DictionaryDetector(terms))
    return Pseudonymizer(detectors)  # type: ignore[arg-type]


def test_a_phone_number_and_a_card_that_a_card_candidate_straddles_leave_no_digit() -> None:
    text = "Contacto: +43 1 234 5678 4111 1111 1111 1111 gracias"
    batch = _numbers_engine().pseudonymize([text])
    assert not any(char.isdigit() for char in batch.texts[0].replace("_1]", "]"))
    assert _restored(batch) == [text]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Ref 782-77-8477 on file", "Ref [NATIONAL_ID_1] on file"),
        ("Ref (782-77-8477) on file", "Ref ([NATIONAL_ID_1]) on file"),
        ("Tel (612 345 678) ok", "Tel ([PHONE_1]) ok"),
        ("+34 612 345 678 4111 1111 1111 1111", "[PHONE_1] [CREDIT_CARD_1]"),
        ("+34 612 345 678) 12345678Z", "[PHONE_1]) [NATIONAL_ID_1]"),
        ("612 345 678\u20134111 1111 1111 1111", "[PHONE_1]\u2013[CREDIT_CARD_1]"),
    ],
)
def test_values_next_to_another_number_get_their_own_placeholders(text: str, expected: str) -> None:
    batch = _numbers_engine().pseudonymize([text])
    assert batch.texts == (expected,)
    assert _restored(batch) == [text]


def test_a_dictionary_term_overlapping_a_phone_number_is_joined_with_it() -> None:
    engine = _numbers_engine([Term("Centralita 612", "PHONE")])
    batch = engine.pseudonymize(["Centralita 612 345 678"])
    assert batch.texts == ("[PHONE_2]",)
    assert _restored(batch) == ["Centralita 612 345 678"]


_SENSITIVE_NUMBERS = ["4111 1111 1111 1111", "12345678Z", "078-05-1120"]
_ADJACENT_ITEMS = [
    "+34 612 345 678",
    "612 345 678",
    "0034 612 345 678",
    "612 34 56 78",
    "+1 415 555 0123",
    "(415) 555-0123",
    "415-555-0123",
    "+44 20 7946 0123",
    *_SENSITIVE_NUMBERS,
    "3",
    "2026",
    "28013",
    "100234",
]
# Every way of the reproduction but a hyphen, which joins a card or an SSN to the number next to
# it (slice 30, decision 4).
_JOINTS = [" ", "   ", "\u00a0", ") ", " (", "\u2013", "\u2014", "\u2212", ", ", ". ", " / "]


def _folded(text: str) -> str:
    """`text` with its dashes and no-break spaces read as keys read them."""
    return unicodedata.normalize("NFKC", hyphen_minus(text))


@st.composite
def _adjacent_numbers(draw: st.DrawFn) -> tuple[str, list[tuple[int, int]]]:
    """A text of phone numbers and other numbers, and the ranges of its sensitive values."""
    items = draw(st.lists(st.sampled_from(_ADJACENT_ITEMS), min_size=2, max_size=5))
    text, ranges = "Contacto: ", []
    for index, item in enumerate(items):
        if index:
            text += draw(st.sampled_from(_JOINTS))
        if item not in ("3", "2026", "28013", "100234"):
            ranges.append((len(text), len(text) + len(item)))
        text += item
    return text + " gracias", ranges


@_PROPERTY
@given(_adjacent_numbers())
def test_no_digit_of_a_phone_number_card_ssn_or_dni_next_to_other_numbers_is_left(
    case: tuple[str, list[tuple[int, int]]],
) -> None:
    text, ranges = case
    engine = _numbers_engine()
    covered = {i for span in engine.analyze([text])[0] for i in range(span.start, span.end)}
    for start, end in ranges:
        assert all(i in covered for i in range(start, end) if text[i].isdigit()), text
    # Overlapping values become one span, joining the dash or space between them; two such spans
    # that differ only in it are one entity, restored as the form seen first (slice 30).
    assert [_folded(restored) for restored in _restored(engine.pseudonymize([text]))] == [
        _folded(text)
    ]


@st.composite
def _adjacent_numbers_with_invisible_characters(
    draw: st.DrawFn,
) -> tuple[str, list[tuple[int, int]]]:
    """A text of `_adjacent_numbers` with invisible characters inserted anywhere, and the
    ranges of its sensitive values, each still holding its own characters."""
    text, ranges = draw(_adjacent_numbers())
    marks = [0] * (len(text) + 1)  # how many characters are inserted before each position
    insertions = draw(st.lists(st.tuples(st.integers(0, len(text)), _INSERTED), max_size=4))
    for position, char in sorted(insertions, reverse=True):
        text = text[:position] + char + text[position:]
        for later in range(position, len(marks)):
            marks[later] += len(char)
    return text, [(start + marks[start], end + marks[end - 1]) for start, end in ranges]


@_PROPERTY
@given(_adjacent_numbers_with_invisible_characters())
def test_no_digit_of_adjacent_values_is_left_with_invisible_characters_anywhere(
    case: tuple[str, list[tuple[int, int]]],
) -> None:
    text, ranges = case
    engine = _numbers_engine()
    covered = {i for span in engine.analyze([text])[0] for i in range(span.start, span.end)}
    for start, end in ranges:
        assert all(i in covered for i in range(start, end) if text[i].isdigit()), text
    # A value written twice with other invisible characters restores as the form seen first.
    assert [_folded(visible(restored)) for restored in _restored(engine.pseudonymize([text]))] == [
        _folded(visible(text))
    ]


# Other forms of digits and letters (slice 33) ------------------------------------------------

_FORMS_TERMS = [
    Term("Ana María López", "PERSON"),
    Term("Oficina Norte-Sur S.L.", "ORG"),
]


def _forms_engine(**kwargs: object) -> Pseudonymizer:
    detectors = [DictionaryDetector(_FORMS_TERMS), RuleDetector()]
    return Pseudonymizer(detectors, person_tokens=True, org_tokens=True, **kwargs)  # type: ignore[arg-type]


_WRITTEN_IN_ANOTHER_FORM = [
    pytest.param(name, value, at, change, id=f"{way}-{name}")
    for way, change, _ in FORM_WAYS
    if way not in ESCAPED_WAYS
    for name, value, at in FORM_VALUES
    if change(value, at) != value
]


@pytest.mark.parametrize(("name", "value", "at", "change"), _WRITTEN_IN_ANOTHER_FORM)
def test_a_value_written_in_another_form_is_replaced_whole_and_restored_as_written(
    name: str, value: str, at: int | None, change: Callable[[str, int | None], str]
) -> None:
    written = form_context(name, change(value, at)) + "."
    plain = _forms_engine().pseudonymize([form_context(name, value) + "."])
    batch = _forms_engine().pseudonymize([written])
    assert batch.texts == plain.texts
    assert _restored(batch) == [written]


def test_a_card_in_arabic_indic_digits_and_in_ascii_is_one_entity_restored_as_seen_first() -> None:
    card = digits_in(DIGIT_FORMS["arabic-indic"], "4111 1111 1111 1111")
    batch = _forms_engine().pseudonymize([f"Tarjeta {card}.", "Otra vez 4111 1111 1111 1111."])
    assert batch.texts == ("Tarjeta [CREDIT_CARD_1].", "Otra vez [CREDIT_CARD_1].")
    assert _restored(batch) == [f"Tarjeta {card}.", f"Otra vez {card}."]


def test_a_placeholder_written_in_full_width_forms_becomes_a_literal_restored_as_written() -> None:
    written = full_width("[PERSON_1]")
    batch = _forms_engine().pseudonymize(["Ana María López called.", f"ask {written}"])
    assert batch.texts[1] == "ask [LITERAL_1]"
    assert _restored(batch)[1] == f"ask {written}"


def test_an_allow_list_entry_drops_a_value_written_in_mathematical_letters() -> None:
    engine = _forms_engine(allow_list=["Ana María López"])
    text = "Firma: " + mathematical("Ana María López", MATH_BOLD) + "."
    assert engine.pseudonymize([text]).texts == (text,)


def test_characters_in_another_form_outside_every_value_change_nothing_but_themselves() -> None:
    comma = full_width(",")
    year = digits_in(DIGIT_FORMS["arabic-indic"], "2024")
    text = f"Hola{comma} Ana María López{comma} año {year}: 4111 1111 1111 1111."
    batch = _forms_engine().pseudonymize([text])
    assert batch.texts == (f"Hola{comma} [PERSON_1]{comma} año {year}: [CREDIT_CARD_1].",)
    assert _restored(batch) == [text]


def _another_form(char: str, choice: int) -> str:
    """One other form of an ASCII character, picked by `choice`, or the character itself."""
    if "0" <= char <= "9":
        zero = DIGIT_ZEROS[choice % len(DIGIT_ZEROS)]
        return digits_in(zero, char)
    if char.isascii() and char.isalpha():
        return [full_width(char), mathematical(char, MATH_BOLD)][choice % 2]
    if char in "@.+-,:(;":
        return full_width(char)
    return char


@st.composite
def _text_in_other_forms(draw: st.DrawFn) -> tuple[str, list[tuple[int, int]]]:
    """A text of the reproduction's values, words and separators, with characters replaced by
    another form at random, and the ranges of its values."""
    pieces = draw(
        st.lists(
            st.one_of(
                st.sampled_from([value for _, value, _ in FORM_VALUES]).map(lambda v: (v, True)),
                st.sampled_from(["Hola", "pago", "y", "the", "con"]).map(lambda w: (w, False)),
            ),
            min_size=1,
            max_size=6,
        )
    )
    text = ""
    ranges: list[tuple[int, int]] = []
    for index, (piece, is_value) in enumerate(pieces):
        if index:
            text += draw(st.sampled_from([", ", ". ", "\n", ": ", " (", "; "]))
        written = piece
        for letters in ("ffi", "fi", "fl", "ff"):
            if letters in written and draw(st.booleans()):
                written = written.replace(letters, ligatures(letters))
        out = []
        for char in written:
            out.append(
                _another_form(char, draw(st.integers(0, 199))) if draw(st.booleans()) else char
            )
        written = "".join(out)
        if is_value:
            ranges.append((len(text), len(text) + len(written)))
        text += written
    return text, ranges


@_PROPERTY
@given(_text_in_other_forms())
def test_no_character_of_a_value_written_in_other_forms_is_left(
    case: tuple[str, list[tuple[int, int]]],
) -> None:
    text, ranges = case
    engine = _forms_engine()
    covered = {i for span in engine.analyze([text])[0] for i in range(span.start, span.end)}
    for start, end in ranges:
        assert all(i in covered for i in range(start, end) if not text[i].isspace()), text
    # A value written twice in other forms restores as the form seen first.
    assert [_folded(folded(restored)) for restored in _restored(engine.pseudonymize([text]))] == [
        _folded(folded(text))
    ]


# A + for a space in a URL query or a form body (slice 34) ------------------------------------

_PLUS_TERMS = [Term("Juan Ruiz Gil", "PERSON"), Term("Norte Sur Logistics", "ORG")]
# (key, value, its placeholder)
_PLUS_VALUES = [
    ("iban", "ES91 2100 0418 4502 0005 1332", "[IBAN_1]"),
    ("card", "4111 1111 1111 1111", "[CREDIT_CARD_1]"),
    ("tel", "612 345 678", "[PHONE_1]"),
    ("tel", "+34 612 345 678", "[PHONE_1]"),
    ("dni", "12345678 Z", "[NATIONAL_ID_1]"),
    ("ssn", "078 05 1120", "[NATIONAL_ID_1]"),
    ("who", "Juan Ruiz Gil", "[PERSON_1]"),
    ("org", "Norte Sur Logistics", "[ORG_1]"),
]


def _plus_engine() -> Pseudonymizer:
    return Pseudonymizer([DictionaryDetector(_PLUS_TERMS), RuleDetector()])


@pytest.mark.parametrize(
    "place",
    ["Ver https://example.com/pay?{key}={value}&ok=1 hoy", "POST body: {key}={value}&amount=10"],
    ids=["url-query", "form-body"],
)
@pytest.mark.parametrize(("key", "value", "placeholder"), _PLUS_VALUES, ids=lambda v: str(v)[:12])
def test_a_value_written_with_plus_in_a_query_or_a_form_body_is_replaced_and_restored_as_written(
    place: str, key: str, value: str, placeholder: str
) -> None:
    text = place.format(key=key, value=value.replace(" ", "+"))
    batch = _plus_engine().pseudonymize([text])
    assert batch.texts == (place.format(key=key, value=placeholder),)
    assert _restored(batch) == [text]


def test_a_value_written_with_plus_and_plainly_gets_two_placeholders_each_restored_as_written() -> (
    None
):
    text = "Ver https://example.com/?who=Juan+Ruiz+Gil y Juan Ruiz Gil"
    batch = _plus_engine().pseudonymize([text])
    assert batch.texts == ("Ver https://example.com/?who=[PERSON_1] y [PERSON_2]",)
    assert _restored(batch) == [text]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7+ab\n"
            "cdefgh+ijkl==\n-----END PRIVATE KEY-----",
            "[SECRET_1]",
        ),
        (
            "2019-01-28T09:05:28Z INFO auth: login succeeded user=ana+billing@mail.example.com "
            "ip=192.0.2.10",
            "2019-01-28T09:05:28Z INFO auth: login succeeded user=[EMAIL_1] ip=[IP_ADDRESS_1]",
        ),
    ],
    ids=["pem-key", "log-pairs"],
)
def test_a_plus_outside_a_query_or_a_form_body_changes_nothing(text: str, expected: str) -> None:
    assert not decode(text).changed
    batch = _plus_engine().pseudonymize([text])
    assert batch.texts == (expected,)
    assert _restored(batch) == [text]


# A + for a space in prose or a log line (slice 36) ----------------------------------------------

# The values of slice 34 but the national phone number, which a sum could be (decision 1), and the
# SSN, which needs its keyword (decision 3): in the log line its key names it.
_PROSE_PLUS_VALUES = [
    value for value in _PLUS_VALUES if value[1] not in ("612 345 678", "078 05 1120")
]


@pytest.mark.parametrize(
    "place",
    # The comma keeps the IBAN of the reproduction from taking the word after it: "1332 gracias"
    # passes the mod-97 check, and the rule does not check the length of a country's IBAN.
    ["Datos: {value}, gracias", "level=info {key}={value} status=ok"],
    ids=["prose", "log-line"],
)
@pytest.mark.parametrize(
    ("key", "value", "placeholder"), _PROSE_PLUS_VALUES, ids=lambda v: str(v)[:12]
)
def test_a_value_written_with_plus_in_prose_or_a_log_line_is_replaced_and_restored_as_written(
    place: str, key: str, value: str, placeholder: str
) -> None:
    text = place.format(key=key, value=value.replace(" ", "+"))
    batch = _plus_engine().pseudonymize([text])
    assert batch.texts == (place.format(key=key, value=placeholder),)
    assert _restored(batch) == [text]


def test_an_ssn_written_with_plus_under_its_key_in_a_log_line_is_replaced() -> None:
    text = "level=info ssn=078+05+1120 status=ok"
    batch = _plus_engine().pseudonymize([text])
    assert batch.texts == ("level=info ssn=[NATIONAL_ID_1] status=ok",)
    assert _restored(batch) == [text]


def test_a_value_written_with_plus_in_prose_and_plainly_gets_two_placeholders() -> None:
    text = "Wire ES91+2100+0418+4502+0005+1332, not ES91 2100 0418 4502 0005 1332."
    batch = _plus_engine().pseudonymize([text])
    assert batch.texts == ("Wire [IBAN_1], not [IBAN_2].",)
    assert _restored(batch) == [text]


def test_a_value_written_with_plus_in_a_query_and_in_prose_is_one_entity() -> None:
    text = "Ver https://example.com/?who=Juan+Ruiz+Gil y pregunta a Juan+Ruiz+Gil hoy"
    batch = _plus_engine().pseudonymize([text])
    assert batch.texts == ("Ver https://example.com/?who=[PERSON_1] y pregunta a [PERSON_1] hoy",)
    assert _restored(batch) == [text]


def test_a_national_phone_written_with_plus_is_replaced_by_propagation_of_its_plain_form() -> None:
    batch = _plus_engine().pseudonymize(["Llama al 612 345 678.", "Total: 612+345+678"])
    assert batch.texts == ("Llama al [PHONE_1].", "Total: [PHONE_1]")
    assert _restored(batch) == ["Llama al 612 345 678.", "Total: 612 345 678"]


def test_a_national_phone_number_written_with_plus_alone_stays() -> None:
    batch = _plus_engine().pseudonymize(["Total: 612+345+678 = ?"])
    assert batch.texts == ("Total: 612+345+678 = ?",)


def test_the_words_of_a_name_written_only_with_plus_are_not_linked() -> None:
    engine = Pseudonymizer([DictionaryDetector(_PLUS_TERMS), RuleDetector()], person_tokens=True)
    batch = engine.pseudonymize(["Ask Juan+Ruiz+Gil. Later Ruiz called."])
    assert batch.texts == ("Ask [PERSON_1]. Later Ruiz called.",)


def test_a_card_written_with_plus_after_a_phone_number_and_a_dash_is_replaced() -> None:
    text = "Contacto: 612 345 678\u20134111+1111+1111+1111"
    batch = _plus_engine().pseudonymize([text])
    assert batch.texts == ("Contacto: [PHONE_1]\u2013[CREDIT_CARD_1]",)
    assert _restored(batch) == [text]


def test_a_term_written_with_plus_inside_an_address_is_absorbed_by_the_address() -> None:
    # Found by the security review: the + joiner let the term cut the address, which slice 37
    # now has absorb it; the term stays an entity, which the audit finds written with + too.
    engine = Pseudonymizer(
        [DictionaryDetector([Term("Project Falcon", "PROJECT")]), RuleDetector()]
    )
    text = "write to project+falcon@ops.example.org"
    batch = engine.pseudonymize([text])
    assert batch.texts == ("write to [EMAIL_1]",)
    assert _restored(batch) == [text]
    audit = audit_outbound({"x_note": "Project+Falcon"}, batch.mapping, min_length=3)
    assert audit.leaked_entities == 1


# A US SSN without hyphens as the value of a key that names it (slice 35) ----------------------


def _rules_engine() -> Pseudonymizer:
    return Pseudonymizer([RuleDetector()])


def test_a_bare_ssn_whose_key_names_an_ssn_is_replaced() -> None:
    batch = _rules_engine().pseudonymize(["ssn", "078051120"], keys={1: "ssn"})
    assert batch.texts == ("ssn", "[NATIONAL_ID_1]")
    assert _restored(batch) == ["ssn", "078051120"]


@pytest.mark.parametrize("keys", [{1: "order_id"}, {}], ids=["other-key", "no-key"])
def test_a_bare_ssn_whose_key_names_no_ssn_is_not_replaced(keys: dict[int, str]) -> None:
    batch = _rules_engine().pseudonymize(["ssn", "078051120"], keys=keys)
    assert batch.texts == ("ssn", "078051120")


def test_a_bare_ssn_found_under_a_key_is_replaced_elsewhere_in_the_batch() -> None:
    texts = ["078051120", "Call about 078051120 today."]
    batch = _rules_engine().pseudonymize(texts, keys={0: "ssn"})
    assert batch.texts == ("[NATIONAL_ID_1]", "Call about [NATIONAL_ID_1] today.")


def test_a_key_is_read_on_the_decoded_form_of_its_text() -> None:
    value = full_width("078051120")
    assert _rules_engine().pseudonymize([value]).texts == (value,)
    batch = _rules_engine().pseudonymize([value], keys={0: "ssn"})
    assert batch.texts == ("[NATIONAL_ID_1]",)
    assert _restored(batch) == [value]


def test_a_detector_without_detect_keyed_runs_detect_on_a_keyed_text() -> None:
    assert _engine().pseudonymize(["Alice"], keys={0: "ssn"}).texts == ("[PERSON_1]",)


@pytest.mark.parametrize("keys", [{1: "ssn"}, {-1: "ssn"}, {0: "ssn", 5: "ssn"}])
def test_a_key_outside_the_texts_raises_value_error_without_text(keys: dict[int, str]) -> None:
    engine = _rules_engine()
    with pytest.raises(ValueError, match="keys") as excinfo:
        engine.pseudonymize(["078051120"], keys=keys)
    assert "078051120" not in str(excinfo.value)
    with pytest.raises(ValueError, match="keys"):
        engine.analyze(["078051120"], keys=keys)


def test_analyze_with_keys_gives_the_spans_pseudonymize_replaces() -> None:
    spans = _rules_engine().analyze(["ssn", "078051120"], keys={1: "ssn"})
    assert [[(span.start, span.end, span.entity_type) for span in found] for found in spans] == [
        [],
        [(0, 9, "NATIONAL_ID")],
    ]


_DIGIT_TEXTS = st.lists(st.text(alphabet="0123456789 -SsNn:x", max_size=20), max_size=4)


@_PROPERTY
@given(_DIGIT_TEXTS, st.sampled_from(["order_id", "zip", "id", ""]), st.data())
def test_keys_that_name_no_ssn_give_the_output_without_keys(
    texts: list[str], key: str, data: st.DataObject
) -> None:
    indexes = data.draw(st.sets(st.integers(0, len(texts) - 1)) if texts else st.just(set()))
    engine = _rules_engine()
    plain = engine.pseudonymize(texts)
    assert engine.pseudonymize(texts, keys={}).texts == plain.texts
    assert engine.pseudonymize(texts, keys=dict.fromkeys(indexes, key)).texts == plain.texts


def test_a_bare_ssn_under_a_key_in_another_form_is_replaced_wherever_it_appears() -> None:
    # Slice 46: the key is read as a text is read; the message names no SSN keyword.
    texts = ["Is 078051120 still on file?", "078051120"]
    batch = _rules_engine().pseudonymize(texts, keys={1: full_width("ssn")})
    assert batch.texts == ("Is [NATIONAL_ID_1] still on file?", "[NATIONAL_ID_1]")


def test_a_key_that_names_an_ssn_only_as_written_reads_a_value_found_only_decoded() -> None:
    # Slice 46: `ssn` U+200B `number` names an SSN as written, `ssnnumber` does not, and the
    # value is read only in its decoded form, which the engine reads under the same key.
    zwsp = chr(0x200B)
    batch = _rules_engine().pseudonymize(
        ["078" + zwsp + "051120"], keys={0: "ssn" + zwsp + "number"}
    )
    assert batch.texts == ("[NATIONAL_ID_1]",)


def test_a_value_read_under_two_readings_of_its_key_is_replaced_whole() -> None:
    # Slice 46, after the security review: `password` as written gives the whole value and
    # `Authorization` decoded its credential after the scheme word; the engine merges them into
    # one secret, and the credential stays an entity of its own, as a secret's inner values do
    # since slice 43, so it is replaced wherever else the request writes it.
    batch = _rules_engine().pseudonymize(
        ["hunter two", "two hunters"], keys={0: "password" + full_width("Authorization")}
    )
    assert batch.texts == ("[SECRET_1]", "[SECRET_2] hunters")


# A dictionary term inside an email, a secret or an IBAN (slice 37) -----------------------------

_INSIDE_TERMS = [Term("Quintanova", "ORG"), Term("West", "ORG"), Term("Lote 4111", "PROJECT")]
_PEM_HEAD, _PEM_TAIL = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASC", "BKcwggSjAgEAAoIBAQC7"


def _pem_key(body: str) -> str:
    return "-----BEGIN " + "PRIVATE KEY-----\n" + body + "\n-----END " + "PRIVATE KEY-----"


def _inside_engine(*terms: Term) -> Pseudonymizer:
    return Pseudonymizer([DictionaryDetector([*_INSIDE_TERMS, *terms]), RuleDetector()])


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Write to ana.ortiz@quintanova.example.com today.", "Write to [EMAIL_1] today."),
        ("Write to ana.ortiz+quintanova@example.org today.", "Write to [EMAIL_1] today."),
        ("Write to quintanova-ana.ortiz@example.org today.", "Write to [EMAIL_1] today."),
        ("key: " + _pem_key(_PEM_HEAD + "+Quintanova/" + _PEM_TAIL), "key: [SECRET_1]"),
        ("Use " + "sk-" + "proj-Quintanova-" + "Ab1x" * 6 + " now.", "Use [SECRET_1] now."),
        ("IBAN GB82 WEST 1234 5698 7654 32 ok", "IBAN [IBAN_1] ok"),
    ],
    ids=["email-domain", "email-subaddress", "email-local-part", "pem-key", "token", "iban"],
)
def test_a_value_with_a_dictionary_term_inside_is_replaced_whole_and_restored_as_written(
    text: str, expected: str
) -> None:
    batch = _inside_engine().pseudonymize([text])
    assert batch.texts == (expected,)
    assert _restored(batch) == [text]


def test_a_term_inside_an_address_and_alone_gives_an_email_and_the_term() -> None:
    batch = _inside_engine().pseudonymize(["ana.ortiz@quintanova.example.com and Quintanova"])
    assert batch.texts == ("[EMAIL_1] and [ORG_1]",)


def test_an_address_listed_as_a_person_or_as_an_alias_keeps_its_type_and_variant() -> None:
    listed = Term("ana.ortiz@example.org", "PERSON")
    alias = Term("Bea Ruiz", "PERSON", aliases=("bea.ruiz@example.org",))
    batch = _inside_engine(listed, alias).pseudonymize(
        ["From ana.ortiz@example.org.", "Bea Ruiz wrote from bea.ruiz@example.org."]
    )
    assert batch.texts == ("From [PERSON_1].", "[PERSON_2] wrote from [PERSON_2_B].")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Lote 4111 1111 1111 1111", "[PROJECT_2]"),
        ("Lote 612 345 678", "[PROJECT_3]"),
    ],
    ids=["card", "phone"],
)
def test_a_term_with_digits_that_cuts_a_card_or_a_phone_number_is_joined_with_it(
    text: str, expected: str
) -> None:
    # Slice 37 left these to the term, which sent the rest of the number (slice 50).
    engine = _inside_engine(Term("Lote 612", "PROJECT"))
    batch = engine.pseudonymize(["Lote 4111", text])
    assert batch.texts[1] == expected


@pytest.mark.parametrize(
    ("term", "text", "expected"),
    [
        (
            Term("quintanova.example.com", "EMAIL"),
            "Write to ana.ortiz@quintanova.example.com today.",
            "Write to [EMAIL_1] today.",
        ),
        (
            Term("Quintanova", "SECRET"),
            "Use " + "sk-" + "proj-Quintanova-" + "Ab1x" * 6 + " now.",
            "Use [SECRET_1] now.",
        ),
    ],
    ids=["email", "token"],
)
def test_a_term_of_the_value_s_own_type_inside_it_is_absorbed_too(
    term: Term, text: str, expected: str
) -> None:
    batch = Pseudonymizer([DictionaryDetector([term]), RuleDetector()]).pseudonymize([text])
    assert batch.texts == (expected,)
    assert _restored(batch) == [text]


def test_an_absorbed_term_stays_an_entity_that_the_audit_searches_for() -> None:
    batch = _inside_engine().pseudonymize(["Write to ana.ortiz@quintanova.example.com today."])
    assert batch.texts == ("Write to [EMAIL_1] today.",)
    assert (
        audit_outbound({"x_note": "Quintanova"}, batch.mapping, min_length=3).leaked_entities == 1
    )


def test_an_absorbed_term_takes_its_number_in_the_order_of_the_text() -> None:
    engine = _inside_engine(Term("Globex", "ORG"))
    batch = engine.pseudonymize(["ana.ortiz@quintanova.example.com and Globex, then Quintanova"])
    assert batch.texts == ("[EMAIL_1] and [ORG_2], then [ORG_1]",)


def test_a_value_absorbed_with_a_term_that_sticks_out_leaves_no_entity_of_its_own() -> None:
    # The term ends after the address, so the address's own span is widened, not kept: only the
    # term, of a higher layer, stays an entity without an occurrence.
    engine = Pseudonymizer([DictionaryDetector([Term("example.com Corp", "ORG")]), RuleDetector()])
    text = "Write to ana@example.com Corp today. Then bob@example.org."
    batch = engine.pseudonymize([text])
    assert batch.texts == ("Write to [EMAIL_1] today. Then [EMAIL_2].",)
    assert _restored(batch) == [text]


# An IBAN at its country's length, and a value glued to a number (slice 38) ----------------------

_GLUED_IBAN = "ES91 2100 0418 4502 0005 1332"
_GLUED_CARD = "4111 1111 1111 1111"
_GLUED_TOKEN = "sk-" + "Ab1x" * 6


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (f"Datos: {_GLUED_IBAN} gracias", "Datos: [IBAN_1] gracias"),
        (f"Datos: {_GLUED_IBAN} gracias@example.org", "Datos: [IBAN_1] [EMAIL_1]"),
        (
            f"Datos: {_GLUED_IBAN} gracias.equipo.soporte.clientes@example.org",
            "Datos: [IBAN_1] [EMAIL_1]",
        ),
        (f"Datos: {_GLUED_IBAN}hola", "Datos: [IBAN_1]hola"),
        ("Datos: ES9121000418450200051332hola", "Datos: [IBAN_1]hola"),
        (f"ana@example.org.{_GLUED_IBAN}", "[EMAIL_1]"),
        ("ana@example.org." + _GLUED_IBAN.replace(" ", "+"), "[EMAIL_1]"),
        (f"{_GLUED_IBAN}.ana@example.org", "[EMAIL_1]"),
        (f"{_GLUED_IBAN}.ana.garcia.lopez.martinez@example.org", "[EMAIL_1]"),
        (f"key {_GLUED_TOKEN}_{_GLUED_IBAN}", "key [SECRET_1]"),
        (f"ana@example.org.{_GLUED_CARD}", "[EMAIL_1]"),
        (f"{_GLUED_CARD}.ana@example.org", "[EMAIL_1]"),
        (f"key {_GLUED_TOKEN}_{_GLUED_CARD}", "key [SECRET_1]"),
        ("ana@example.org.12345678 Z", "[EMAIL_1]"),
        ("+34 612 345 678.ana@example.org", "[EMAIL_1]"),
        (f"{_GLUED_CARD}-{_GLUED_TOKEN}", "[CREDIT_CARD_1]-[SECRET_1]"),
    ],
    ids=[
        "word-after",
        "email-after",
        "long-email-after",
        "glued-word",
        "glued-compact",
        "email-then-iban",
        "email-then-iban-plus",
        "iban-then-email",
        "iban-then-long-email",
        "token-then-iban",
        "email-then-card",
        "card-then-email",
        "token-then-card",
        "email-then-dni",
        "phone-then-email",
        "card-hyphen-token",
    ],
)
def test_an_iban_at_its_length_and_a_value_glued_to_a_number_are_replaced_whole(
    text: str, expected: str
) -> None:
    batch = _rules_engine().pseudonymize([text])
    assert batch.texts == (expected,)
    assert _restored(batch) == [text]


def test_a_number_an_email_absorbs_is_an_entity_numbered_where_it_starts() -> None:
    other = "GB82 WEST 1234 5698 7654 32"
    batch = _rules_engine().pseudonymize([f"Write to ana@example.org.{_GLUED_IBAN}, then {other}."])
    assert batch.texts == ("Write to [EMAIL_1], then [IBAN_2].",)
    audit = audit_outbound({"x_note": f"IBAN {_GLUED_IBAN}"}, batch.mapping, min_length=3)
    assert (audit.leaked_entities, audit.leaked_types) == (1, ("IBAN",))


def test_the_reading_that_won_before_stays_an_entity_and_takes_its_number() -> None:
    # Without the email group, `ana@example.org.4111` beat the card: it stays an entity, so the
    # next address is `[EMAIL_3]`.
    batch = _rules_engine().pseudonymize([f"ana@example.org.{_GLUED_CARD}, then bob@example.org"])
    assert batch.texts == ("[EMAIL_1], then [EMAIL_3]",)
    assert sorted((entity.entity_type, entity.surface) for entity in batch.mapping.entities()) == [
        ("CREDIT_CARD", _GLUED_CARD),
        ("EMAIL", "ana@example.org.4111"),
        ("EMAIL", f"ana@example.org.{_GLUED_CARD}"),
        ("EMAIL", "bob@example.org"),
    ]


@pytest.mark.parametrize(
    "text",
    [f"Write to ana.vidal@example.org.{_GLUED_IBAN} now.", f"{_GLUED_IBAN}.ana.vidal@example.org"],
    ids=["email-then-iban", "iban-then-email"],
)
def test_a_name_the_number_left_to_the_ml_layer_stays_an_entity(text: str) -> None:
    # Without the email group the IBAN beat the address, and the ML layer's name inside it won.
    engine = Pseudonymizer([RuleDetector(), WordListDetector({"ana.vidal": "PERSON"})])
    batch = engine.pseudonymize([text])
    assert "[EMAIL_1]" in batch.texts[0]
    audit = audit_outbound({"x_note": "ana.vidal"}, batch.mapping, min_length=3)
    assert (audit.leaked_entities, audit.leaked_types) == (1, ("PERSON",))


def test_a_name_inside_an_email_that_wins_anyway_stays_no_entity() -> None:
    engine = Pseudonymizer([RuleDetector(), WordListDetector({"ana.vidal": "PERSON"})])
    batch = engine.pseudonymize([f"ana.vidal@example.org.{_GLUED_CARD}"])
    assert batch.texts == ("[EMAIL_1]",)
    assert "PERSON" not in {entity.entity_type for entity in batch.mapping.entities()}


def test_a_name_whose_first_word_passes_the_check_after_an_iban_is_not_cut() -> None:
    # `ES91 … 1332 Ortiz` passes the mod-97 check: `main` sent `Vidal`.
    engine = Pseudonymizer([RuleDetector(), WordListDetector({"Ortiz Vidal": "PERSON"})])
    batch = engine.pseudonymize([f"Titular: {_GLUED_IBAN} Ortiz Vidal"])
    assert batch.texts == ("Titular: [IBAN_1] [PERSON_1]",)


def test_an_email_and_a_name_of_the_ml_layer_that_cross_are_one_value() -> None:
    engine = Pseudonymizer([RuleDetector(), WordListDetector({"Vidal ana": "PERSON"})])
    batch = engine.pseudonymize(["From Vidal ana@example.org today"])
    assert batch.texts == ("From [EMAIL_2] today",)


def test_a_merged_number_the_resolution_replaced_stays_an_entity_and_is_propagated() -> None:
    # `4502 0005 1332 0007` passes the Luhn check: without the email group the card and the IBAN
    # merge into one IBAN that beats the address. That run stays an entity, so propagation
    # replaces it whole where no rule reads it (double spaces).
    texts = [f"ana@example.org.{_GLUED_IBAN} 0007", "ES91  2100  0418  4502  0005  1332  0007"]
    batch = _rules_engine().pseudonymize(texts)
    assert batch.texts == ("[EMAIL_1]", "[IBAN_2]")
    assert _restored(batch)[0] == texts[0]


def test_a_number_inside_an_address_a_term_cuts_stays_an_entity() -> None:
    engine = Pseudonymizer([DictionaryDetector([Term("Quintanova", "ORG")]), RuleDetector()])
    batch = engine.pseudonymize([f"ana@quintanova.example.org.{_GLUED_CARD}"])
    assert batch.texts == ("[EMAIL_1]",)
    audit = audit_outbound({"x_note": _GLUED_CARD}, batch.mapping, min_length=3)
    assert (audit.leaked_entities, audit.leaked_types) == (1, ("CREDIT_CARD",))


def test_an_iban_and_a_card_that_cross_stay_one_merged_entity() -> None:
    # An IBAN gets no pass of its own layer: the numbers that cut it merge with it (slice 32), and
    # its parts are no entities.
    text = f"Pay {_GLUED_IBAN} 0007 now"
    batch = _rules_engine().pseudonymize([text])
    assert batch.texts == ("Pay [IBAN_1] now",)
    assert [(entity.entity_type, entity.surface) for entity in batch.mapping.entities()] == [
        ("IBAN", f"{_GLUED_IBAN} 0007")
    ]


def test_a_span_kept_where_the_group_s_own_email_covers_it_is_propagated() -> None:
    # A model's email span (mapped by the operator) that covers the group is returned as it is
    # by the pass: the person the resolution replaced inside it stays an entity anyway.
    email = WordListDetector({"ana.vidal at example dot org": "EMAIL"}, score=0.6)
    person = WordListDetector({"ana.vidal": "PERSON"}, name="fake2", score=0.9)
    # The fakes match case-sensitively, so only propagation finds the person in the second text.
    batch = Pseudonymizer([email, person]).pseudonymize(
        ["Escribe a ana.vidal at example dot org", "Firmado: ANA.VIDAL"]
    )
    assert batch.texts == ("Escribe a [EMAIL_1]", "Firmado: [PERSON_1]")
    alone = Pseudonymizer([email, person]).pseudonymize(["Escribe a ana.vidal at example dot org"])
    audit = audit_outbound({"x_note": "ana.vidal"}, alone.mapping, min_length=3)
    assert (audit.leaked_entities, audit.leaked_types) == (1, ("PERSON",))


def test_the_spans_kept_inside_absorbed_groups_are_found_in_n_log_n() -> None:
    # 50,000 addresses each glued to a card: about 0.1 s locally; comparing every span with every
    # absorbed group, as a first version did, takes minutes.
    before = [
        span
        for start in range(0, 50_000 * 40, 40)
        for span in (
            Span(start, start + 20, EMAIL, 1.0, "rules", PRIORITY_RULE),
            Span(start + 16, start + 35, CREDIT_CARD, 1.0, "rules", PRIORITY_RULE),
        )
    ]
    after = absorb_overlaps(before, EMAIL, only_when_cut=True, same_layer=True)
    remaining = set(after)
    removed = [span for span in before if span not in remaining]
    started = time.perf_counter()
    kept = _replaced_inside(before, after, removed, set())
    assert time.perf_counter() - started < 15.0
    assert kept == [span for span in before if span.entity_type == EMAIL]


def test_only_the_spans_inside_an_absorbed_group_and_not_kept_yet_are_returned() -> None:
    email = Span(0, 20, EMAIL, 1.0, "rules", PRIORITY_RULE)
    card = Span(16, 35, CREDIT_CARD, 1.0, "rules", PRIORITY_RULE)
    lone = Span(50, 70, EMAIL, 1.0, "rules", PRIORITY_RULE)
    before = [email, card, lone]
    after = absorb_overlaps(before, EMAIL, only_when_cut=True, same_layer=True)
    assert after == [Span(0, 35, EMAIL, 1.0, "rules", PRIORITY_RULE), lone]
    assert _replaced_inside(before, after, [email, card], set()) == [email]
    assert _replaced_inside(before, after, [email, card], {email}) == []


# A value inside a secret found by its name stays an entity (slice 43, security review) -------


def test_a_name_inside_a_value_under_a_secret_key_is_still_replaced_in_a_key() -> None:
    # A tool input {"secret": "Ana Ruiz has the vault code", "approvals": {"Ana Ruiz": true}}:
    # the secret covers the name, which a contextual detector finds there and nowhere else.
    engine = Pseudonymizer([RuleDetector()], contextual=[_contextual()])
    texts = ["Ana Ruiz has the vault code", "Ana Ruiz"]
    batch = engine.pseudonymize(texts, labels={1}, keys={0: "secret"})
    assert batch.texts == ("[SECRET_1]", "[PERSON_1]")
    assert _restored(batch) == texts


def test_an_address_inside_a_value_under_a_secret_key_is_audited() -> None:
    batch = _rules_engine().pseudonymize(["reset for ana@example.org"], keys={0: "secret"})
    assert batch.texts == ("[SECRET_1]",)
    audit = audit_outbound({"user": "ana@example.org"}, batch.mapping, min_length=3)
    assert audit.leaked_types == ("EMAIL",)


def test_a_value_with_the_bounds_of_the_secret_is_one_entity() -> None:
    # The address and the secret have the same bounds: one wins, and the other is not kept.
    batch = _rules_engine().pseudonymize(["ana@example.org"], keys={0: "password"})
    assert batch.texts == ("[EMAIL_1]",)
    assert [entity.entity_type for entity in batch.mapping.entities()] == ["EMAIL"]


def test_two_secrets_that_overlap_are_replaced_as_one() -> None:
    # A value found by its name ends at `;`, and the URL password in it runs past it: both are
    # replaced (found by the second security review).
    text = "password=postgres://app:Zq7v;Px3L@db/app"
    batch = _rules_engine().pseudonymize([text])
    assert batch.texts == ("password=[SECRET_1]@db/app",)
    assert _restored(batch) == [text]


def test_the_values_inside_a_secret_are_resolved_before_they_stay_entities() -> None:
    # Two overlapping values inside a secret: only the one their resolution accepts stays.
    inner = WordListDetector({"Ana Example": "PERSON", "Example Corp": "ORG"}, name="inner")
    engine = Pseudonymizer([RuleDetector(), inner])
    batch = engine.pseudonymize(["Ana Example Corp"], keys={0: "password"})
    assert batch.texts == ("[SECRET_1]",)
    # The longer value, `Example Corp`, wins their resolution.
    assert sorted(entity.entity_type for entity in batch.mapping.entities()) == ["ORG", "SECRET"]


def test_every_secret_inside_a_merged_secret_stays_an_entity() -> None:
    # The URL password that the value found by its name cuts is replaced elsewhere too (found by
    # the third security review).
    texts = ["password=postgres://app:Zq7v;Px3L@db/app", "psql also rejects Zq7v;Px3L"]
    batch = _rules_engine().pseudonymize(texts)
    assert batch.texts[0] == "password=[SECRET_1]@db/app"
    assert re.fullmatch(r"psql also rejects \[SECRET_\d\]", batch.texts[1])
    audit = audit_outbound({"x": "Zq7v;Px3L"}, batch.mapping, min_length=3)
    assert audit.leaked_types == ("SECRET",)


# A backslash before punctuation or a space (slice 48) ---------------------------------------

_BS = chr(92)
_BACKSLASH_TERMS = [
    Term("Ana María López", "PERSON"),
    Term("Logística Norte-Sur S.L.", "ORG"),
    Term("Quintanova", "ORG"),
]


def _backslash_engine(**kwargs: object) -> Pseudonymizer:
    detectors = [DictionaryDetector(_BACKSLASH_TERMS), RuleDetector()]
    return Pseudonymizer(detectors, person_tokens=True, org_tokens=True, **kwargs)  # type: ignore[arg-type]


def _escaped(text: str, marks: str = string.punctuation + " ") -> str:
    return "".join(_BS + char if char in marks else char for char in text)


def _renumbered(*texts: str) -> tuple[str, ...]:
    """The texts with the placeholders of each type numbered in the order they appear."""
    seen: dict[str, dict[str, int]] = {}

    def number(match: re.Match[str]) -> str:
        numbers = seen.setdefault(match[1], {})
        return f"[{match[1]}_{numbers.setdefault(match[2], len(numbers) + 1)}]"

    return tuple(re.sub(r"\[([A-Z_]+)_(\d+)\]", number, text) for text in texts)


_PASSWORD_48 = "Zq7v" + "_Px3L" + "-m9Kd"
_BACKSLASH_VALUES = [
    ("quilezana_ortiz@example.org", "EMAIL"),
    ("ana.vidal+crm@example.org", "EMAIL"),
    ("078-05-1120", "NATIONAL_ID"),
    ("12.345.678-Z", "NATIONAL_ID"),
    ("4111 1111 1111 1111", "CREDIT_CARD"),
    ("ES91-2100-0418-4502-0005-1332", "IBAN"),
    ("+34 612 345 678", "PHONE"),
    ("(415) 555-2671", "PHONE"),
    ("192.0.2.44", "IP_ADDRESS"),
    ("Ana María López", "PERSON"),
    ("Logística Norte-Sur S.L.", "ORG"),
    ("ghp_" + "aB3x" * 9, "SECRET"),
]


@pytest.mark.parametrize(("value", "kind"), _BACKSLASH_VALUES, ids=lambda v: str(v)[:14])
def test_a_value_written_with_backslashes_is_replaced_whole_and_restored_without_them(
    value: str, kind: str
) -> None:
    batch = _backslash_engine().pseudonymize([f"Nota: {_escaped(value)}, y {value}."])
    assert _renumbered(*batch.texts) == (f"Nota: [{kind}_1], y [{kind}_1].",)
    assert _restored(batch) == [f"Nota: {value}, y {value}."]


def test_a_secret_under_a_name_written_with_backslashes_is_replaced() -> None:
    engine = _backslash_engine()
    text = f"api{_BS}_key: {_escaped(_PASSWORD_48, '_-')} y {_PASSWORD_48}"
    batch = engine.pseudonymize([text])
    assert _renumbered(*batch.texts) == (f"api{_BS}_key: [SECRET_1] y [SECRET_1]",)


def test_a_value_bounded_only_by_a_backslash_that_is_kept_is_still_replaced() -> None:
    # Without its backslash the `_` is a letter of the word before it; with it, the line break
    # decoded, the word stands alone.
    text = f"{_BS}nQuintanova{_BS}_"
    assert _backslash_engine().pseudonymize([text]).texts == (f"{_BS}n[ORG_1]{_BS}_",)
    # Since slice 49 a `_` with nothing after it bounds a word: here a letter follows it.
    text = f"{_BS}nQuintanova{_BS}_x"
    assert _backslash_engine().pseudonymize([text]).texts == (f"{_BS}n[ORG_1]{_BS}_x",)


def test_a_secret_next_to_a_placeholder_written_with_a_backslash_is_still_replaced() -> None:
    batch = _backslash_engine().pseudonymize([f"password={'Zq7v' + 'Px3Lm9'}{_BS}[EMAIL_1]x"])
    assert batch.texts == ("password=[SECRET_1][LITERAL_1]x",)


@pytest.mark.parametrize("placeholder", ["[EMAIL_1]", f"[EMAIL{_BS}_1{_BS}]"])
def test_a_phone_number_after_a_placeholder_is_still_replaced(placeholder: str) -> None:
    # Read without its backslashes, `1] (415) 555-2671` is a number with its country code, which
    # crosses the placeholder: both are one value (slice 50).
    text = f"{placeholder}{_BS}-{_BS}(415) 555-2671"
    batch = _backslash_engine().pseudonymize([text])
    assert _renumbered(*batch.texts) == ("[PHONE_1]",)
    assert _restored(batch) == [text.replace(_BS, "")]


def test_a_placeholder_read_only_without_its_backslashes_is_a_literal_restored_as_written() -> None:
    written = f"[PERSON{_BS}_1{_BS}]"
    batch = _backslash_engine().pseudonymize(["Ana María López called.", f"ask {written}"])
    assert batch.texts[1] == "ask [LITERAL_1]"
    assert _restored(batch)[1] == f"ask {written}"


def test_two_addresses_that_only_a_backslash_separates_are_both_replaced() -> None:
    # Without the backslash the `_` ends the first address and the second starts after it.
    text = f"quilezana@example.org{_BS}_ana.vidal@example.org"
    batch = _backslash_engine().pseudonymize([text])
    assert re.fullmatch(r"\[EMAIL_\d+\]\\\[EMAIL_\d+\]", batch.texts[0]) is not None
    assert _restored(batch) == [text]


def test_a_value_next_to_the_only_escape_of_a_text_is_searched_once_it_is_blanked() -> None:
    # Once the term is blanked nothing is left to decode; the second IBAN, glued to the first, is
    # found only in the blanked text.
    iban = "ES91 2100 0418 4502 0005 1332"
    text = f"Log{_BS}u00edstica Norte-Sur S.L.&{iban}{iban}?q="
    assert _backslash_engine().pseudonymize([text]).texts == ("[ORG_1]&[IBAN_1][IBAN_1]?q=",)


def test_propagation_and_name_linking_find_a_value_written_with_backslashes() -> None:
    first = "Alicia Gómez-Vidal called."
    engine = Pseudonymizer([_OnlyIn(first, {"Alicia Gómez-Vidal": "PERSON"})], person_tokens=True)
    texts = [first, f"cd /home/Alicia{_BS} Gómez{_BS}-Vidal/docs", f"Sra. Gómez{_BS}-Vidal"]
    output = engine.pseudonymize(texts).texts
    assert output[1] == "cd /home/[PERSON_1]/docs"
    assert re.fullmatch(r"Sra\. \[PERSON_1_[B-Z]\]", output[2])


def test_an_allow_list_entry_drops_a_value_written_with_backslashes() -> None:
    engine = _backslash_engine(allow_list=["ana.vidal@example.org"])
    text = f"Write to ana.vidal{_BS}@example{_BS}.org"
    assert engine.pseudonymize([text]).texts == (text,)


def test_an_allow_list_entry_written_with_backslashes_allows_the_value_written_so() -> None:
    engine = Pseudonymizer(
        [WordListDetector({"ACME_svc": "ORG", f"ACME{_BS}_svc": "ORG"})],
        allow_list=[f"ACME{_BS}_svc"],
    )
    text = f"user ACME{_BS}_svc"
    assert engine.pseudonymize([text]).texts == (text,)
    # Written plainly it is not the entry, as without this form.
    assert engine.pseudonymize(["user ACME_svc"]).texts == ("user [ORG_1]",)


def test_a_url_written_with_backslashes_comes_back_without_them() -> None:
    engine = Pseudonymizer([RuleDetector(enabled_types={"URL"})])
    batch = engine.pseudonymize([f"See https://example.com/a{_BS}_b%2Fc now"])
    assert batch.texts == ("See [URL_1] now",)
    assert _restored(batch) == ["See https://example.com/a_b%2Fc now"]


@pytest.mark.parametrize(
    ("text", "readings"),
    [
        ("From Alice", ["From Alice"]),
        (f"From{_BS}_Alice", [f"From{_BS}_Alice", "From_Alice"]),
        (f"%46rom{_BS}_Alice", [f"%46rom{_BS}_Alice", f"From{_BS}_Alice", "From_Alice"]),
    ],
    ids=["plain", "backslashes", "both"],
)
def test_a_text_is_detected_once_in_each_form_that_differs(text: str, readings: list[str]) -> None:
    log: list[tuple[str, str]] = []
    Pseudonymizer([_Recording(WordListDetector(WORDS, name="words"), log)]).pseudonymize([text])
    assert log == [("words", reading) for reading in readings]


_BACKSLASH_SEPARATORS = st.sampled_from([", ", "; ", " | ", "\n"])


@_PROPERTY
@given(
    st.lists(
        st.tuples(
            st.sampled_from([value for value, _ in _BACKSLASH_VALUES]),
            st.sampled_from(["_@.-+", string.punctuation, string.punctuation + " "]),
            _BACKSLASH_SEPARATORS,
        ),
        min_size=1,
        max_size=5,
    )
)
def test_values_written_with_backslashes_give_the_output_of_the_values_written_plainly(
    items: list[tuple[str, str, str]],
) -> None:
    plain = "Nota: " + "".join(value + separator for value, _, separator in items)
    written = "Nota: " + "".join(
        _escaped(value, marks) + separator for value, marks, separator in items
    )
    batch = _backslash_engine().pseudonymize([written])
    expected = _backslash_engine().pseudonymize([plain]).texts[0]
    # A part of a value that the text as written gave stays an entity and takes a number.
    assert _renumbered(*batch.texts) == _renumbered(expected)
    assert _restored(batch) == [plain]


# What the text as written gives is never lost to the form without backslashes: found by the
# security review of slice 48, each case was replaced or refused before it.


class _ByReading:
    """A contextual detector that finds a name with a backslash in the text, another without."""

    name = "by-reading"

    def __init__(self, written: tuple[str, float], unescaped: tuple[str, float]) -> None:
        self._found = {True: written, False: unescaped}

    def detect(self, text: str) -> list[Span]:
        value, score = self._found[_BS in text]
        start = text.find(value)
        if start < 0:
            return []
        return [Span(start, start + len(value), "PERSON", score, self.name, PRIORITY_ML)]


def _with_terms(*terms: tuple[str, str]) -> Pseudonymizer:
    dictionary = DictionaryDetector([Term(term, kind) for term, kind in terms])
    return Pseudonymizer([dictionary, RuleDetector()])


def test_a_value_bounded_by_a_kept_backslash_is_propagated_to_a_later_text() -> None:
    texts = [f"password: Zq7v{_BS}_Px3L", f"see Zq7v{_BS}_Px3L{_BS}_old", "Zq7v_Px3L"]
    batch = Pseudonymizer([RuleDetector()]).pseudonymize(texts)
    assert batch.texts == ("password: [SECRET_1]", f"see [SECRET_1]{_BS}_old", "[SECRET_1]")


def test_a_placeholder_read_only_without_backslashes_does_not_take_a_number_found_before() -> None:
    # Without the backslash `[Tel 1]` has the shape of a placeholder.
    batch = Pseudonymizer([RuleDetector()]).pseudonymize([f"[Tel{_BS} 1] (415) 555-2671"])
    assert "555" not in batch.texts[0]


@pytest.mark.parametrize(
    ("first", "number"),
    [
        (f"{_BS}[SSN{_BS} 078051120{_BS}]", "078051120"),
        (f"SSN 078051120{_BS}@example.org", "078051120"),
        (f"4111{_BS} 1111{_BS} 1111{_BS} 1111 192.0.2.44", "192.0.2.44"),
    ],
    ids=["under-a-placeholder", "under-an-address", "under-a-card"],
)
def test_a_value_covered_by_one_read_without_backslashes_stays_an_entity(
    first: str, number: str
) -> None:
    # Only the first text lets the rules find the number.
    second = f"Then {number}.51234 again"
    batch = Pseudonymizer([RuleDetector()]).pseudonymize([first, second])
    assert number not in batch.texts[0]
    assert re.fullmatch(r"Then \[[A-Z_]+_\d\]\.51234 again", batch.texts[1])


_COLON_SECRET = "Zq7v:" + "Px3L"


@pytest.mark.parametrize(
    "second",
    [
        # An address takes the end of the secret, or its start, in a text as written or decoded.
        f"ref {_COLON_SECRET}{_BS}_x@example.org",
        f"ana{_BS}.vidal{_BS}@example{_BS}.org{_BS}.{_COLON_SECRET} ref",
        f"ana{_BS}.vidal{_BS}@example{_BS}.org{_BS}.{_COLON_SECRET.replace(':', '%3A')} ref",
    ],
    ids=["end", "start", "start-percent"],
)
def test_a_propagated_value_that_a_longer_one_cuts_is_replaced_whole(second: str) -> None:
    batch = Pseudonymizer([RuleDetector()]).pseudonymize([f'"password": "{_COLON_SECRET}"', second])
    assert "Zq7v" not in batch.texts[1]
    assert "Px3L" not in batch.texts[1]
    assert "ref" in batch.texts[1]


def test_two_addresses_joined_into_one_are_each_audited() -> None:
    text = f"quilezana@example.org{_BS}_ana.vidal@example.org"
    batch = _backslash_engine().pseudonymize([text])
    assert "example" not in batch.texts[0]
    for value in ("quilezana@example.org", "_ana.vidal@example.org"):
        assert audit_outbound([value], batch.mapping, min_length=3).leaked_entities


def test_a_term_read_without_a_backslash_does_not_cut_a_card_found_before() -> None:
    engine = _with_terms(("Lote 4111", "PROJECT"))
    batch = engine.pseudonymize([f"Lote{_BS} 4111 1111 1111 1111"])
    assert "1111" not in batch.texts[0]


def test_a_number_read_without_a_backslash_is_joined_with_the_term_it_crosses() -> None:
    # Without the backslash the number reads `1-(415) 555-2671`, with its country code.
    engine = _with_terms(("Lote 1", "PROJECT"))
    batch = engine.pseudonymize([f"Lote 1{_BS}-(415) 555-2671"])
    assert _renumbered(*batch.texts) == ("[PROJECT_1]",)
    for value in ("Lote 1", "(415) 555-2671"):
        assert audit_outbound([value], batch.mapping, min_length=3).leaked_entities


def test_two_terms_that_overlap_between_the_forms_are_both_covered() -> None:
    # As written only the second term is found; without the backslash, the first one that starts.
    engine = _with_terms(("Grupo Norte", "ORG"), ("Norte Azul", "ORG"))
    batch = engine.pseudonymize([f"De Grupo{_BS} Norte Azul.", "De Norte Azul."])
    assert _renumbered(*batch.texts) == ("De [ORG_1].", "De [ORG_2].")


@pytest.mark.parametrize(
    ("written", "unescaped"),
    [
        (("Ana María López", 0.8), ("Ana María", 0.9)),
        (("Ana María", 0.9), ("María López", 0.8)),
    ],
    ids=["shorter", "overlapping"],
)
def test_a_contextual_span_that_changes_without_backslashes_loses_no_word(
    written: tuple[str, float], unescaped: tuple[str, float]
) -> None:
    engine = Pseudonymizer([], contextual=[_ByReading(written, unescaped)])
    batch = engine.pseudonymize([f"Ana María López pidió foo{_BS}_bar"])
    assert _renumbered(*batch.texts) == (f"[PERSON_1] pidió foo{_BS}_bar",)


_ZWSP = chr(0x200B)


@pytest.mark.parametrize(
    ("texts", "fragments"),
    [
        ([f'"password": "Zq7v{_BS}&ntilde;x"', f"see Zq7v{_BS}ñx now"], ["Zq7v"]),
        ([f'"password": "Zq7v{_BS}%50x3L"', f"see Zq7v{_BS}Px3L now"], ["Zq7v"]),
        (
            [f'"password": "{_COLON_SECRET}"', f"ref {_ZWSP}{_COLON_SECRET}{_BS}_x@example.org"],
            ["Zq7v", "Px3L", "example"],
        ),
        (
            ['"password": "nPx:3L7"', f"x{_BS}nPx:3L7{_BS}_y@example.org"],
            ["Px", "3L7", "example"],
        ),
        ([f'"password": "Zq7v[ab{_BS} 12]x"', f"ref Zq7v[ab{_BS} 12]x"], ["Zq7v"]),
        (
            [
                f'"password": "{_COLON_SECRET}"',
                f"ref%20{_COLON_SECRET}192.0.2.44{_BS}_x@example.org",
            ],
            ["Zq7v", "Px3L", "192"],
        ),
    ],
    ids=["reference", "percent", "invisible", "escape", "placeholder", "blanked"],
)
def test_a_value_the_text_as_written_replaces_is_never_cut(
    texts: list[str], fragments: list[str]
) -> None:
    # Found by the second security review of slice 48.
    batch = Pseudonymizer([RuleDetector()]).pseudonymize(texts)
    assert not [part for part in fragments if any(part in text for text in batch.texts)]


def test_a_word_of_a_name_inside_a_longer_value_is_still_audited() -> None:
    engine = _with_terms(("Ana López", "PERSON"))
    engine = Pseudonymizer(engine.detectors[1:], person_tokens=True)
    texts = ["Ana López llamó", f"Escribe a López{_BS}_x@example.org"]
    batch = engine.pseudonymize(texts)
    assert "López" not in " ".join(batch.texts)
    assert audit_outbound(["López"], batch.mapping, min_length=3).leaked_entities


def test_a_value_with_a_long_run_of_backslashes_is_searched_in_linear_time() -> None:
    nested = "%" + "25" * 7 + "5C"
    start = time.perf_counter()
    batch = Pseudonymizer([RuleDetector()]).pseudonymize([f'password="Zq7v{nested * 60}x"'])
    audit_outbound(list(batch.texts), batch.mapping, min_length=3)
    assert time.perf_counter() - start < 5.0


def test_a_backslash_after_a_common_word_makes_no_entity_of_the_word() -> None:
    text = f'curl -d "{{{_BS}"q{_BS}": {_BS}"token=string{_BS}"}}"'
    batch = Pseudonymizer([RuleDetector()]).pseudonymize([text])
    assert not audit_outbound({"type": "string"}, batch.mapping, min_length=3).leaked_entities


@pytest.mark.parametrize(
    ("texts", "unread", "allow_list"),
    [
        (
            [
                f"token: your{_BS}_access{_BS}_token",
                "Replace your_access_token with yours",
            ],
            {},
            [],
        ),
        ([f"token: user{_BS}_id"], {"user_id": {"type": "string"}}, []),
        ([f"Password: {_escaped('******')}", "Password: ******"], {}, []),
        (
            [f"password: changeme{_BS}_123", "password: changeme_123"],
            {},
            ["changeme_123"],
        ),
    ],
    ids=["documentation", "property-name", "asterisks", "allow-list"],
)
def test_a_value_the_reading_without_backslashes_rejects_refuses_no_request(
    texts: list[str], unread: dict[str, object], allow_list: list[str]
) -> None:
    # Found by the third security review of slice 48. Only the backslash hides from the rules that
    # it is a placeholder, a name or a value the operator allows.
    batch = Pseudonymizer([RuleDetector()], allow_list=allow_list).pseudonymize(texts)
    assert batch.texts[1:] == tuple(texts[1:])
    payload = [*batch.texts, unread]
    assert not audit_outbound(payload, batch.mapping, min_length=3).leaked_entities


def test_a_value_the_reading_without_backslashes_rejects_restores_as_written() -> None:
    text = f"token: user{_BS}_id"
    batch = Pseudonymizer([RuleDetector()]).pseudonymize([text])
    assert batch.texts == ("token: [SECRET_1]",)
    assert _restored(batch) == [text]


def test_a_word_searched_only_capitalised_keeps_the_surface_of_the_text_as_written() -> None:
    texts = [f"Groß{_BS} Logistik GmbH y Groß Logistik", "GROSS LOGISTIK GMBH, GROSS LOGISTIK"]
    names = WordListDetector({"Groß Logistik GmbH": "ORG", "GROSS LOGISTIK GMBH": "ORG"})
    engine = Pseudonymizer([], contextual=[names], org_tokens=True)
    # Searched by its surface only, so the spelling that the text as written gives must stay.
    entity = engine.pseudonymize(texts).mapping.get(normalize_key("GROSS LOGISTIK"))
    assert entity is not None
    assert (entity.surface, entity.capitalised) == ("GROSS LOGISTIK", True)


@pytest.mark.parametrize("text", [f"C:{_BS}Users{_BS}bob7x{_BS}_old", f"abc{_ZWSP}bob7x{_BS}_old"])
def test_a_value_only_the_text_as_written_bounds_is_replaced_in_it(text: str) -> None:
    batch = Pseudonymizer([RuleDetector()]).pseudonymize([f"password{_BS}: bob7x", text])
    assert batch.texts[1] == text.replace("bob7x", "[SECRET_1]")


def test_a_union_of_detected_values_is_numbered_with_its_text() -> None:
    engine = _with_terms(("Grupo Norte", "ORG"), ("Norte Azul", "ORG"), ("Globex", "ORG"))
    texts = [f"De Grupo{_BS} Norte Azul."]
    assert engine.pseudonymize([*texts, "Globex"]).texts[:1] == engine.pseudonymize(texts).texts


def test_a_value_only_the_reading_without_backslashes_finds_restores_in_its_own_form() -> None:
    digits = digits_in(DIGIT_FORMS["arabic-indic"], "4111-1111-1111-1111")
    batch = Pseudonymizer([RuleDetector()]).pseudonymize([f"Pay {_escaped(digits, '-')}"])
    assert batch.texts == ("Pay [CREDIT_CARD_1]",)
    assert _restored(batch) == [f"Pay {digits}"]
    engine = Pseudonymizer([RuleDetector(enabled_types={"URL"})])
    batch = engine.pseudonymize([f"See https{_BS}://example.com/a%2Fb now"])
    assert _restored(batch) == ["See https://example.com/a%2Fb now"]


class _Matches:
    """A detector of the rules' layer that gives every match of a regular expression."""

    def __init__(self, pattern: str, kind: str) -> None:
        self.name = f"matches-{pattern}"
        self._pattern = re.compile(pattern)
        self._kind = kind

    def detect(self, text: str) -> list[Span]:
        return [
            Span(match.start(), match.end(), self._kind, 1.0, self.name, PRIORITY_RULE)
            for match in self._pattern.finditer(text)
        ]


# Each of the next seven kills a mutant that survived the first mutation run of slice 48.


def test_a_value_written_with_backslashes_is_audited_as_written_too() -> None:
    mapping = Pseudonymizer([RuleDetector()]).pseudonymize([f"password=Zq8{_BS}_kd7w"]).mapping
    unread = f"Zq8{_BS}_kd7w{_BS}_2"  # a whole term only while its backslashes are there
    assert audit_outbound([unread], mapping, min_length=3).leaked_entities == 1


def test_the_last_search_does_not_look_for_placeholders() -> None:
    texts = [f"[PERSON 1] y a{_BS}_b", f"[PERSON+1] y a{_BS}_b"]
    batch = Pseudonymizer([RuleDetector()]).pseudonymize(texts)
    assert batch.texts[1] == texts[1]


def test_a_text_that_is_the_same_without_backslashes_is_detected_once() -> None:
    log: list[tuple[str, str]] = []
    engine = Pseudonymizer([_Recording(WordListDetector(WORDS, name="words"), log)])
    engine.pseudonymize(["Alice", f"x{_BS}_y"])
    assert [text for _, text in log] == ["Alice", f"x{_BS}_y", "x_y"]


def test_a_word_that_one_reading_detects_in_lower_case_is_audited_in_lower_case() -> None:
    will = DictionaryDetector([Term("Will Soto", "PERSON")])
    engine = Pseudonymizer([will, _Matches("(?<=id=)will", "SECRET")], person_tokens=True)
    batch = engine.pseudonymize([f"Will Soto llama. Will viene. id{_BS}=will"])
    assert audit_outbound(["will"], batch.mapping, min_length=3).leaked_entities


def test_a_placeholder_inside_a_union_does_not_give_its_type() -> None:
    engine = Pseudonymizer([_Matches(r"zz a\\", "SECRET"), _Matches(r"a\.bc \[PERSON_1\]", "URL")])
    text = f"zz a{_BS}.bc [PERSON_1]"
    batch = engine.pseudonymize([text])
    assert _renumbered(*batch.texts) == ("[SECRET_1]",)
    assert _restored(batch) == ["zz a.bc [PERSON_1]"]


def test_the_last_search_reads_the_form_without_backslashes() -> None:
    # Found as written only, and written in the second text in a way only that form reads.
    engine = Pseudonymizer([_Matches(r"ana_q(?=\\)", "SECRET")])
    batch = engine.pseudonymize([f"ana_q{_BS}.", f"ver ana{_BS}_q"])
    assert batch.texts == (f"[SECRET_1]{_BS}.", "ver [SECRET_1]")


def test_the_last_search_goes_on_until_a_pass_finds_nothing_new() -> None:
    # In the second text each value has a boundary only once the one next to it is replaced.
    engine = Pseudonymizer(
        [
            _Matches("XQ", "SECRET"),
            _Matches(r"(?:alfa|gama)(?=\\)", "SECRET"),
            _Matches(r"(?:beta|delta)(?=\.)", "SECRET"),
        ]
    )
    texts = [f"alfa{_BS}. beta. gama{_BS}. delta.", "deltaalfa.%58Qalfa%61lfa.XQXQ"]
    batch = engine.pseudonymize(texts)
    assert "lfa.[" not in batch.texts[1].replace("deltaalfa.", "")


def test_a_later_spelling_does_not_change_what_an_earlier_text_restores() -> None:
    engine = _backslash_engine()
    texts = [f"cd /home/ana{_BS} maría{_BS} lópez", "Ana María López llamó"]
    assert _restored(engine.pseudonymize(texts))[0] == "cd /home/ana maría lópez"


def test_a_value_restores_in_the_case_it_was_detected_in() -> None:
    class CaseSensitive:
        name = "case-sensitive"

        def detect(self, text: str) -> list[Span]:
            return [
                Span(match.start(), match.end(), "PERSON", 0.9, self.name, PRIORITY_ML)
                for match in re.finditer("Ana López", text)
            ]

    batch = Pseudonymizer([CaseSensitive()]).pseudonymize([f"ana{_BS} lópez, y Ana{_BS} López"])
    assert batch.texts == ("[PERSON_1], y [PERSON_1]",)
    assert _restored(batch) == ["Ana López, y Ana López"]


_SPELLINGS = [f"/find?who=Ana+Ruiz{_BS}-Vidal&x=1", f"cd /home/Ana{_BS} Ruiz{_BS}-Vidal"]
_URLS = [f"See https{_BS}://example.com/a%2Fb now", f"or https{_BS}://example.com/a/b now"]


@pytest.mark.parametrize("texts", [_SPELLINGS, _SPELLINGS[::-1]], ids=["plus-first", "space-first"])
def test_a_plus_and_a_space_restore_each_as_its_text_writes_it(texts: list[str]) -> None:
    batch = _with_terms(("Ana Ruiz-Vidal", "PERSON")).pseudonymize(texts)
    assert not any("Ruiz" in text for text in batch.texts)
    assert _restored(batch) == [text.replace(_BS, "") for text in texts]


@pytest.mark.parametrize("texts", [_URLS, _URLS[::-1]], ids=["escaped-first", "plain-first"])
def test_two_urls_that_differ_in_their_escapes_restore_each_as_written(texts: list[str]) -> None:
    batch = Pseudonymizer([RuleDetector(enabled_types={"URL"})]).pseudonymize(texts)
    assert not any("example" in text for text in batch.texts)
    assert _restored(batch) == [text.replace(_BS, "") for text in texts]


def test_a_name_the_model_finds_as_written_restores_without_its_backslashes() -> None:
    names = [f"Ana{_BS} Ruiz{_BS}-Vidal", "Ana Ruiz-Vidal"]
    engine = Pseudonymizer([WordListDetector(dict.fromkeys(names, "PERSON"))])
    batch = engine.pseudonymize(_SPELLINGS)
    assert _restored(batch) == [text.replace(_BS, "") for text in _SPELLINGS]


def test_a_word_of_a_name_found_as_written_restores_without_its_backslashes() -> None:
    # Without them only name linking finds the word, as a part of the name in the first text.
    names = WordListDetector({"Alicia Gómez-Vidal": "PERSON", f"Gómez{_BS}-Vidal": "PERSON"})
    engine = Pseudonymizer([], contextual=[names], person_tokens=True)
    batch = engine.pseudonymize(["Alicia Gómez-Vidal vino", f"Sra. Gómez{_BS}-Vidal"])
    assert "Vidal" not in batch.texts[1]
    assert _restored(batch)[1] == "Sra. Gómez-Vidal"


def test_a_later_case_does_not_change_the_bare_name_an_earlier_text_restores() -> None:
    names = WordListDetector(
        {"Brightwater Logistics Ltd": "ORG", "BRIGHTWATER LOGISTICS LTD": "ORG"}
    )
    engine = Pseudonymizer([], contextual=[names], org_tokens=True)
    first = f"Brightwater{_BS} Logistics Ltd. Brightwater{_BS} Logistics"
    texts = [first, "BRIGHTWATER LOGISTICS LTD, BRIGHTWATER LOGISTICS"]
    assert _restored(engine.pseudonymize(texts))[0] == first.replace(_BS, "")


def test_a_key_written_with_a_backslash_names_a_secret() -> None:
    engine = Pseudonymizer([RuleDetector()])
    keys = {0: f"GITHUB{_BS}_TOKEN"}
    assert engine.pseudonymize(["Zq7vPx3Lm9"], keys=keys).texts == ("[SECRET_1]",)


def test_a_value_only_one_reading_finds_is_replaced_where_only_the_other_reads_it() -> None:
    # The rules find the password only without the backslash after its name, and the second text
    # bounds it only with the one before the `_`.
    texts = [f"password{_BS}: {_COLON_SECRET}", f"see {_COLON_SECRET}{_BS}_old"]
    batch = Pseudonymizer([RuleDetector()]).pseudonymize(texts)
    assert batch.texts == (f"password{_BS}: [SECRET_1]", f"see [SECRET_1]{_BS}_old")


def test_a_name_of_another_type_in_each_form_keeps_its_words_replaced() -> None:
    class ByForm:
        name = "by-form"

        def detect(self, text: str) -> list[Span]:
            kind = "ORG" if _BS in text else "PERSON"
            return [
                Span(match.start(), match.end(), kind, 0.9, self.name, PRIORITY_ML)
                for match in re.finditer("Ana López", text)
            ]

    engine = Pseudonymizer([], contextual=[ByForm()], person_tokens=True)
    texts = [f"Ana López y foo{_BS}_bar", "a López", f"y Ana{_BS} López"]
    batch = engine.pseudonymize(texts)
    assert batch.texts == (f"[ORG_1] y foo{_BS}_bar", "a [PERSON_1]", "y [ORG_1]")
    kinds = [[span.entity_type for span in spans] for spans in engine.analyze(texts)]
    assert kinds == [["ORG"], ["PERSON"], ["ORG"]]


@pytest.mark.parametrize(
    "texts",
    [
        [f"quilezana{_BS}_ortiz@example.org", "Pay 4111 1111 1111 1111", f"Lote{_BS} 41 a"],
        ["Ana María López, de Quintanova", "Sra. López: ana.vidal@example.org", "[EMAIL_1]"],
        # The secret takes the first placeholder in, which keeps its number.
        ['"password": "Zq7v[ab 12]x"', "ask [EMAIL_1]", "and [PERSON_1]"],
    ],
    ids=["with-backslashes", "without", "placeholders"],
)
def test_a_text_added_at_the_end_changes_no_number(texts: list[str]) -> None:
    # Without any backslash the batch is read once, and twice when the last text brings one.
    more = ["quilezana.vidal@example.org", f"SSN 078{_BS}-05 y b{_BS}_c@example.org [TEL_1]"]
    engine = _backslash_engine()
    assert engine.pseudonymize(texts + more).texts[:3] == engine.pseudonymize(texts).texts


def test_a_later_spelling_does_not_take_the_placeholder_of_a_propagated_value() -> None:
    # Only propagation finds the value in the second text, written with a `+`, as the third is.
    texts = [f'"password"{_BS}: "Zq7v Px3L-9"', f"/find?q=Zq7v+Px3L{_BS}-9&x=1"]
    engine = Pseudonymizer([RuleDetector()])
    before = engine.pseudonymize(texts).texts
    assert before[1] == "/find?q=[SECRET_1]&x=1"
    after = engine.pseudonymize([*texts, f'"password"{_BS}: "Zq7v+Px3L-9"']).texts
    assert after[:2] == before


def test_a_batch_without_such_backslashes_is_read_once() -> None:
    log: list[tuple[str, str]] = []
    engine = Pseudonymizer([_Recording(WordListDetector(WORDS, name="words"), log)])
    engine.pseudonymize(["Alice", f"C:{_BS}temp", "a%40b"])
    assert log == [
        ("words", "Alice"), ("words", f"C:{_BS}temp"), ("words", f"C:{chr(9)}emp"),
        ("words", "a%40b"), ("words", "a@b"),
    ]  # fmt: skip


_NAMED = [
    ("SSN 078051120", "078051120"),
    ("password: Zq7v_Px3L", "Zq7v_Px3L"),
    (f'"password": "{_COLON_SECRET}"', _COLON_SECRET),
    ('"password": "Zq7v[ab 12]x"', "Zq7v[ab 12]x"),
    (f'"password": "Zq7v{_BS}&ntilde;x"', f"Zq7v{_BS}ñx"),
]
_BATCH_VALUES = [value for value, _ in _BACKSLASH_VALUES] + [
    text for named in _NAMED for text in named
]
_BATCH_ITEMS = st.sampled_from(
    [
        *_BATCH_VALUES,
        "Norte Azul",
        "Azul Vidal",
        "7",
        "x",
        "%41",
        "&amp;",
        "[EMAIL_1]",
        "[Tel 1]",
        "[Lote 4111 1]",
        "Lote 4111",
        "Lote 1",
        "nota",
    ]
)
_BATCH_JOINTS = st.sampled_from(
    ["", " ", ", ", "_", "-", "/", "=", _BS, _BS * 2, "%5C", "&#92;", _BS + "n", _ZWSP]
    + [_BS + mark for mark in "_-.+@([ "]
)
_BATCH_TERMS = [
    *_BACKSLASH_TERMS,
    Term("Lote 4111", "PROJECT"),
    Term("Lote 1", "PROJECT"),
    Term("Norte Azul", "ORG"),
    Term("Azul Vidal", "PERSON"),
]


@st.composite
def _backslash_text(draw: st.DrawFn) -> str:
    text = ""
    for item in draw(st.lists(_BATCH_ITEMS, min_size=1, max_size=4)):
        marks = draw(st.sampled_from(["", "_@.-+", string.punctuation, string.punctuation + " "]))
        written = _escaped(item, marks)
        if draw(st.booleans()):
            written = json.dumps(written)[1:-1]
        text += draw(_BATCH_JOINTS) + written
    return text + draw(_BATCH_JOINTS)


class _Names:
    """A contextual detector whose span depends on the reading, as a model's does."""

    name = "names"

    def detect(self, text: str) -> list[Span]:
        words = ("Ana María López", "Norte") if _BS in text else ("Ana María", "Norte Azul")
        return [
            Span(
                match.start(), match.end(), "PERSON", 0.5 + len(word) % 5 / 10, "names", PRIORITY_ML
            )
            for word in words
            for match in re.finditer(word, text)
        ]


def _join_nothing(patch: pytest.MonkeyPatch) -> None:
    """Make the engine what it was before slice 50: no value is joined with what cuts it."""
    patch.setattr(engine_module, "join_cut", lambda spans, resolved, sent: (resolved, []))
    patch.setattr(engine_module, "_join_known", lambda *arguments: False)


def _batch_engine() -> Pseudonymizer:
    return Pseudonymizer(
        [
            DictionaryDetector(_BATCH_TERMS),
            RuleDetector(enabled_types=DEFAULT_RULE_TYPES | {"URL"}),
        ],
        contextual=[_Names()],
        person_tokens=True,
        org_tokens=True,
    )


@_PROPERTY
@given(st.lists(_backslash_text(), min_size=1, max_size=3), st.sampled_from(_BATCH_VALUES))
def test_reading_without_backslashes_loses_nothing_the_other_forms_replace_or_refuse(
    texts: list[str], unread: str
) -> None:
    def positions(spans: list[Span]) -> set[int]:
        return {i for span in spans for i in range(span.start, span.end)}

    def letters(text: str) -> set[int]:
        # Those that a reader sees: the digits of `&#92;`, a backslash, are none.
        form = decode(text)
        seen = (form.original(i, i + 1) for i, char in enumerate(form.text) if char.isalnum())
        return {i for start, end in seen for i in range(start, end)}

    def refused() -> bool:
        # A value in a field that no slot reads, next to the texts.
        mapping = _batch_engine().pseudonymize(texts).mapping
        return audit_outbound([unread], mapping, min_length=3).leaked_entities > 0

    after, refused_after = _batch_engine().analyze(texts), refused()
    with pytest.MonkeyPatch.context() as patch:
        # The batch read once, as before slice 48.
        patch.setattr(engine_module, "decodings", lambda text: (decode(text),))
        joined, refused_joined = _batch_engine().analyze(texts), refused()
        # And with no value joined to another, as before slice 50.
        _join_nothing(patch)
        before, refused_before = _batch_engine().analyze(texts), refused()
    for text, old, new in zip(texts, before, after, strict=True):
        assert not [text[i] for i in positions(old) - positions(new) if text[i].isalnum()]
    assert refused_after or not refused_before
    # Read once, two values may be joined over a backslash that parts them when it is read twice.
    for text, old, new in zip(texts, joined, after, strict=True):
        assert not [text[i] for i in (positions(old) - positions(new)) & letters(text)]
    assert refused_after or not refused_joined


# Markdown's marks of emphasis and code (slice 49) ---------------------------------------------


_PASSWORD_49 = "Zq7v" + "Px3L" + "m9Kd"


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("Ask _Ana María López_.", "Ask _[PERSON_1]_."),
        ("Ask __Ana María López__.", "Ask __[PERSON_1]__."),
        ("_Logística Norte-Sur S.L._", "_[ORG_1]_"),
        ("_ana.vidal@example.org_", "_[EMAIL_1]_"),
        ("_2001:db8::8a2e:370:7334_", "_[IP_ADDRESS_1]_"),
        ("quilezana@example.org_ana.vidal@example.org", "[EMAIL_1]_[EMAIL_2]"),
        (f"**Password:** {_PASSWORD_49}", "**Password:** [SECRET_1]"),
        (f"- `password`: `{_PASSWORD_49}`", "- `password`: `[SECRET_1]`"),
        (f"Password: **{_PASSWORD_49}**", "Password: **[SECRET_1]**"),
        (f"**API key**: {_PASSWORD_49}", "**API key**: [SECRET_1]"),
        ("cliente_quintanova_id", "cliente_quintanova_id"),
    ],
)
def test_a_value_between_marks_is_replaced_and_restored_as_written(
    written: str, expected: str
) -> None:
    batch = _backslash_engine().pseudonymize([written])
    assert batch.texts == (expected,)
    assert _restored(batch) == [written]


@pytest.mark.parametrize(
    ("marked", "plain"),
    [
        (f"Password: **{_PASSWORD_49}**", f"Use {_PASSWORD_49} now."),
        ("_ana.vidal@example.org, or call_", "Write to ana.vidal@example.org."),
        ("_Quintanova_", "Quintanova called."),
    ],
)
def test_a_value_between_marks_is_one_entity_with_the_value_written_plainly(
    marked: str, plain: str
) -> None:
    batch = _backslash_engine().pseudonymize([marked, plain])
    assert len(batch.mapping.entities()) == 1
    assert all("_1]" in text for text in batch.texts)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("12345678Z_Quintanova.pdf", "[NATIONAL_ID_1]_[ORG_1].pdf"),
        ("Quintanova__078-05-1120", "[ORG_1]__[NATIONAL_ID_1]"),
        ("ana.vidal@example.org_Alicia_2024", "[EMAIL_1]_Alicia_2024"),
        ("ana.vidal@example.org_Alicia.", "[EMAIL_1]_[PERSON_1_B]."),
    ],
)
def test_a_value_that_an_underscore_joins_to_a_replaced_one_is_replaced_too(
    text: str, expected: str
) -> None:
    # Joined to it, it reads as a word of an identifier until the other is replaced.
    first = "Alicia Gómez-Vidal of Quintanova called."
    detectors = [_OnlyIn(first, {"Alicia Gómez-Vidal": "PERSON", "Quintanova": "ORG"})]
    engine = Pseudonymizer([*detectors, RuleDetector()], person_tokens=True)
    batch = engine.pseudonymize([first, text])
    assert batch.texts[1] == expected
    assert _restored(batch)[1] == text
    assert audit_outbound({"m": list(batch.texts)}, batch.mapping, min_length=3).leaked_types == ()


def test_a_word_of_an_identifier_next_to_no_replaced_value_stays() -> None:
    batch = _backslash_engine().pseudonymize(["Quintanova called.", "12345678Z x_Quintanova_y"])
    assert batch.texts == ("[ORG_1] called.", "[NATIONAL_ID_1] x_Quintanova_y")


def test_values_that_underscores_join_to_a_propagated_one_are_replaced_too() -> None:
    # Found by the security review: only propagation finds these, and each bounds the one before.
    engine = Pseudonymizer([RuleDetector()])
    batch = engine.pseudonymize(['password: "Zq7v!"', "Zq7v!_Zq7v!_Zq7v!"])
    assert batch.texts[1] == "[SECRET_1]_[SECRET_1]_[SECRET_1]"
    assert audit_outbound(list(batch.texts), batch.mapping, min_length=3).leaked_types == ()


def test_a_long_chain_joined_by_underscores_takes_linear_time_and_is_refused() -> None:
    chain = 'password: "Zq7v!" _ana.vidal@example.org_ ' + "Zq7v!_" * 10_000
    started = time.perf_counter()
    batch = Pseudonymizer([RuleDetector()]).pseudonymize([chain])
    # Each pass finds the last value of the chain; without a bound it took minutes.
    assert time.perf_counter() - started < 15.0
    assert audit_outbound(list(batch.texts), batch.mapping, min_length=3).leaked_types == (
        "SECRET",
    )


@pytest.mark.parametrize("name", ["max", "max_", "_max", "__max__"])
def test_an_identifier_with_underscores_at_its_edges_is_never_a_lower_case_form(name: str) -> None:
    # Found by the security review: the audit reads `max` in `max_`, so a tool with that property
    # would be refused wherever a text names Max Müller.
    engine = Pseudonymizer([DictionaryDetector([Term("Max Müller", "PERSON")])], person_tokens=True)
    batch = engine.pseudonymize(["Max Müller called. Max wants the max."], identifiers=[name])
    assert batch.texts == ("[PERSON_1] called. [PERSON_1_B] wants the max.",)
    assert audit_outbound({name: 1}, batch.mapping, min_length=3).leaked_types == ()


def test_a_long_chain_of_values_glued_in_a_text_with_an_escape_is_replaced_whole() -> None:
    # The search of slice 39 goes on until a pass finds nothing: found by the mutation check.
    chain = "&amp; " + "Zq7v!" * 12
    batch = Pseudonymizer([RuleDetector()]).pseudonymize(['password: "Zq7v!"', chain])
    assert batch.texts[1] == "&amp; " + "[SECRET_1]" * 12


# A value that another one cuts (slice 50) -------------------------------------------------------

_CROSSED = "Zq7v:" + "Px3L"
_CUT_TERMS = [
    Term("Quintanova", "ORG"),
    Term("Lote 4111", "PROJECT"),
    Term("Ana María", "PERSON"),
    Term("María López", "PERSON"),
]
_CUT_NAMES = {
    "Quintanova Ruiz": "PERSON",
    "Marta Quintanova Ruiz": "PERSON",
    "4B Calle Mayor, Madrid": "ADDRESS",
    "Calle Quintanova 4, Madrid": "ADDRESS",
    "Ortiz (Q0323395D": "ORG",
}


def _cut_engine(names: dict[str, str] | None = None, **kwargs: object) -> Pseudonymizer:
    contextual = [WordListDetector(_CUT_NAMES if names is None else names)]
    detectors = [DictionaryDetector(_CUT_TERMS), RuleDetector()]
    return Pseudonymizer(detectors, contextual=contextual, **kwargs)  # type: ignore[arg-type]


def _leaked(value: str, batch: PseudonymizedBatch) -> tuple[str, ...]:
    """The types the audit reports for a value alone in a field sent as it is."""
    return audit_outbound([value], batch.mapping, min_length=3).leaked_types


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Quintanova Ruiz llamó", "[PERSON_1] llamó"),
        ("**Quintanova Ruiz** llamó", "**[PERSON_1]** llamó"),
        ("Firma Marta Quintanova Ruiz.", "Firma [PERSON_1]."),
        ("Lote 4111 1111 1111 1111", "[PROJECT_2]"),
        ("Hola Ana María López.", "Hola [PERSON_2]."),
        ("master_key: 4B Calle Mayor, Madrid", "master_key: [ADDRESS_1]"),
        ("**Master key:** 4B Calle Mayor, Madrid", "**Master key:** [ADDRESS_1]"),
        ("Pago de Ortiz (Q0323395D) hoy", "Pago de [ORG_1]) hoy"),
        ("4111 1111 1111 1111 192.0.2.44", "[CREDIT_CARD_2]"),
        ("[EMAIL_1] (415) 555-2671", "[PHONE_1]"),
    ],
)
def test_a_value_that_another_cuts_is_replaced_whole_and_restored(text: str, expected: str) -> None:
    batch = _cut_engine().pseudonymize([text])
    assert batch.texts == (expected,)
    assert _restored(batch) == [text]
    without = _cut_engine(propagate=False).pseudonymize([text])
    assert without.texts == (expected,)


@pytest.mark.parametrize(
    ("text", "values"),
    [
        ("Quintanova Ruiz llamó", {"Quintanova": "ORG", "Quintanova Ruiz": "PERSON"}),
        (
            "Lote 4111 1111 1111 1111",
            {"Lote 4111": "PROJECT", "4111 1111 1111 1111": "CREDIT_CARD"},
        ),
        ("Hola Ana María López.", {"Ana María": "PERSON", "María López": "PERSON"}),
        ("master_key: 4B Calle Mayor, Madrid", {"4B Calle Mayor, Madrid": "ADDRESS"}),
        ("4111 1111 1111 1111 192.0.2.44", {"192.0.2.44": "IP_ADDRESS"}),
    ],
)
def test_the_values_joined_into_one_stay_entities(text: str, values: dict[str, str]) -> None:
    batch = _cut_engine().pseudonymize([text, *values])
    assert all(re.fullmatch(r"\[[A-Z_]+_\d+\]", output) for output in batch.texts[1:])
    alone = _cut_engine().pseudonymize([text])
    for value, entity_type in values.items():
        assert entity_type in _leaked(value, alone)


def test_a_part_that_overlaps_a_placeholder_is_no_entity() -> None:
    # The part `1] (415) 555-2671` would be found next to every `[EMAIL_1]` the gateway writes.
    batch = _cut_engine().pseudonymize(["[EMAIL_1] (415) 555-2671"])
    assert [entity.surface for entity in batch.mapping.entities()] == [
        "[EMAIL_1]",
        "[EMAIL_1] (415) 555-2671",
    ]


@pytest.mark.parametrize(
    ("name", "entity_type", "text"),
    [
        ("Don Quintanova", "PERSON", "Llamó Don [ORG_1] hoy"),
        ("Sra. de Quintanova", "PERSON", "Llamó Sra. de [ORG_1] hoy"),
        ("Quintanova S.L.", "ORG", "Llamó [ORG_1] S.L. hoy"),
        ("The Quintanova Ltd", "ORG", "Llamó The [ORG_1] Ltd hoy"),
        ("(Quintanova)", "ADDRESS", "Llamó ([ORG_1]) hoy"),
        ("Do&ntilde;a Quintanova", "PERSON", "Llamó Do&ntilde;a [ORG_1] hoy"),
        ("(Don Quintanova", "PERSON", "Llamó (Don [ORG_1] hoy"),
    ],
)
def test_a_rest_that_names_nobody_is_no_cut(name: str, entity_type: str, text: str) -> None:
    engine = Pseudonymizer([DictionaryDetector(_CUT_TERMS), WordListDetector({name: entity_type})])
    batch = engine.pseudonymize([f"Llamó {name} hoy"])
    assert batch.texts == (text,)


@pytest.mark.parametrize(
    ("name", "entity_type"),
    [
        ("M. Quintanova", "PERSON"),
        ("Quintanova S.L.", "PERSON"),
        ("Don Quintanova", "ORG"),
        ("Don Quintanova", "ADDRESS"),
        ("Quintanova 7", "ORG"),
        ("Donato Quintanova", "PERSON"),
    ],
)
def test_a_rest_that_may_name_somebody_is_a_cut(name: str, entity_type: str) -> None:
    engine = Pseudonymizer([DictionaryDetector(_CUT_TERMS), WordListDetector({name: entity_type})])
    batch = engine.pseudonymize([f"Llamó {name} hoy"])
    assert re.fullmatch(rf"Llamó \[{entity_type}_\d\] hoy", batch.texts[0])


@pytest.mark.parametrize("space", ["&#32;", "%20", f"{_BS}n", f"{_BS}u0020"])
def test_the_characters_of_an_escape_are_no_letters_of_a_value(space: str) -> None:
    # Found by the stress: two spans that cross inside an escape hold nothing a reader sees.
    text = f"Lote{space}Gil"
    end = len(f"Lote{space}")
    halves = [_person(4, end - 1), Span(end - 2, end, "ORG", 1.0, "s", 60)]
    batch = Pseudonymizer([_SpansOf({text: halves})]).pseudonymize([text])
    assert re.fullmatch(r"Lote\W.*Gil", batch.texts[0])
    engine = Pseudonymizer(
        [DictionaryDetector([Term("Gil", "ORG")]), WordListDetector({f"Don{space}Gil": "PERSON"})]
    )
    assert engine.pseudonymize([f"Don{space}Gil"]).texts == (f"Don{space}[ORG_1]",)


def test_a_title_that_a_value_cuts_inside_a_word_is_a_cut() -> None:
    detectors = [_ScriptedDetector([_person(0, 10), Span(3, 10, "ORG", 1.0, "s", 80)])]
    assert Pseudonymizer(detectors).pseudonymize(["Donato Gil"]).texts == ("[PERSON_1]",)


def test_the_words_of_a_cut_name_are_linked_to_it() -> None:
    engine = _cut_engine(person_tokens=True)
    batch = engine.pseudonymize(["Quintanova Ruiz llamó. Quintanova paga. Ruiz espera."])
    assert batch.texts == ("[PERSON_1] llamó. [ORG_1] paga. [PERSON_1_B] espera.",)


@pytest.mark.parametrize("name", ["EMAIL_1] Ruiz", "[EMAIL_1] Ruiz"], ids=["crossing", "covering"])
def test_a_name_joined_with_a_placeholder_gives_no_name_words(name: str) -> None:
    # As a word of the name, `EMAIL_1` would be found in every `[EMAIL_1]` the gateway writes.
    engine = Pseudonymizer(
        [_OnlyIn("Hola [EMAIL_1] Ruiz", {name: "PERSON"}), RuleDetector()], person_tokens=True
    )
    batch = engine.pseudonymize(["Hola [EMAIL_1] Ruiz", "ana@example.org", "email_1"])
    assert batch.texts == ("Hola [PERSON_1]", "[EMAIL_1]", "email_1")
    assert audit_outbound(list(batch.texts), batch.mapping, min_length=3).leaked_types == ()


def test_a_cut_name_shares_its_number_with_the_name_inside_it() -> None:
    engine = Pseudonymizer(
        [
            DictionaryDetector([Term("Quintanova", "ORG")]),
            WordListDetector({"Quintanova Tramontana Ltd": "ORG"}),
        ],
        org_tokens=True,
    )
    texts = ["Quintanova Tramontana Ltd cobra.", "Tramontana firma.", "Quintanova paga."]
    batch = engine.pseudonymize(texts)
    assert batch.texts == ("[ORG_1_B] cobra.", "[ORG_1_C] firma.", "[ORG_1] paga.")
    assert _restored(batch) == texts


def test_two_values_that_cover_a_longer_one_keep_their_placeholders() -> None:
    engine = Pseudonymizer(
        [
            DictionaryDetector([Term("Ana María", "PERSON"), Term("López", "PERSON")]),
            WordListDetector({"Ana María López": "PERSON"}),
        ]
    )
    assert engine.pseudonymize(["Ana María López"]).texts == ("[PERSON_1] [PERSON_2]",)


@pytest.mark.parametrize(
    "crossing",
    [
        f"ref {_CROSSED}.x@example.org ok",
        f"ref x@example.org.{_CROSSED} ok",
        f"ref {_CROSSED.replace(':', '%3A')}.x@example.org ok",
        f"ref {_CROSSED.replace('7', '&#55;')}.x@example.org ok",
    ],
    ids=["end", "start", "percent", "reference"],
)
@pytest.mark.parametrize("first", [True, False], ids=["named-first", "named-last"])
def test_a_known_value_that_another_cuts_is_replaced_whole(crossing: str, first: bool) -> None:
    named = f'"password": "{_CROSSED}"'
    batch = Pseudonymizer([RuleDetector()]).pseudonymize(
        [named, crossing] if first else [crossing, named]
    )
    texts = batch.texts if first else batch.texts[::-1]
    assert texts[0] == '"password": "[SECRET_1]"'
    assert re.fullmatch(r"ref \[EMAIL_\d\] ok", texts[1])
    assert _restored(batch)[1 if first else 0] == decode(crossing).text


def test_two_known_values_that_cross_are_one() -> None:
    # Only the first two texts let the rules find the values.
    texts = ['password: "k1:k2"', 'password: "k2:k3"', "see k1:k2:k3 there"]
    batch = Pseudonymizer([RuleDetector()]).pseudonymize(texts)
    assert batch.texts == (
        'password: "[SECRET_1]"',
        'password: "[SECRET_2]"',
        "see [SECRET_3] there",
    )
    assert _restored(batch) == texts


def test_a_known_value_that_holds_a_detected_one_is_replaced_whole() -> None:
    # The model does not read a label: only propagation finds the address there.
    address = "Calle Quintanova 4, Madrid"
    batch = _cut_engine().pseudonymize([f"Vive en {address}", address], labels={1})
    assert batch.texts == ("Vive en [ADDRESS_1]", "[ADDRESS_1]")


def test_a_known_value_that_detected_ones_cover_keeps_their_placeholders() -> None:
    engine = Pseudonymizer(
        [
            _OnlyIn("Ana María López llamó", {"Ana María López": "PERSON"}),
            _OnlyIn("Ana María López", {"Ana María": "PERSON", "López": "PERSON"}),
        ]
    )
    batch = engine.pseudonymize(["Ana María López llamó", "Ana María López"])
    assert batch.texts[1] == "[PERSON_2] [PERSON_3]"
    # Two addresses take each end of the password and leave its colon.
    texts = [f'"password": "{_CROSSED}"', f"ref x@example.org.{_CROSSED}.y@example.org ok"]
    batch = Pseudonymizer([RuleDetector()]).pseudonymize(texts)
    assert batch.texts[1] == "ref [EMAIL_1]:[EMAIL_2] ok"


def test_a_match_that_cuts_an_escape_joins_nothing() -> None:
    # As written, the text holds `nPx:3L7`; read decoded, a line break and `Px:3L7`.
    secret = "nPx:" + "3L7"
    text = f"x{_BS}{secret}.y@example.org"
    batch = Pseudonymizer([RuleDetector()]).pseudonymize([f'"password": "{secret}"', text])
    assert batch.texts[1] == f"x{_BS}nPx:[EMAIL_1]"


def _chain(length: int) -> tuple[str, list[str]]:
    """A run of values, and texts that each name a pair of neighbours of it as a password."""
    parts = [f"k{number:04d}" for number in range(length + 1)]
    pairs = itertools.pairwise(parts)
    return ":".join(parts), [f'password: "{first}:{second}"' for first, second in pairs]


def test_a_joined_value_keeps_its_number_when_a_text_is_added() -> None:
    # The third text gives the password that the address of the first one crosses.
    texts = [
        f"ref {_CROSSED}.x@example.org ok",
        "Write to ana@example.org",
        f'"password": "{_CROSSED}"',
        "Write to bob@example.org",
        "Write to eva@example.org",
    ]
    engine = Pseudonymizer([RuleDetector()])
    whole = engine.pseudonymize(texts)
    assert whole.texts == (
        "ref [EMAIL_3] ok",
        "Write to [EMAIL_2]",
        '"password": "[SECRET_1]"',
        "Write to [EMAIL_4]",
        "Write to [EMAIL_5]",
    )
    for count in range(3, len(texts)):
        assert engine.pseudonymize(texts[:count]).texts == whole.texts[:count]


def test_a_joined_value_is_numbered_with_the_last_text_it_needs() -> None:
    # Few entities and many texts, and the same joined value in two of them.
    crossing = f"ref {_CROSSED}.x@example.org ok"
    texts = ["a", "b", crossing, "c", f'"password": "{_CROSSED}"', f"{crossing} eva@example.org"]
    batch = Pseudonymizer([RuleDetector()]).pseudonymize(texts)
    assert batch.texts[2] == "ref [EMAIL_2] ok"
    assert batch.texts[5] == "ref [EMAIL_2] ok [EMAIL_3]"


def test_the_families_of_names_keep_their_letters_when_a_joined_value_is_numbered() -> None:
    texts = [
        f"ref {_CROSSED}.x@example.org ok",
        f'Ana Ruiz: "password": "{_CROSSED}"',
        "Ruiz wrote to eva@example.org",
        "[PERSON_1] and Ana",
    ]
    engine = Pseudonymizer(
        [WordListDetector({"Ana Ruiz": "PERSON"}), RuleDetector()], person_tokens=True
    )
    batch = engine.pseudonymize(texts)
    assert batch.texts == (
        "ref [EMAIL_2] ok",
        '[PERSON_1]: "password": "[SECRET_1]"',
        "[PERSON_1_B] wrote to [EMAIL_3]",
        "[LITERAL_1] and [PERSON_1_C]",
    )
    assert _restored(batch) == texts


def test_a_chain_of_values_that_cross_is_replaced_whole_in_little_room() -> None:
    chain, named = _chain(201)
    batch = Pseudonymizer([RuleDetector()]).pseudonymize([f"see {chain} there", *named])
    assert re.fullmatch(r"see [\[\]A-Z_\d:]+ there", batch.texts[0])
    assert _restored(batch)[0] == f"see {chain} there"
    joined = [e.surface for e in batch.mapping.entities() if e.surface.count(":") > 1]
    assert sum(map(len, joined)) <= len(chain)


def test_a_value_joined_by_a_later_text_is_replaced_in_a_batch_with_backslashes() -> None:
    # Found by the fuzz: the joined value belongs to the walk of the second text, not of the first.
    texts = [f"x@example.org.{_CROSSED} ok", f'"password": "{_CROSSED}"', f"foo{_BS}_bar"]
    batch = Pseudonymizer([RuleDetector()]).pseudonymize(texts)
    assert _renumbered(batch.texts[0]) == ("[EMAIL_1] ok",)
    assert _restored(batch) == texts


def test_a_value_that_an_underscore_joins_to_a_joined_one_is_replaced() -> None:
    # `Zq7v!` is a word there only once the longer name is one value.
    names = _Phrases("names", PRIORITY_ML, [("María López", "PERSON", 0.9)])
    engine = Pseudonymizer(
        [DictionaryDetector([Term("Ana María", "PERSON")]), names, RuleDetector()]
    )
    texts = ['password: "Zq7v!"', "Ana María López_Zq7v!", "Ana María López" + "_Zq7v!" * 20]
    batch = engine.pseudonymize(texts)
    assert batch.texts[1] == "[PERSON_2]_[SECRET_1]"
    # Each pass finds the last one of a chain, in a bounded number of passes: the audit refuses
    # what they leave.
    assert batch.texts[2].startswith("[PERSON_2]_Zq7v!")
    assert batch.texts[2].endswith("_[SECRET_1]" * 8)
    assert audit_outbound(list(batch.texts), batch.mapping, min_length=3).leaked_types


class _FailingCrossing:
    name = "crossing"

    def __init__(self, spans: list[Span] | None = None) -> None:
        self._spans = spans

    def detect(self, text: str) -> list[Span]:
        return []

    def detect_crossing(self, text: str) -> list[Span]:
        if self._spans is None:
            raise RuntimeError(f"cannot process {text!r}")
        return self._spans


@pytest.mark.parametrize("spans", [None, [_person(0, 99)]], ids=["raises", "out-of-range"])
def test_a_detector_that_fails_on_the_values_that_cross_fails_the_batch(
    spans: list[Span] | None,
) -> None:
    with pytest.raises(DetectionError, match="crossing") as excinfo:
        Pseudonymizer([_FailingCrossing(spans)]).pseudonymize(["Alice"])
    assert "Alice" not in str(excinfo.value)


def test_a_common_word_in_lower_case_stays_in_a_text_with_an_escape() -> None:
    engine = Pseudonymizer([WordListDetector({"Pedro Mesa": "PERSON"})], person_tokens=True)
    batch = engine.pseudonymize(["Pedro Mesa llamó", "Mesa firmó &amp; la mesa sigue"])
    assert batch.texts[1] == "[PERSON_1_B] firmó &amp; la mesa sigue"


def test_a_common_word_in_lower_case_joins_nothing() -> None:
    # `mesa` crosses the address: capitalised, it would be a part of the name.
    engine = Pseudonymizer(
        [WordListDetector({"Pedro Mesa-Gil": "PERSON"}), RuleDetector()], person_tokens=True
    )
    texts = ["Pedro Mesa-Gil llamó. Mesa-Gil firmó.", "la mesa-gil.x@example.org"]
    assert engine.pseudonymize(texts).texts[1] == "la [EMAIL_1]"


@pytest.mark.parametrize(
    ("known", "written"),
    [("Istanbul-Quo", "\u0130stanbul-Quo"), ("Stra\u00dfe-Quo", "stra\u00dfe-quo")],
)
def test_a_known_value_is_joined_whatever_case_its_words_have(known: str, written: str) -> None:
    text = f"see {written}.x there"
    cutting = _Phrases("cutting", PRIORITY_RULE, [(f"{written[-3:]}.x", "ORG", 1.0)])
    engine = Pseudonymizer([_OnlyIn(known, {known: "ORG"}), cutting])
    assert engine.pseudonymize([known, text]).texts[1] == "see [ORG_3] there"


# Found by the security review of the first version, which joined values before names were linked
# and values propagated: each was replaced or refused before and was then sent.


def _review_engine(*terms: tuple[str, str], **kwargs: object) -> Pseudonymizer:
    detectors = [DictionaryDetector([Term(*term) for term in terms]), RuleDetector()]
    return Pseudonymizer(detectors, person_tokens=True, org_tokens=True, **kwargs)  # type: ignore[arg-type]


def test_an_allow_listed_term_that_crosses_another_hides_no_term_inside_it() -> None:
    engine = _review_engine(
        ("Hotel Quintanova", "ORG"),
        ("Quintanova Vidal", "ORG"),
        ("Vidal", "PERSON"),
        allow_list=["Quintanova Vidal"],
    )
    assert engine.pseudonymize(["Hotel Quintanova Vidal"]).texts == ("[ORG_1] [PERSON_1]",)


def test_a_joined_value_hides_no_value_that_an_underscore_joins_to_another() -> None:
    texts = [f'password: "{value}"' for value in ("k1:k2", "k2:k3", "k3:k4!", "k9z")]
    batch = _review_engine().pseudonymize([*texts, "see k1:k2:k3:k4!_k9z there"])
    assert re.search(r"k\d", batch.texts[-1]) is None
    engine = _review_engine(
        ("Ana María López", "PERSON"),
        ("López Vidal Asesores", "ORG"),
        ("Vidal Asesores Tramontana", "PROJECT"),
    )
    text = "Ana María López Vidal Asesores Tramontana_12345678Z"
    batch = engine.pseudonymize(["Vidal Asesores Tramontana", text])
    assert batch.texts[1] == "[PERSON_2]_[NATIONAL_ID_1]"
    assert _restored(batch)[1] == text


def test_a_joined_value_hides_no_value_of_the_last_search_of_a_batch_with_backslashes() -> None:
    # Found by the second review. Only the reading without backslashes has the password, and only
    # the text as written `user\_id`, which bounds it once it is replaced.
    engine = _review_engine(("Ana María López", "PERSON"), ("López Vidal Asesores", "ORG"))
    texts = [
        f'password: "Asesores:k4{_BS}!"',
        f"token: user{_BS}_id",
        f"Ana María López Vidal Asesores:k4!_user{_BS}_id there",
    ]
    batch = engine.pseudonymize(texts)
    assert re.fullmatch(r"\[PERSON_\d\]_\[SECRET_\d\] there", batch.texts[2])


def test_the_words_of_a_value_that_no_detector_gave_name_nobody() -> None:
    # Found by the second review: the whole has the type of the term, and Madrid is no person.
    text = "Ana Vidal 4, Madrid. Viaja a Madrid."
    address = WordListDetector({"Vidal 4, Madrid": "ADDRESS"})
    engine = Pseudonymizer(
        [DictionaryDetector([Term("Ana Vidal", "PERSON")]), address], person_tokens=True
    )
    batch = engine.pseudonymize([text])
    assert batch.texts == ("[PERSON_2]. Viaja a Madrid.",)
    assert _leaked("madrid", batch) == ()


def test_values_that_share_words_with_a_text_are_compiled_once() -> None:
    # Found by the second and third reviews: every password was compiled again for every text that
    # holds one of its words, or all of them.
    words = [f"k{number:02d}" for number in range(12)]
    named = [":".join(chosen) for chosen in itertools.permutations(words, 3)][:1_000]
    for texts in (
        [f'ref password: "ref:k{number:04d}"' for number in range(1_000)],
        [f'{" ".join(words)} password: "{value}"' for value in named],
    ):
        started = time.perf_counter()
        batch = Pseudonymizer([RuleDetector()]).pseudonymize(texts)
        assert time.perf_counter() - started < 15.0
        assert len(batch.mapping) == 1_000


def test_a_value_built_with_a_later_text_is_replaced_when_another_text_has_a_cut_value() -> None:
    # Found by the third review and the stress: the password and the address of the first text make
    # one value in the union of slice 48, which belongs to the second text, and the third one makes
    # that union a reading of another.
    texts = [
        f"{_CROSSED}{_BS}_ana@example.org",
        f'password: "{_CROSSED}"',
        "4111 1111 1111 1111 192.0.2.44",
    ]
    batch = Pseudonymizer([RuleDetector()]).pseudonymize(texts)
    assert re.fullmatch(r"\[EMAIL_\d\]", batch.texts[0])
    assert re.fullmatch(r"\[CREDIT_CARD_\d\]", batch.texts[2])
    assert _restored(batch) == [texts[0].replace(_BS, ""), *texts[1:]]


def test_a_cut_name_gives_its_number_to_no_other_person() -> None:
    # Found by the third review: both people have the word Alice.
    engine = Pseudonymizer(
        [
            DictionaryDetector([Term("Quintanova", "ORG")]),
            WordListDetector({"Alice Quintanova": "PERSON", "Alice Johnson": "PERSON"}),
        ],
        person_tokens=True,
    )
    batch = engine.pseudonymize(["Alice Quintanova llamó.", "Alice firmó.", "Alice Johnson llegó."])
    assert batch.texts == ("[PERSON_1] llamó.", "[PERSON_1_B] firmó.", "[PERSON_2] llegó.")


def test_a_name_that_was_first_a_joined_value_is_still_linked() -> None:
    texts = [
        "Marta Vidal llamó",
        "Vive en Vidal Ruiz",
        "Marta Vidal Ruiz",
        "Firma Marta Vidal Ruiz",
        "Ruiz firmó",
    ]
    names = [
        _OnlyIn(texts[0], {"Marta Vidal": "PERSON"}),
        _OnlyIn(texts[1], {"Vidal Ruiz": "ADDRESS"}),
        _OnlyIn(texts[3], {"Marta Vidal Ruiz": "PERSON"}),
    ]
    batch = Pseudonymizer(names, person_tokens=True).pseudonymize(texts)
    assert "Ruiz" not in " ".join(batch.texts)


@pytest.mark.parametrize(
    ("terms", "text", "value"),
    [
        (
            [("Ana María", "PERSON"), ("María López Vidal", "PERSON"), ("López Vidal", "PERSON")],
            "Ana María López Vidal",
            "López Vidal",
        ),
        (
            [("Don Quintanova", "PERSON"), ("Quintanova Vidal Asesores", "ORG")],
            "Don Quintanova Vidal Asesores",
            "Don Quintanova",
        ),
        (
            [("Hotel Quintanova", "ORG"), ("Quintanova Madrid", "ORG")],
            "Hotel Quintanova madrid@example.org",
            "madrid@example.org",
        ),
    ],
    ids=["term-inside", "title", "address"],
)
def test_a_value_that_a_crossing_term_covers_stays_an_entity(
    terms: list[tuple[str, str]], text: str, value: str
) -> None:
    batch = _review_engine(*terms).pseudonymize([text])
    assert _leaked(value, batch)
    assert not any(char.isalnum() for char in re.sub(r"\[[A-Z_]+_\d+\]", "", batch.texts[0]))


class _Phrases:
    """Reports phrases wherever they are, crossing ones too, as a model or a dictionary would."""

    def __init__(self, name: str, priority: int, phrases: list[tuple[str, str, float]]) -> None:
        self.name = name
        self._priority = priority
        self._phrases = phrases

    def detect(self, text: str) -> list[Span]:
        return [
            Span(start, start + len(phrase), kind, score, self.name, self._priority)
            for phrase, kind, score in self._phrases
            for start in range(len(text))
            if text.startswith(phrase, start)
        ]


# Each pins what one mutant of the mutation check of slice 50 changed.


def _reports(name: str, priority: int, only: str, *phrases: tuple[str, str]) -> "_OnlyThere":
    return _OnlyThere(only, _Phrases(name, priority, [(p, kind, 0.9) for p, kind in phrases]))


class _OnlyThere:
    """A detector that finds what another finds, in one text only."""

    def __init__(self, text: str, finds: _Phrases) -> None:
        self.name = finds.name
        self._text = text
        self._finds = finds

    def detect(self, text: str) -> list[Span]:
        return self._finds.detect(text) if text == self._text else []


def _full_names(**kwargs: object) -> Pseudonymizer:
    terms = [Term("Ana María", "PERSON"), Term("María López", "PERSON")]
    return Pseudonymizer([DictionaryDetector(terms)], **kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("allowed", "expected"),
    [("Ana María", "Ana [PERSON_1]"), ("María López", "[PERSON_1] López")],
)
def test_of_two_terms_that_cross_the_allow_listed_one_is_none(allowed: str, expected: str) -> None:
    batch = _full_names(allow_list=[allowed]).pseudonymize(["Ana María López"])
    assert batch.texts == (expected,)


def test_terms_that_cross_only_in_the_decoded_text_are_joined() -> None:
    batch = _full_names().pseudonymize(["Ana María%20López"])
    assert batch.texts == ("[PERSON_2]",)


def test_three_terms_that_cross_in_a_row_are_one_value() -> None:
    terms = ["Ana Bel Cruz", "Bel Cruz Diaz", "Bel Cruz", "Cruz Diaz Eva"]
    engine = Pseudonymizer([DictionaryDetector([Term(term, "PERSON") for term in terms])])
    batch = engine.pseudonymize(["Ana Bel Cruz Diaz Eva"])
    assert re.fullmatch(r"\[PERSON_\d\]", batch.texts[0])


def test_a_crossing_term_that_cuts_an_escape_joins_nothing() -> None:
    # As written the second term starts inside `&#32;`, where a reader sees a space.
    engine = Pseudonymizer(
        [DictionaryDetector([Term("%20%&#32", "PROJECT"), Term("32;%41", "PROJECT")])]
    )
    assert engine.pseudonymize(["%20%&#32;%41"]).texts == ("[PROJECT_1];%41",)


def test_a_known_value_that_misses_one_letter_is_joined() -> None:
    first = "alpha bravo:7"
    engine = Pseudonymizer(
        [
            _reports("cutting", PRIORITY_ML, first, ("alpha bravo:", "PERSON")),
            _reports("known", PRIORITY_RULE, "bravo:7", ("bravo:7", "SECRET")),
        ]
    )
    assert engine.pseudonymize([first, "bravo:7"]).texts == ("[PERSON_2]", "[SECRET_1]")


def test_the_last_search_goes_on_with_a_long_chain_of_values() -> None:
    # Eight passes find eight more of them, and the last search, after the joined name, the others.
    engine = _cut_engine()
    texts = ["Quintanova Ruiz", 'password: "Zq7v!"', "see " + "_".join(["Zq7v!"] * 12)]
    assert engine.pseudonymize(texts).texts[2] == "see " + "_".join(["[SECRET_1]"] * 12)


def test_the_last_search_finds_a_value_glued_to_a_joined_one() -> None:
    crossing = f'pwd:{_CROSSED}"_María&#65;'
    engine = Pseudonymizer(
        [
            _reports("url", PRIORITY_RULE, "&#65;", ("&#65;", "URL")),
            _reports("name", PRIORITY_ML, crossing, (f'{_CROSSED}"_María', "PERSON")),
            RuleDetector(),
        ]
    )
    batch = engine.pseudonymize(["&#65;", crossing])
    assert re.fullmatch(r"pwd:\[PERSON_\d\]\[URL_1\]", batch.texts[1])


def test_a_short_value_joins_nothing_where_it_is_only_written_again() -> None:
    # `k2` is shorter than the minimum: it is replaced where it is found, and searched nowhere.
    engine = Pseudonymizer(
        [
            _reports("short", PRIORITY_RULE, "k2", ("k2", "PERSON")),
            _reports("cutting", PRIORITY_ML, "k2 Gil", ("2 Gil", "ORG")),
        ]
    )
    assert engine.pseudonymize(["k2 Gil", "k2"]).texts == ("k[ORG_1]", "[PERSON_1]")


def test_a_known_value_whose_letters_are_all_replaced_joins_nothing() -> None:
    text = "see Gil & Ruiz at x_Ruiz"
    engine = Pseudonymizer(
        [
            _reports("whole", PRIORITY_ML, "Gil & Ruiz", ("Gil & Ruiz", "ORG")),
            _reports("parts", PRIORITY_ML, text, ("Gil &", "ORG"), ("Ruiz at", "PERSON")),
        ]
    )
    batch = engine.pseudonymize(["Gil & Ruiz", text])
    assert batch.texts == ("[ORG_1]", "see [ORG_2] [PERSON_1] x_Ruiz")


def test_a_letter_of_an_escape_that_a_value_does_not_hold_whole_is_none_of_its_own() -> None:
    engine = Pseudonymizer(
        [
            _Phrases("higher", PRIORITY_RULE, [("#", "PERSON", 0.9)]),
            _Phrases("lower", PRIORITY_ML, [("&#", "PHONE", 0.9)]),
        ]
    )
    assert engine.pseudonymize(["&#65"]).texts == ("&[PERSON_1]65",)


def test_the_numbers_merged_into_one_give_no_entity_when_it_is_joined() -> None:
    first = "k2\nk3 [PERSON_1]"
    engine = Pseudonymizer(
        [
            _Phrases("phone", PRIORITY_RULE, [("Don", "PHONE", 0.9)]),
            _reports("merged", PRIORITY_RULE, first, ("k2", "PHONE"), ("k2\nk3 [PERSON", "PHONE")),
        ]
    )
    assert engine.pseudonymize([first, "Don"]).texts == ("[PHONE_1]", "[PHONE_2]")


def test_a_common_word_of_a_name_stays_capitalised_when_the_entities_are_numbered_again() -> None:
    engine = Pseudonymizer(
        [
            DictionaryDetector([Term("Quintanova", "ORG")]),
            WordListDetector({"Quintanova Ruiz": "PERSON", "Pedro Mesa": "PERSON"}),
        ],
        person_tokens=True,
    )
    batch = engine.pseudonymize(["Quintanova Ruiz", "Pedro Mesa llamó", "Mesa firmó"])
    assert _leaked("Mesa", batch) == ("PERSON",)
    assert _leaked("la mesa", batch) == ()


def test_a_batch_in_which_nothing_is_cut_keeps_its_numbers() -> None:
    # The union of slice 48 builds the value of the first text late, and numbers it last.
    texts = [f"{_CROSSED}{_BS}_ana@example.org", f'password: "{_CROSSED}"', "bob@example.org"]
    batch = Pseudonymizer([RuleDetector()]).pseudonymize(texts)
    assert batch.texts == ("[EMAIL_4]", 'password: "[SECRET_1]"', "[EMAIL_3]")


def test_a_value_that_a_union_builds_is_numbered_with_its_text() -> None:
    engine = Pseudonymizer(
        [
            DictionaryDetector([Term("Ana", "PERSON")]),
            _Phrases("phone", PRIORITY_ML, [("org:d", "PHONE", 0.9)]),
            RuleDetector(),
        ]
    )
    batch = engine.pseudonymize([f"2{_BS}_ana@example.org:d@example.com", "eva@example.org"])
    first, second = (int(text.removeprefix("[EMAIL_").removesuffix("]")) for text in batch.texts)
    assert first < second


def test_a_joined_value_does_not_wait_for_values_beside_it() -> None:
    # `Zed` is known only from the last text, and stands next to the joined value in the first.
    texts = [
        f"ref {_CROSSED}.x@example.org Zed",
        f'"password": "{_CROSSED}"',
        "bob@example.org",
        "Zed",
    ]
    engine = Pseudonymizer([_reports("org", PRIORITY_RULE, "Zed", ("Zed", "ORG")), RuleDetector()])
    batch = engine.pseudonymize(texts)
    assert batch.texts[0] == "ref [EMAIL_2] [ORG_1]"
    assert batch.texts[2] == "[EMAIL_3]"


_CROSSING_PIECE = st.sampled_from(
    [
        "Ana", "María", "López", "Quintanova", "Lote", "4111", "1111", "S.L.", "Don", "4B",
        "ana@example.org", "192.0.2.44", "[EMAIL_1]", _CROSSED, "[", "x",
    ]
)  # fmt: skip
_CROSSING_JOINER = st.sampled_from(
    [" ", " ", ".", ", ", "-", ":", "_", "\n", "\\n", "%20", "\u00ad", "&#32;"]
)
_CROSSING_TEXT = st.one_of(
    st.lists(st.tuples(_CROSSING_PIECE, _CROSSING_JOINER), min_size=1, max_size=7).map(
        lambda pairs: "".join(piece + joiner for piece, joiner in pairs)
    ),
    st.text(st.characters(codec="utf-8"), max_size=20),
)
_CROSSING_BATCH = st.lists(_CROSSING_TEXT, min_size=1, max_size=3)
# With what the rules find by its name and, in one reading only, by its backslashes.
_CROSSING_BACKSLASH_BATCH = st.lists(
    st.lists(
        st.tuples(
            st.one_of(
                _CROSSING_PIECE,
                st.sampled_from(
                    [
                        f'password: "{_CROSSED}"',
                        f'password: "López:k4{_BS}!"',
                        "López:k4!",
                        f"token: user{_BS}_id",
                        f"user{_BS}_id",
                    ]
                ),
            ),
            st.one_of(_CROSSING_JOINER, st.sampled_from(["_", f"{_BS}_", f"{_BS} ", f"{_BS}-"])),
        ),
        min_size=1,
        max_size=6,
    ).map(lambda pairs: "".join(piece + joiner for piece, joiner in pairs)),
    min_size=1,
    max_size=3,
)


def _cuts_a_sequence(text: str, start: int, end: int) -> bool:
    """Whether a range of the text as written starts or ends where its decoded form has no place."""
    form = decode(text)
    return any(form.inside_escape(at) or form.touches_removed(at) for at in (start, end))


@st.composite
def _phrases_of(draw: st.DrawFn, texts: list[str], most: int) -> list[tuple[str, str, float]]:
    written = [text for text in texts if text] or ["x"]
    phrases = []
    for text in draw(st.lists(st.sampled_from(written), max_size=most)):
        start = draw(st.integers(0, len(text) - 1))
        end = draw(st.integers(start + 1, len(text)))
        # The rules read no half of an escape as an address, a secret or a number.
        kinds = ["PERSON", "ORG", "ADDRESS"]
        if not _cuts_a_sequence(text, start, end):
            kinds += ["SECRET", "EMAIL", "PHONE"]
        score = draw(st.sampled_from([0.5, 0.8]))
        phrases.append((text[start:end], draw(st.sampled_from(kinds)), score))
    return phrases


@st.composite
def _crossing(
    draw: st.DrawFn, batches: st.SearchStrategy[list[str]] = _CROSSING_BATCH
) -> tuple[list[str], list[_Phrases]]:
    texts = draw(batches)
    return texts, [
        _Phrases("terms", PRIORITY_DICTIONARY, draw(_phrases_of(texts, 2))),
        _Phrases("values", PRIORITY_RULE, draw(_phrases_of(texts, 2))),
        _Phrases("names", PRIORITY_ML, draw(_phrases_of(texts, 3))),
    ]


def _positions(spans: list[Span]) -> set[int]:
    return {position for span in spans for position in range(span.start, span.end)}


def _words_left(text: str, start: int, end: int, kind: str, replaced: set[int]) -> list[str]:
    """The words of a value of a type in a text with a letter or a digit that is not replaced, but
    those that name nobody."""
    nobody = {"PERSON": TITLES | PARTICLES, "ORG": LEGAL_FORMS | CONNECTORS}.get(kind, frozenset())
    return [
        word.group()
        for word in re.compile(r"\S+").finditer(text, start, end)
        if any(text[at].isalnum() and at not in replaced for at in range(*word.span()))
        and normalize_key(word.group().strip(string.punctuation)).replace(".", "") not in nobody
    ]


@settings(max_examples=300, deadline=None)
@given(_crossing(), st.booleans())
def test_no_part_of_a_detected_value_is_sent(
    drawn: tuple[list[str], list[_Phrases]], propagate: bool
) -> None:
    texts, detectors = drawn
    engine = Pseudonymizer([*detectors, RuleDetector()], propagate=propagate)
    for text, spans in zip(texts, engine.analyze(texts), strict=True):
        for detector in engine.detectors if not decode(text).changed else ():
            for span in detector.detect(text):
                left = _words_left(text, span.start, span.end, span.entity_type, _positions(spans))
                assert left == []


@settings(max_examples=300, deadline=None)
@given(_crossing())
def test_no_part_of_a_known_value_is_sent(drawn: tuple[list[str], list[_Phrases]]) -> None:
    texts, detectors = drawn
    engine = Pseudonymizer([*detectors, RuleDetector()])
    known = [
        (entity.entity_type, build_term_pattern(entity.surface))
        for entity in engine.pseudonymize(texts).mapping.entities()
        if entity.entity_type != "LITERAL" and len(entity.key) >= 3
    ]
    for text, spans in zip(texts, engine.analyze(texts), strict=True):
        for kind, pattern in known if not decode(text).changed else ():
            for match in pattern.finditer(text):
                assert _words_left(text, *match.span(), kind, _positions(spans)) == []


_CROSSING_TERMS = [
    Term("Ana María", "PERSON", aliases=("Ana",)),
    Term("María López", "PERSON"),
    Term("López", "ORG"),
    Term("Lote 4111", "PROJECT"),
    Term("Quintanova Lote", "ORG"),
    Term("Don Quintanova", "PERSON"),
]


@settings(max_examples=300, deadline=None)
@given(
    st.one_of(_crossing(), _crossing(_CROSSING_BACKSLASH_BATCH)),
    _CROSSING_TEXT,
    st.sampled_from([[], ["María López"], ["Quintanova Lote", "Ana"]]),
    st.sets(st.integers(0, 2)),
)
def test_joining_values_loses_nothing_that_is_replaced_or_refused_without_it(
    drawn: tuple[list[str], list[_Phrases]], unread: str, allow_list: list[str], labels: set[int]
) -> None:
    texts, (terms, values, names) = drawn
    engine = Pseudonymizer(
        [DictionaryDetector(_CROSSING_TERMS), terms, values, RuleDetector()],
        contextual=[names],
        allow_list=allow_list,
        person_tokens=True,
        org_tokens=True,
    )
    read = {index for index in labels if index < len(texts)}

    def outcome() -> tuple[list[list[Span]], set[str], bool]:
        mapping = engine.pseudonymize(texts, labels=read).mapping
        refused = audit_outbound([unread], mapping, min_length=3).leaked_entities > 0
        keys = {entity.key for entity in mapping.entities()}
        return engine.analyze(texts, labels=read), keys, refused

    after, keys_after, refused_after = outcome()
    with pytest.MonkeyPatch.context() as patch:
        _join_nothing(patch)
        before, keys_before, refused_before = outcome()
    for old, new in zip(before, after, strict=True):
        assert _positions(old) <= _positions(new)
    assert keys_before <= keys_after
    assert refused_after or not refused_before


@settings(max_examples=300, deadline=None)
@given(_crossing(), _CROSSING_BATCH)
def test_appending_texts_keeps_every_entity_with_values_that_cross(
    drawn: tuple[list[str], list[_Phrases]], appended: list[str]
) -> None:
    texts, detectors = drawn
    # A batch with a backslash before punctuation is numbered as architecture §4.7 says.
    if any(form.unescaped for text in (*texts, *appended) for form in decodings(text)):
        return
    # A detector finds a value wherever it is: one found by its context only in the added texts can
    # change the numbers of those before them (architecture §4.8).
    engine = Pseudonymizer([*detectors, RuleDetector()], person_tokens=True, org_tokens=True)
    longer = engine.pseudonymize([*texts, *appended]).mapping
    for entity in engine.pseudonymize(texts).mapping.entities():
        assert longer.get(entity.key) == entity


def test_values_that_cross_take_little_time() -> None:
    # Each text adds a value that crosses the ones before it in the first text.
    chain, named = _chain(1_000)
    started = time.perf_counter()
    batch = Pseudonymizer([RuleDetector()]).pseudonymize([chain, *named])
    assert time.perf_counter() - started < 10.0
    assert re.search(r"k\d", batch.texts[0]) is None
