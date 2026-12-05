"""Overlap resolution between the spans that detectors report for one text."""

from bisect import bisect_left
from collections.abc import Callable, Iterable
from dataclasses import replace

from aliasgate.types import Span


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


def absorb_overlaps(spans: Iterable[Span], entity_type: str) -> list[Span]:
    """Replace each group of spans that overlap one another, directly or through other spans,
    and hold a span of `entity_type`, by one span of that type over the whole group.

    The span's score, source and priority are those of the group's first span of the type in
    resolution order (its anchor), and so is its link when the anchor covers the group. Other
    groups are returned as they are. The result is sorted and does not depend on input order.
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
        absorbed.extend(_absorbed(group, entity_type))
        group, group_end = [span], span.end
    absorbed.extend(_absorbed(group, entity_type))
    return absorbed


def _absorbed(group: list[Span], entity_type: str) -> list[Span]:
    anchors = [span for span in group if span.entity_type == entity_type]
    if len(group) < 2 or not anchors:
        return group
    return [_over(group, anchors)]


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
