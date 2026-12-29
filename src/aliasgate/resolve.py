"""Overlap resolution between the spans that detectors report for one text."""

from bisect import bisect_left
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace

from aliasgate.types import LITERAL, Span


def _resolution_order(span: Span) -> tuple[int, float, int, int, str, str, str]:
    # Architecture §3.3, step 2. The trailing keys only make the order total.
    return (
        -span.priority,
        -span.score,
        -(span.end - span.start),
        span.start,
        span.entity_type,
        span.source,
        span.link or "",
    )


def resolve_overlaps(spans: Iterable[Span]) -> list[Span]:
    """Return non-overlapping spans sorted by start, chosen as in architecture §3.3."""
    accepted: list[Span] = []  # pairwise disjoint, sorted by start
    starts: list[int] = []
    for span in sorted((span for span in spans if span.start < span.end), key=_resolution_order):
        # Only the accepted span with the greatest start before span.end can overlap it.
        index = bisect_left(starts, span.end)
        if index > 0 and accepted[index - 1].end > span.start:
            continue
        accepted.insert(index, span)
        starts.insert(index, span.start)
    return accepted


def absorb_overlaps(
    spans: Iterable[Span],
    entity_type: str,
    *,
    only_when_cut: bool = False,
    same_layer: bool = False,
) -> list[Span]:
    """Replace each group of spans that overlap one another, directly or through other spans,
    and hold a span of `entity_type`, by one span of that type over the whole group.

    The span's score, source and priority are those of the group's first span of the type in
    resolution order (its anchor), and so is its link when the anchor covers the group. With
    `only_when_cut`, a group is replaced only when its first span in resolution order has a
    higher priority than one of its spans of the type and does not cover the group: that value
    would lose to a higher layer and be sent in part (slice 37). With `same_layer` too, a group
    whose first span is of the layer of its spans of the type is also replaced when a span of
    that layer has another type and the first span does not cover that layer's spans: one value
    of the two would be sent in part (slice 38). Other groups are returned as they are. The
    result is sorted and does not depend on input order.
    """
    ordered = sorted(
        (span for span in spans if span.start < span.end),
        key=lambda span: (span.start, span.end, _resolution_order(span)),
    )
    absorbed: list[Span] = []
    group: list[Span] = []
    group_end = 0
    for span in ordered:
        # Sorted by start, a span joins the group exactly when it starts before the group ends.
        if group and span.start < group_end:
            group.append(span)
            group_end = max(group_end, span.end)
            continue
        absorbed.extend(_absorbed(group, entity_type, only_when_cut, same_layer))
        group, group_end = [span], span.end
    absorbed.extend(_absorbed(group, entity_type, only_when_cut, same_layer))
    return absorbed


def _absorbed(
    group: list[Span], entity_type: str, only_when_cut: bool, same_layer: bool
) -> list[Span]:
    anchors = [span for span in group if span.entity_type == entity_type]
    if len(group) < 2 or not anchors:
        return group
    if only_when_cut and not _cut(group, anchors, same_layer):
        return group
    return [_over(group, anchors)]


def _cut(group: list[Span], anchors: list[Span], same_layer: bool) -> bool:
    """Whether the group's winner outranks one of its spans of the type and leaves part of the
    group (sorted by start) uncovered, or, with `same_layer`, is of their layer, which holds a
    span of another type, and leaves part of that layer's spans uncovered."""
    winner = min(group, key=_resolution_order)
    floor = min(anchor.priority for anchor in anchors)
    if winner.priority > floor:
        return not _covers(winner, group)
    # Here the winner, which ranks first, is of the layer of every span of the type.
    layer = [span for span in group if span.priority == floor]
    entity_type = anchors[0].entity_type
    return (
        same_layer
        and any(span.entity_type != entity_type for span in layer)
        and not _covers(winner, layer)
    )


def _covers(winner: Span, spans: list[Span]) -> bool:
    return winner.start <= min(span.start for span in spans) and winner.end >= max(
        span.end for span in spans
    )


def merge_overlaps(spans: Iterable[Span], member: Callable[[Span], bool]) -> list[Span]:
    """Replace each group of member spans that overlap one another, directly or through other
    members, by one span over the group, typed as its first span in resolution order.

    That span (the anchor) gives the score, source and priority, and its link when it covers the
    group. Spans that are not members are returned as they are and join no group. The result is
    sorted and does not depend on input order.
    """
    ordered = sorted((span for span in spans if span.start < span.end), key=_position_order)
    merged: list[Span] = []
    group: list[Span] = []
    group_end = 0
    for span in ordered:
        if not member(span):
            merged.append(span)
        elif group and span.start < group_end:
            group.append(span)
            group_end = max(group_end, span.end)
        else:
            merged.extend(group[:1] if len(group) < 2 else [_over(group, group)])
            group, group_end = [span], span.end
    merged.extend(group[:1] if len(group) < 2 else [_over(group, group)])
    return sorted(merged, key=_position_order)


def join_cut(
    spans: Iterable[Span], resolved: Sequence[Span], sent: Callable[[Span], bool]
) -> tuple[list[Span], list[Span]]:
    """Make whole every one of `spans` that `resolved`, disjoint spans, would send in part, as
    `sent` tells.

    Such spans, the resolved spans they overlap and one another become one span over them all:
    the first in resolution order that covers the group, or else the first of the group, without
    its link; a placeholder last. Returns the resolved spans and those over a group, sorted by
    start and disjoint, and the members of the groups with another range than the group's. The
    result does not depend on input order.
    """
    cut = [span for span in set(spans).difference(resolved) if sent(span)]
    if not cut:
        return sorted(resolved, key=_position_order), []
    groups: list[list[Span]] = []
    end = 0
    for span in sorted((*resolved, *cut), key=_position_order):
        if groups and span.start < end:
            groups[-1].append(span)
        else:
            groups.append([span])
        end = max(end, span.end)
    joined = [_whole(group) for group in groups]
    parts = [
        span
        for group, whole in zip(groups, joined, strict=True)
        for span in group
        if (span.start, span.end) != (whole.start, whole.end)
    ]
    return joined, parts


def _whole(group: list[Span]) -> Span:
    """The one span over a group sorted by start."""
    start, end = group[0].start, max(span.end for span in group)
    covering = [span for span in group if (span.start, span.end) == (start, end)]
    first = min(
        covering or group, key=lambda span: (span.entity_type == LITERAL, _resolution_order(span))
    )
    return first if covering else replace(first, start=start, end=end, link=None)


def _position_order(span: Span) -> tuple[int, int, tuple[int, float, int, int, str, str, str]]:
    return span.start, span.end, _resolution_order(span)


def _over(group: list[Span], anchors: list[Span]) -> Span:
    """One span from the group's first start (the group is sorted by start) to its last end,
    as the first of `anchors` in resolution order."""
    anchor = min(anchors, key=_resolution_order)
    start, end = group[0].start, max(span.end for span in group)
    if anchor.start == start and anchor.end == end:
        return anchor
    return replace(anchor, start=start, end=end, link=None)
