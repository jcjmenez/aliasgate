import itertools
import random

import pytest
from hypothesis import given
from hypothesis import strategies as st

from aliasgate.resolve import absorb_overlaps, join_cut, merge_overlaps, resolve_overlaps
from aliasgate.types import Span


def _span(
    start: int,
    end: int,
    *,
    priority: int = 40,
    score: float = 0.9,
    entity_type: str = "PERSON",
    source: str = "fake",
    link: str | None = None,
) -> Span:
    return Span(start, end, entity_type, score, source, priority, link)


def _order_key(span: Span) -> tuple[int, float, int, int, str, str, str]:
    return (
        -span.priority,
        -span.score,
        -(span.end - span.start),
        span.start,
        span.entity_type,
        span.source,
        span.link or "",
    )


def _overlap(a: Span, b: Span) -> bool:
    return a.start < b.end and b.start < a.end


def test_no_spans_gives_an_empty_list() -> None:
    assert resolve_overlaps([]) == []


def test_one_span_is_returned() -> None:
    span = _span(0, 5)
    assert resolve_overlaps([span]) == [span]


def test_disjoint_spans_are_kept_and_sorted_by_start() -> None:
    first, second = _span(0, 3), _span(5, 9)
    assert resolve_overlaps([second, first]) == [first, second]


def test_higher_priority_wins_regardless_of_score_and_length() -> None:
    long_confident = _span(0, 10, priority=40, score=1.0)
    short_unsure = _span(2, 4, priority=60, score=0.1)
    assert resolve_overlaps([long_confident, short_unsure]) == [short_unsure]


def test_same_priority_higher_score_wins() -> None:
    long_unsure = _span(0, 10, score=0.5)
    short_confident = _span(2, 4, score=0.9)
    assert resolve_overlaps([long_unsure, short_confident]) == [short_confident]


def test_same_priority_and_score_longer_wins() -> None:
    short, long = _span(2, 4), _span(0, 10)
    assert resolve_overlaps([short, long]) == [long]


def test_full_tie_earlier_start_wins() -> None:
    early, late = _span(0, 4), _span(2, 6)
    assert resolve_overlaps([late, early]) == [early]


def test_same_range_tie_is_broken_by_entity_type() -> None:
    person, org = _span(0, 4, entity_type="PERSON"), _span(0, 4, entity_type="ORG")
    assert resolve_overlaps([person, org]) == [org]


@pytest.mark.parametrize("swap", [False, True])
def test_spans_that_differ_only_by_link_resolve_the_same_whatever_the_order(swap: bool) -> None:
    unlinked, first, second = _span(0, 4), _span(0, 4, link="a:1"), _span(0, 4, link="a:2")
    spans = [second, first, unlinked] if swap else [unlinked, first, second]
    linked = [second, first] if swap else [first, second]
    assert resolve_overlaps(spans) == [unlinked]
    assert resolve_overlaps(linked) == [first]


def test_adjacent_spans_do_not_overlap() -> None:
    left, right = _span(0, 4), _span(4, 8)
    assert resolve_overlaps([right, left]) == [left, right]


def test_zero_length_spans_are_dropped_and_block_nothing() -> None:
    empty = _span(2, 2, priority=100)
    covering = _span(0, 5)
    assert resolve_overlaps([empty, covering]) == [covering]
    assert resolve_overlaps([_span(3, 3)]) == []


def test_partially_overlapping_lower_priority_span_is_discarded_entirely() -> None:
    winner, loser = _span(0, 5, priority=60), _span(3, 10, priority=40)
    assert resolve_overlaps([loser, winner]) == [winner]


def test_a_rejected_span_does_not_block_later_ones() -> None:
    first = _span(0, 5, priority=60)
    rejected = _span(4, 8, priority=40)
    third = _span(7, 10, priority=20)
    assert resolve_overlaps([third, rejected, first]) == [first, third]


def test_input_may_be_any_iterable() -> None:
    spans = [_span(5, 9), _span(0, 3)]
    assert resolve_overlaps(iter(spans)) == [spans[1], spans[0]]


_SPANS = st.lists(
    st.builds(
        lambda start, length, priority, score, entity_type, source, link: _span(
            start,
            start + length,
            priority=priority,
            score=score,
            entity_type=entity_type,
            source=source,
            link=link,
        ),
        st.integers(min_value=0, max_value=30),
        st.integers(min_value=0, max_value=10),
        st.sampled_from([20, 40, 60, 80, 100]),
        st.sampled_from([0.5, 0.9, 1.0]),
        st.sampled_from(["ORG", "PERSON"]),
        st.sampled_from(["a", "b"]),
        st.sampled_from([None, "a:1", "a:2", "b:1"]),
    ),
    max_size=25,
)


@given(_SPANS)
def test_output_is_sorted_pairwise_disjoint_and_a_subset_of_the_input(spans: list[Span]) -> None:
    resolved = resolve_overlaps(spans)
    assert resolved == sorted(resolved, key=lambda span: span.start)
    assert all(not _overlap(a, b) for i, a in enumerate(resolved) for b in resolved[i + 1 :])
    assert all(span in spans and span.start < span.end for span in resolved)


@given(_SPANS)
def test_the_first_span_in_resolution_order_is_always_kept(spans: list[Span]) -> None:
    candidates = [span for span in spans if span.start < span.end]
    resolved = resolve_overlaps(spans)
    if candidates:
        assert min(candidates, key=_order_key) in resolved
        assert max(span.priority for span in resolved) == max(s.priority for s in candidates)


@given(_SPANS)
def test_every_dropped_span_overlaps_a_kept_one(spans: list[Span]) -> None:
    resolved = resolve_overlaps(spans)
    for span in spans:
        if span.start < span.end and span not in resolved:
            assert any(_overlap(span, kept) for kept in resolved)


@given(_SPANS, st.randoms(use_true_random=False))
def test_input_order_does_not_change_the_result(spans: list[Span], rng: random.Random) -> None:
    shuffled = list(spans)
    rng.shuffle(shuffled)
    assert resolve_overlaps(shuffled) == resolve_overlaps(spans)


# absorb_overlaps (slice 25): a URL absorbs the spans that overlap it.


def _url(
    start: int,
    end: int,
    *,
    priority: int = 60,
    score: float = 0.9,
    source: str = "rules",
    link: str | None = None,
) -> Span:
    return Span(start, end, "URL", score, source, priority, link)


def test_a_span_inside_a_url_is_absorbed_by_the_url() -> None:
    url = _url(0, 40)
    email = _span(20, 35, entity_type="EMAIL", priority=60, score=1.0, source="rules")
    assert absorb_overlaps([email, url], "URL") == [url]


def test_a_dictionary_span_inside_a_url_is_absorbed_by_the_url() -> None:
    url = _url(4, 40)
    term = _span(24, 30, entity_type="ORG", priority=80, score=1.0, source="dictionary")
    assert absorb_overlaps([url, term], "URL") == [url]


def test_a_span_that_starts_inside_a_url_and_ends_after_it_widens_the_url() -> None:
    url = _url(5, 30)
    card = _span(26, 45, entity_type="CREDIT_CARD", priority=60, score=1.0, source="rules")
    assert absorb_overlaps([url, card], "URL") == [_url(5, 45)]


def test_a_span_that_starts_before_a_url_and_ends_inside_it_widens_the_url() -> None:
    url = _url(10, 30)
    name = _span(2, 14, priority=40)
    assert absorb_overlaps([name, url], "URL") == [_url(2, 30)]


def test_a_chain_of_overlaps_is_absorbed_whole() -> None:
    url, middle, last = _url(0, 10), _span(8, 20), _span(18, 30, entity_type="ORG")
    assert absorb_overlaps([last, url, middle], "URL") == [_url(0, 30)]


def test_spans_that_only_touch_a_url_are_returned_unchanged() -> None:
    before, url, after = _span(0, 5), _url(5, 20), _span(20, 25)
    assert absorb_overlaps([after, url, before], "URL") == [before, url, after]


def test_a_group_without_a_url_is_returned_unchanged() -> None:
    person, org, url = _span(0, 10), _span(5, 15, entity_type="ORG"), _url(30, 40)
    assert absorb_overlaps([url, org, person], "URL") == [person, org, url]


def test_an_anchor_that_covers_the_group_is_returned_with_its_link() -> None:
    url = _url(0, 40, priority=80, score=1.0, source="dictionary", link="dictionary:3")
    inner = _span(10, 20, entity_type="EMAIL", priority=60, score=1.0, source="rules")
    assert absorb_overlaps([inner, url], "URL") == [url]


def test_a_widened_url_has_no_link_and_the_anchor_score_source_and_priority() -> None:
    url = _url(0, 20, priority=80, score=0.7, source="dictionary", link="dictionary:3")
    tail = _span(15, 30, entity_type="PHONE", priority=60, score=0.9, source="rules")
    assert absorb_overlaps([url, tail], "URL") == [Span(0, 30, "URL", 0.7, "dictionary", 80, None)]


def test_with_two_urls_in_a_group_the_anchor_is_the_first_in_resolution_order() -> None:
    rule_url = _url(0, 20)
    dictionary_url = _url(15, 30, priority=80, score=1.0, source="dictionary")
    assert absorb_overlaps([rule_url, dictionary_url], "URL") == [
        Span(0, 30, "URL", 1.0, "dictionary", 80)
    ]


def test_absorb_drops_zero_length_spans() -> None:
    url = _url(0, 10)
    assert absorb_overlaps([_span(5, 5), url, _span(12, 12)], "URL") == [url]


def test_absorb_accepts_any_iterable_and_the_type_to_absorb_with() -> None:
    org, person = _span(0, 10, entity_type="ORG"), _span(5, 15)
    assert absorb_overlaps(iter([person, org]), "ORG") == [
        Span(0, 15, "ORG", org.score, org.source, org.priority)
    ]


_MIXED_SPANS = st.lists(
    st.builds(
        lambda start, length, priority, score, entity_type, source, link: _span(
            start,
            start + length,
            priority=priority,
            score=score,
            entity_type=entity_type,
            source=source,
            link=link,
        ),
        st.integers(min_value=0, max_value=40),
        st.integers(min_value=0, max_value=12),
        st.sampled_from([20, 40, 60, 80, 100]),
        st.sampled_from([0.5, 0.9, 1.0]),
        st.sampled_from(["URL", "ORG", "PERSON", "EMAIL"]),
        st.sampled_from(["a", "b"]),
        st.sampled_from([None, "a:1", "b:1"]),
    ),
    max_size=25,
)


def _groups(spans: list[Span]) -> list[list[Span]]:
    """Connected sets of overlapping spans, computed pairwise (the oracle for the sweep)."""
    remaining = [span for span in spans if span.start < span.end]
    groups: list[list[Span]] = []
    while remaining:
        group = [remaining.pop()]
        grew = True
        while grew:
            grew = False
            for span in list(remaining):
                if any(_overlap(span, member) for member in group):
                    group.append(span)
                    remaining.remove(span)
                    grew = True
        groups.append(group)
    return groups


@given(_MIXED_SPANS, st.randoms(use_true_random=False))
def test_absorb_does_not_depend_on_the_order_of_the_input(
    spans: list[Span], rng: random.Random
) -> None:
    shuffled = list(spans)
    rng.shuffle(shuffled)
    assert absorb_overlaps(shuffled, "URL") == absorb_overlaps(spans, "URL")


@given(_MIXED_SPANS)
def test_absorb_replaces_each_group_with_a_url_by_one_url_span(spans: list[Span]) -> None:
    absorbed = absorb_overlaps(spans, "URL")
    urls = [span for span in absorbed if span.entity_type == "URL"]
    for url in urls:
        assert all(other is url or not _overlap(url, other) for other in absorbed)
    for group in _groups(spans):
        if any(span.entity_type == "URL" for span in group):
            start, end = min(s.start for s in group), max(s.end for s in group)
            covering = [url for url in urls if url.start == start and url.end == end]
            assert len(covering) == 1
        else:
            assert all(span in absorbed for span in group)
    assert absorbed == sorted(absorbed, key=lambda span: (span.start, span.end))


# Absorbed only when a higher layer cuts the value (slice 37) ------------------------------------


def _email(start: int, end: int) -> Span:
    return Span(start, end, "EMAIL", 1.0, "rules", 60, None)


def _term(start: int, end: int, entity_type: str = "ORG") -> Span:
    return Span(start, end, entity_type, 1.0, "dictionary", 80, None)


def test_a_dictionary_span_inside_an_email_is_absorbed_by_the_email() -> None:
    email, term = _email(5, 35), _term(15, 25)
    assert absorb_overlaps([term, email], "EMAIL", only_when_cut=True) == [email]


def test_a_dictionary_span_that_starts_before_an_email_is_absorbed_over_both() -> None:
    term, email = _term(0, 10), _email(5, 35)
    assert absorb_overlaps([term, email], "EMAIL", only_when_cut=True) == [_email(0, 35)]


@pytest.mark.parametrize(("start", "end"), [(5, 35), (0, 40)], ids=["equal", "wider"])
def test_a_dictionary_span_that_covers_the_email_is_left_to_win(start: int, end: int) -> None:
    email, term = _email(5, 35), _term(start, end, "PERSON")
    assert absorb_overlaps([email, term], "EMAIL", only_when_cut=True) == [term, email]


def test_a_group_whose_winner_does_not_outrank_the_email_is_left_as_it_is() -> None:
    email, card = _email(0, 30), Span(10, 45, "CREDIT_CARD", 1.0, "rules", 60, None)
    assert absorb_overlaps([card, email], "EMAIL", only_when_cut=True) == [email, card]


def test_a_dictionary_span_of_the_same_type_inside_the_value_is_absorbed_without_its_link() -> None:
    email, term = _email(0, 32), Span(10, 32, "EMAIL", 1.0, "dictionary", 80, "dictionary:1")
    assert absorb_overlaps([email, term], "EMAIL", only_when_cut=True) == [
        Span(0, 32, "EMAIL", 1.0, "dictionary", 80, None)
    ]


def test_without_only_when_cut_a_covering_term_is_absorbed_as_before() -> None:
    email, term = _email(5, 35), _term(5, 35, "PERSON")
    assert absorb_overlaps([term, email], "EMAIL") == [email]


@given(_MIXED_SPANS, st.randoms(use_true_random=False))
def test_absorbing_only_when_cut_does_not_depend_on_the_order_of_the_input(
    spans: list[Span], rng: random.Random
) -> None:
    shuffled = list(spans)
    rng.shuffle(shuffled)
    assert absorb_overlaps(shuffled, "EMAIL", only_when_cut=True) == absorb_overlaps(
        spans, "EMAIL", only_when_cut=True
    )


@given(_MIXED_SPANS)
def test_absorbing_only_when_cut_absorbs_exactly_the_groups_a_higher_layer_cuts(
    spans: list[Span],
) -> None:
    absorbed = absorb_overlaps(spans, "EMAIL", only_when_cut=True)
    for group in _groups(spans):
        emails = [span for span in group if span.entity_type == "EMAIL"]
        winner = min(group, key=_order_key)
        start, end = min(s.start for s in group), max(s.end for s in group)
        covers = winner.start == start and winner.end == end
        cut = bool(emails) and not covers and winner.priority > min(s.priority for s in emails)
        if cut:
            inside = [span for span in absorbed if start <= span.start and span.end <= end]
            assert [(s.start, s.end, s.entity_type) for s in inside] == [(start, end, "EMAIL")]
        else:
            assert all(span in absorbed for span in group)
    assert absorbed == sorted(absorbed, key=lambda span: (span.start, span.end))


# Absorbed when a value of the same layer and another type cuts it (slice 38) --------------------


def _card(start: int, end: int) -> Span:
    return Span(start, end, "CREDIT_CARD", 1.0, "rules", 60, None)


@pytest.mark.parametrize(
    ("email", "card"),
    [((0, 20), (16, 35)), ((0, 25), (16, 35)), ((16, 35), (0, 20)), ((10, 35), (0, 20))],
    ids=["card-wins-after", "email-wins-before", "card-wins-before", "email-wins-after"],
)
def test_an_email_and_a_card_of_the_rules_that_cut_each_other_become_one_email(
    email: tuple[int, int], card: tuple[int, int]
) -> None:
    spans = [_email(*email), _card(*card)]
    start, end = min(email[0], card[0]), max(email[1], card[1])
    assert absorb_overlaps(spans, "EMAIL", only_when_cut=True, same_layer=True) == [
        _email(start, end)
    ]


def test_a_card_of_the_rules_inside_an_email_is_left_to_lose() -> None:
    email, card = _email(0, 40), _card(10, 29)
    assert absorb_overlaps([card, email], "EMAIL", only_when_cut=True, same_layer=True) == [
        email,
        card,
    ]


def test_an_email_that_a_lower_layer_cuts_is_left_as_it_is() -> None:
    email, person = _email(10, 30), _span(0, 15)
    assert absorb_overlaps([email, person], "EMAIL", only_when_cut=True, same_layer=True) == [
        person,
        email,
    ]


def test_an_email_that_covers_its_layer_is_left_when_only_a_lower_layer_sticks_out() -> None:
    email, card, person = _email(0, 30), _card(10, 25), _span(25, 40)
    spans = [email, card, person]
    assert absorb_overlaps(spans, "EMAIL", only_when_cut=True, same_layer=True) == spans


def test_an_email_and_a_card_that_a_lower_layer_cuts_are_absorbed_over_the_whole_group() -> None:
    email, card, person = _email(0, 20), _card(16, 35), _span(30, 45)
    absorbed = absorb_overlaps([email, card, person], "EMAIL", only_when_cut=True, same_layer=True)
    assert absorbed == [_email(0, 45)]


def test_two_values_of_the_type_and_the_layer_are_left_as_they_are() -> None:
    first, second = _email(0, 20), Span(10, 30, "EMAIL", 1.0, "pem", 60, None)
    assert absorb_overlaps([first, second], "EMAIL", only_when_cut=True, same_layer=True) == [
        first,
        second,
    ]


def test_without_same_layer_an_email_and_a_card_that_cut_each_other_are_left_as_they_are() -> None:
    email, card = _email(0, 20), _card(16, 35)
    assert absorb_overlaps([email, card], "EMAIL", only_when_cut=True) == [email, card]


def test_a_higher_layer_that_cuts_the_email_is_absorbed_with_same_layer_too() -> None:
    term, email = _term(0, 10), _email(5, 35)
    assert absorb_overlaps([term, email], "EMAIL", only_when_cut=True, same_layer=True) == [
        _email(0, 35)
    ]


@given(_MIXED_SPANS, st.randoms(use_true_random=False))
def test_absorbing_with_same_layer_does_not_depend_on_the_order_of_the_input(
    spans: list[Span], rng: random.Random
) -> None:
    shuffled = list(spans)
    rng.shuffle(shuffled)
    assert absorb_overlaps(
        shuffled, "EMAIL", only_when_cut=True, same_layer=True
    ) == absorb_overlaps(spans, "EMAIL", only_when_cut=True, same_layer=True)


def _covers(winner: Span, spans: list[Span]) -> bool:
    return winner.start <= min(s.start for s in spans) and winner.end >= max(s.end for s in spans)


@given(_MIXED_SPANS)
def test_absorbing_with_same_layer_absorbs_exactly_the_groups_cut_by_a_layer_or_its_own(
    spans: list[Span],
) -> None:
    absorbed = absorb_overlaps(spans, "EMAIL", only_when_cut=True, same_layer=True)
    for group in _groups(spans):
        emails = [span for span in group if span.entity_type == "EMAIL"]
        winner = min(group, key=_order_key)
        start, end = min(s.start for s in group), max(s.end for s in group)
        lowest = min((s.priority for s in emails), default=0)
        layer = [span for span in group if span.priority == lowest]
        higher = winner.priority > lowest and not _covers(winner, group)
        same = (
            winner.priority == lowest
            and any(span.entity_type != "EMAIL" for span in layer)
            and not _covers(winner, layer)
        )
        if emails and (higher or same):
            inside = [span for span in absorbed if start <= span.start and span.end <= end]
            assert [(s.start, s.end, s.entity_type) for s in inside] == [(start, end, "EMAIL")]
        else:
            assert all(span in absorbed for span in group)
    assert absorbed == sorted(absorbed, key=lambda span: (span.start, span.end))


# Merging overlapping member spans (slice 32) ---------------------------------------------------


def _number(span: Span) -> bool:
    return span.priority == 60 and span.entity_type in {"PHONE", "CREDIT_CARD"}


def _rule(start: int, end: int, entity_type: str = "PHONE", score: float = 0.9) -> Span:
    return _span(start, end, priority=60, score=score, entity_type=entity_type, source="rules")


def test_two_overlapping_members_become_one_span_typed_as_the_higher_scored() -> None:
    phone, card = _rule(0, 15), _rule(10, 30, "CREDIT_CARD", 1.0)
    assert merge_overlaps([phone, card], _number) == [Span(0, 30, "CREDIT_CARD", 1.0, "rules", 60)]


def test_a_chain_of_three_overlapping_members_becomes_one_span() -> None:
    spans = [_rule(0, 10), _rule(8, 20, "CREDIT_CARD", 1.0), _rule(18, 25)]
    assert merge_overlaps(spans, _number) == [Span(0, 25, "CREDIT_CARD", 1.0, "rules", 60)]


def test_members_that_only_touch_stay_apart() -> None:
    spans = [_rule(0, 10), _rule(10, 20, "CREDIT_CARD", 1.0)]
    assert merge_overlaps(spans, _number) == spans


def test_a_non_member_is_returned_unchanged_and_does_not_join_members() -> None:
    first, second = _rule(0, 10), _rule(12, 20)
    person = _span(5, 15, priority=80)
    assert merge_overlaps([second, person, first], _number) == [first, person, second]


def test_a_non_member_overlapping_a_member_is_left_to_the_resolution() -> None:
    phone = _rule(0, 15)
    email = _span(10, 30, priority=60, score=1.0, entity_type="EMAIL", source="rules")
    assert merge_overlaps([email, phone], _number) == [phone, email]


def test_a_single_member_is_returned_unchanged() -> None:
    phone = _rule(3, 9)
    assert merge_overlaps([phone], _number) == [phone]


def test_a_merged_span_keeps_the_anchor_link_only_when_the_anchor_covers_the_group() -> None:
    linked = _span(0, 20, priority=60, score=1.0, entity_type="PHONE", link="a:1")
    inside = _rule(5, 10)
    assert merge_overlaps([inside, linked], _number) == [linked]
    widened = merge_overlaps([_rule(15, 25), linked], _number)
    assert widened == [Span(0, 25, "PHONE", 1.0, "fake", 60)]


def test_merge_drops_zero_length_spans_and_accepts_any_iterable() -> None:
    assert merge_overlaps(iter([_rule(4, 4), _span(2, 2)]), _number) == []


def _member(span: Span) -> bool:
    return span.entity_type in {"ORG", "PERSON"}


@given(_MIXED_SPANS, st.randoms(use_true_random=False))
def test_merge_does_not_depend_on_the_order_of_the_input(
    spans: list[Span], rng: random.Random
) -> None:
    shuffled = list(spans)
    rng.shuffle(shuffled)
    assert merge_overlaps(shuffled, _member) == merge_overlaps(spans, _member)


@given(_MIXED_SPANS)
def test_merged_members_are_disjoint_and_cover_every_position_of_the_input_members(
    spans: list[Span],
) -> None:
    merged = merge_overlaps(spans, _member)
    members = [span for span in merged if _member(span)]
    assert all(not _overlap(a, b) for i, a in enumerate(members) for b in members[i + 1 :])
    covered = {position for span in members for position in range(span.start, span.end)}
    assert covered == {
        position for span in spans if _member(span) for position in range(span.start, span.end)
    }
    others = [span for span in spans if not _member(span) and span.start < span.end]

    def total(span: Span) -> tuple[int, int, tuple[int, float, int, int, str, str, str]]:
        return span.start, span.end, _order_key(span)

    assert sorted((span for span in merged if not _member(span)), key=total) == sorted(
        others, key=total
    )
    assert merged == sorted(merged, key=lambda span: (span.start, span.end))
    for span in members:
        group = [
            m
            for m in spans
            if _member(m) and span.start <= m.start < m.end <= span.end  # empty ones are dropped
        ]
        anchor = min(group, key=_order_key)
        assert (span.entity_type, span.score, span.source, span.priority) == (
            anchor.entity_type,
            anchor.score,
            anchor.source,
            anchor.priority,
        )


# A value that another one cuts (slice 50) -------------------------------------------------------


def _name(start: int, end: int, *, score: float = 0.9) -> Span:
    return Span(start, end, "PERSON", score, "gliner", 40, None)


def _joined(
    spans: list[Span], *, whole: frozenset[Span] = frozenset()
) -> tuple[list[Span], list[Span]]:
    """The spans joined over their own resolution; those in `whole` would not be sent in part."""
    resolved = resolve_overlaps(spans)
    covered = {position for span in resolved for position in range(span.start, span.end)}

    def sent(span: Span) -> bool:
        return span not in whole and not covered.issuperset(range(span.start, span.end))

    return join_cut(spans, resolved, sent)


def test_a_cut_span_that_covers_the_one_that_cuts_it_takes_its_place() -> None:
    term, name = _term(0, 10), _name(0, 15)
    assert _joined([term, name]) == ([name], [term])


def test_the_first_in_resolution_order_of_the_spans_that_cover_the_group_is_the_joined_one() -> (
    None
):
    term, unsure, sure = _term(5, 10), _name(0, 15, score=0.5), _name(0, 15, score=0.8)
    assert _joined([unsure, term, sure]) == ([sure], [term])


def test_a_joined_span_that_no_span_covers_is_the_first_of_the_group_without_its_link() -> None:
    term, card = Span(0, 9, "PROJECT", 1.0, "dictionary", 80, "dictionary:3"), _card(5, 24)
    joined, parts = _joined([card, term])
    assert joined == [Span(0, 24, "PROJECT", 1.0, "dictionary", 80, None)]
    assert parts == [term, card]


def test_a_literal_never_gives_its_type_to_a_joined_span() -> None:
    literal, phone = Span(0, 9, "LITERAL", 1.0, "literal", 100, None), _span(7, 24, priority=60)
    joined, parts = _joined([literal, phone])
    assert joined == [_span(0, 24, priority=60)]
    assert parts == [literal, phone]
    covering = _name(0, 24)
    assert _joined([literal, covering]) == ([covering], [literal])


def test_a_span_that_is_not_sent_in_part_joins_nothing() -> None:
    term, name, email = _term(4, 14), _name(0, 14), _email(20, 40)
    assert _joined([email, name, term], whole=frozenset({name})) == ([term, email], [])
    assert join_cut([email, term], [email, term], lambda span: True) == ([term, email], [])
    assert _joined([]) == ([], [])


def test_a_chain_of_cut_spans_is_joined_whole_and_its_neighbours_stay() -> None:
    spans = [_term(0, 5), _name(4, 12), _term(10, 16), _name(15, 20), _email(20, 30)]
    joined, parts = _joined(spans)
    assert joined == [_term(0, 20), _email(20, 30)]
    assert parts == spans[:4]


def _covered(spans: list[Span]) -> set[int]:
    return {position for span in spans for position in range(span.start, span.end)}


@given(_MIXED_SPANS, st.randoms(use_true_random=False))
def test_joining_cut_spans_covers_every_span_and_keeps_the_rest_as_resolved(
    spans: list[Span], rng: random.Random
) -> None:
    resolved = resolve_overlaps(spans)
    joined, parts = _joined(spans)
    assert _covered(joined) == _covered(spans)
    assert all(a.end <= b.start for a, b in itertools.pairwise(joined))
    # A replaced span is still one, or lies inside a joined one and is returned as a part of it.
    for span in resolved:
        assert (span in joined) != (span in parts) or any(
            (span.start, span.end) == (other.start, other.end) for other in joined
        )
    for span in joined:
        assert span in resolved or any(_overlap(span, part) for part in parts)
    shuffled = list(spans)
    rng.shuffle(shuffled)
    assert _joined(shuffled) == (joined, parts)
