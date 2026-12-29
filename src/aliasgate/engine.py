"""Pseudonymisation engine (architecture §4) and placeholder restoration (§5.3)."""

import dataclasses
import functools
import itertools
import json
import re
import time
import types
from bisect import bisect_left, bisect_right
from collections import Counter, abc
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from typing import Final

from aliasgate.common_words import COMMON_WORDS, ROLE_WORDS
from aliasgate.detectors.literal import LiteralDetector
from aliasgate.escapes import Decoded, decode, decodings
from aliasgate.forms import folded
from aliasgate.invisible import visible
from aliasgate.mapping import Entity, Mapping, normalize_key
from aliasgate.names import (
    PARTICLES,
    TITLES,
    is_person,
    name_parts,
    name_words,
    unpunctuated,
)
from aliasgate.orgs import CONNECTORS, LEGAL_FORMS, OrgWord, OrgWordKind, bare_name, org_words
from aliasgate.placeholders import TOLERANT, parse_match
from aliasgate.resolve import absorb_overlaps, join_cut, merge_overlaps, resolve_overlaps
from aliasgate.terms import build_term_pattern, starts_upper
from aliasgate.types import (
    CREDIT_CARD,
    EMAIL,
    IBAN,
    LITERAL,
    NATIONAL_ID,
    ORG,
    PERSON,
    PHONE,
    PRIORITY_PROPAGATION,
    PRIORITY_RULE,
    SECRET,
    TAX_ID,
    URL,
    CrossingDetector,
    Detector,
    KeyedDetector,
    Span,
)

# Literal keys are the exact surface behind a prefix, so that "[PERSON_1]" and "[person_1]"
# in the input stay two entities and both restore byte for byte (architecture §4.4).
_LITERAL_KEY_PREFIX = "\x00literal:"
# Rule spans of these types that overlap become one span (architecture §3.3, slice 32).
_RULE_NUMBERS: Final = frozenset({PHONE, CREDIT_CARD, IBAN, NATIONAL_ID, TAX_ID})

_PROPAGATION_SOURCE = "propagation"
# How many times a text without escapes is searched for values that a `_` joins to a replaced one.
_UNDERSCORE_PASSES: Final = 8

# A replaced range and its entity. The span carries the entity's type and the detector that
# found it ("propagation" for propagated ones).
type _Occurrence = tuple[Span, Entity]
type _Family = tuple[str, int]  # the type and number that an entity and its variants share
# The runs of letters and digits of a text, and the letters that a search ignoring case takes for
# an `i` and case folding does not.
_WORD: Final = re.compile(r"[^\W_]+")
_DOTTED_I: Final = str.maketrans({"\u0130": "i", "\u0131": "i"})


@dataclass(frozen=True, slots=True)
class BatchStats:
    """Counts and timings of one batch, for metrics: no text, no surface.

    `entities_by_type_and_source` counts replaced occurrences by the entity's type and the
    detector name that found them ("propagation" for propagated ones). `detector_seconds` is
    the time each detector spent on the batch, by detector name.
    """

    entities_by_type_and_source: abc.Mapping[tuple[str, str], int]
    detector_seconds: abc.Mapping[str, float]


@dataclass(frozen=True, slots=True)
class PseudonymizedBatch:
    """Pseudonymised texts in input order, the mapping that restores them, and their stats."""

    texts: tuple[str, ...]
    mapping: Mapping
    stats: BatchStats


@dataclass(frozen=True, slots=True)
class _Reading:
    """What steps 1 to 3 give for one reading of a batch, in its own coordinates, or for the union
    of some."""

    mapping: Mapping
    # The entities that each text gives, in order: those that its walk created and, of a union, the
    # values built later that need this text and none after it.
    created: list[tuple[Entity, ...]]
    occurrences: list[list[_Occurrence]]


@dataclass(frozen=True, slots=True)
class _Detected:
    """The resolved spans of a text, those that become entities without an occurrence (step 1), and
    the resolved ones that no detector gave: they join values that none of them covers."""

    spans: list[Span]
    inside: list[Span]
    built: frozenset[Span] = frozenset()


@dataclass(frozen=True, slots=True)
class _Detection:
    """What step 1 finds in one text: as the overlaps are resolved, and with each value that this
    would send in part joined with what cuts it, or None when it cuts none (architecture §3.3)."""

    resolved: _Detected
    joined: _Detected | None


class DetectionError(Exception):
    """A detector failed. Carries the detector name; never carries text."""

    def __init__(self, detector_name: str, reason: str = "raised an exception") -> None:
        super().__init__(f"detector {detector_name!r} {reason}")
        self.detector_name = detector_name


class _Occupied:
    """Disjoint [start, end) ranges of one text."""

    def __init__(self, ranges: Iterable[tuple[int, int]]) -> None:
        self._ranges = sorted(ranges)
        self._starts = [start for start, _ in self._ranges]

    def claim(self, start: int, end: int) -> bool:
        """Record the range and return True, or return False if it overlaps a recorded one."""
        index = bisect_left(self._starts, end)
        if index > 0 and self._ranges[index - 1][1] > start:
            return False
        self._ranges.insert(index, (start, end))
        self._starts.insert(index, start)
        return True

    def holds(self, start: int, end: int) -> bool:
        """Whether one recorded range covers the range."""
        index = bisect_right(self._starts, start)
        return index > 0 and self._ranges[index - 1][1] >= end


# No text is stored under a key.
_NO_KEYS: Final[abc.Mapping[int, str]] = types.MappingProxyType({})


class Pseudonymizer:
    """Replaces detected values with numbered placeholders, consistently across one batch.

    Deterministic: numbering depends only on the content and order of the texts. Fails
    closed: if any detector fails, `pseudonymize` raises DetectionError and returns nothing.
    With `person_tokens`, the shorter forms of a detected person's name become variants of
    that person, and with `org_tokens` those of a detected organisation's name become variants
    of that organisation (architecture §4.3).

    `contextual` detectors need the text around a value: they run after `detectors`, and never
    on the texts whose indexes are given as `labels`. A span of theirs whose key is a role word
    (`ROLE_WORDS`), or one of the batch's `tool_names` written with an underscore, is dropped,
    like an allow-listed one. Everything after detection treats every text alike, so a value
    detected in one text is replaced in a label too (architecture §4.1). The batch's
    `identifiers` are never lower-case forms of a name: a name word whose key is one is replaced
    only where it starts with an upper-case letter, as a common word is. A URL absorbs the spans
    that overlap it, of any detector; a secret, an email or an IBAN absorbs a span of a higher
    layer that cuts it, and a secret or an email also a span of its layer of another type that
    cuts it or that it cuts; an absorbed span of a higher layer (a literal a URL absorbs
    excepted) or a value of the rules of another type, a secret of the rules that a group longer
    than it absorbs or that the resolution leaves out, an absorbed span the resolution would have
    replaced otherwise, and a span inside a secret that wins over it, stays an entity without an
    occurrence; and rule spans of
    numbers that overlap become one span, before overlaps are resolved (architecture §3.3). Every
    text is read as written and with its JSON escapes, percent escapes and HTML character
    references decoded; a value found in either form is replaced in the text as written and gets
    the decoded surface, a URL excepted (architecture §4.6). A batch that holds a backslash before
    punctuation or a space is read twice, as it is and without them, and every value of either
    reading is replaced (architecture §4.7). So is one where a value cuts another, which is read
    again with the two joined into one value, and a value known from another text that an
    occurrence cuts is joined with it (architecture §4.8). A text stored under a key is also
    read with that key by the detectors that implement `KeyedDetector` (architecture §4.1).
    """

    def __init__(
        self,
        detectors: Sequence[Detector],
        *,
        allow_list: Iterable[str] = (),
        propagate: bool = True,
        min_propagation_length: int = 3,
        person_tokens: bool = False,
        org_tokens: bool = False,
        contextual: Sequence[Detector] = (),
    ) -> None:
        if min_propagation_length < 1:
            raise ValueError("min_propagation_length must be at least 1")
        self._detectors: tuple[Detector, ...] = (LiteralDetector(), *detectors)
        self._contextual: tuple[Detector, ...] = tuple(contextual)
        terms = tuple(allow_list)
        self._allow_keys = frozenset(normalize_key(term) for term in terms) - {""}
        # For the reading without backslashes, which also reads the entries without them.
        self._plain_allow_keys = self._allow_keys | (
            frozenset(normalize_key(_without_backslashes(term)) for term in terms) - {""}
        )
        self._propagate = propagate
        self._min_propagation_length = min_propagation_length
        self._person_tokens = person_tokens
        self._org_tokens = org_tokens

    @property
    def detectors(self) -> tuple[Detector, ...]:
        """The detectors in the order they run: the literal detector, then the others, then
        the contextual ones."""
        return (*self._detectors, *self._contextual)

    def analyze(
        self,
        texts: Sequence[str],
        *,
        labels: Collection[int] = (),
        identifiers: Collection[str] = (),
        tool_names: Collection[str] = (),
        keys: abc.Mapping[int, str] = _NO_KEYS,
    ) -> list[list[Span]]:
        """The spans `pseudonymize` replaces in each text, sorted by start, without replacing.

        Detected spans keep their detector's score, source and priority but carry the type of
        the entity they are replaced as (that of its first occurrence); propagated spans have
        source "propagation". Takes the same keywords and fails closed like `pseudonymize`.
        """
        analysis = self._analyze(tuple(texts), labels, identifiers, tool_names, keys)
        return [[span for span, _ in found] for found in analysis[1]]

    def pseudonymize(
        self,
        texts: Sequence[str],
        *,
        labels: Collection[int] = (),
        identifiers: Collection[str] = (),
        tool_names: Collection[str] = (),
        keys: abc.Mapping[int, str] = _NO_KEYS,
    ) -> PseudonymizedBatch:
        """Pseudonymise all texts of one request as a batch (architecture §4.3).

        Contextual detectors do not run on the texts whose indexes are in `labels`; an index
        outside the texts raises ValueError. `identifiers` and `tool_names` are the names the
        request forwards unchanged (architecture §6); with none, the output is as without them.
        `keys` gives, by index, the key a text is stored under: detectors that implement
        `KeyedDetector` read it on both forms of that text; an index outside the texts raises
        ValueError; with none, the output is as without them.
        """
        batch = tuple(texts)
        mapping, occurrences, seconds = self._analyze(batch, labels, identifiers, tool_names, keys)
        counts = Counter(
            (span.entity_type, span.source) for found in occurrences for span, _ in found
        )
        return PseudonymizedBatch(
            tuple(_replace(text, found) for text, found in zip(batch, occurrences, strict=True)),
            mapping,
            BatchStats(dict(counts), seconds),
        )

    def _analyze(
        self,
        batch: tuple[str, ...],
        labels: Collection[int],
        identifiers: Collection[str],
        tool_names: Collection[str],
        keys: abc.Mapping[int, str],
    ) -> tuple[Mapping, list[list[_Occurrence]], dict[str, float]]:
        """Detect, assign placeholders and propagate: everything but the replacement.

        Returns the mapping, each text's occurrences sorted by start, and detector timings.
        `analyze` and `pseudonymize` are both views of this one result, so they cannot drift.
        """
        label_indexes = frozenset(labels)
        if not all(0 <= index < len(batch) for index in label_indexes):
            raise ValueError("labels must be indexes of the texts")
        if not all(0 <= index < len(batch) for index in keys):
            raise ValueError("keys must be indexes of the texts")
        seconds = dict.fromkeys((detector.name for detector in self.detectors), 0.0)
        # The keys a contextual detector never reports on its own.
        dropped = ROLE_WORDS | {normalize_key(name) for name in tool_names if "_" in name}
        # Also without the `_` at its edges, which bound a word: `max_` holds `max` (slice 49).
        identifier_keys = frozenset(
            normalize_key(form) for name in identifiers for form in (name, name.strip("_"))
        ) - {""}

        def read(
            texts: tuple[str, ...],
            text_keys: abc.Mapping[int, str],
            allow_keys: frozenset[str],
            known: abc.Mapping[int, _Detection],
        ) -> tuple[list[_Detection], list[_Reading]]:
            """What is detected in the texts, `known` in those already read, and the readings:
            the texts as the overlaps are resolved and, when that cuts a value, again with the
            values it cuts joined."""
            # The decoded form of each text that holds escapes or encodings, None for the others,
            # which are processed exactly as before (architecture §4.6).
            forms = [_decoded_or_none(text) for text in texts]
            detections = [
                known[index]
                if index in known
                else self._detect(
                    text,
                    forms[index],
                    self._detectors if index in label_indexes else self.detectors,
                    seconds,
                    dropped,
                    allow_keys,
                    text_keys.get(index),
                )
                for index, text in enumerate(texts)
            ]
            versions = [[found.resolved for found in detections]]
            if any(found.joined is not None for found in detections):
                versions.append([found.joined or found.resolved for found in detections])
            return detections, [
                self._read(texts, forms, detected, allow_keys, identifier_keys)
                for detected in versions
            ]

        detections, (reading, *joined) = read(batch, keys, self._allow_keys, {})
        forms = [_unescaped_or_none(text) for text in batch]
        plain_keys = {index: _without_backslashes(key) for index, key in keys.items()}
        plain_joined: list[_Reading] = []
        if any(forms) or plain_keys != dict(keys):
            # The batch as it would be without its backslashes (architecture §4.7). A text that is
            # the same there keeps what was detected in it.
            _, (plain, *plain_joined) = read(
                tuple(
                    text if form is None else form.text
                    for text, form in zip(batch, forms, strict=True)
                ),
                plain_keys,
                self._plain_allow_keys,
                {
                    index: detection
                    for index, detection in enumerate(detections)
                    if forms[index] is None and plain_keys.get(index) == keys.get(index)
                },
            )
            reading = _unite(batch, forms, [reading], [plain])
            if self._propagate:
                self._search_again(reading.mapping, batch, reading.occurrences)
        # That is the result when no value cuts another. What follows only adds to it (§4.8).
        changed = bool(joined or plain_joined)
        if changed:
            reading = _unite(batch, forms, [reading, *joined], plain_joined, linked=True)
        if self._propagate:
            changed = _join_known(reading, batch, self._min_propagation_length) or changed
            if changed:
                self._search_again(reading.mapping, batch, reading.occurrences, joined=True)
        if changed:
            reading = _in_order(reading)
        return reading.mapping, reading.occurrences, seconds

    def _read(
        self,
        batch: tuple[str, ...],
        decoded: Sequence[Decoded | None],
        detected: Sequence[_Detected],
        allow_keys: frozenset[str],
        identifier_keys: frozenset[str],
    ) -> _Reading:
        """Steps 2 and 3 on one reading of the batch, with what step 1 gave for each text."""
        escaped = [form is not None for form in decoded]
        resolved = [found.spans for found in detected]
        # Name linking and propagation search the decoded form with the detected values masked,
        # as the provider reads the text once they are replaced: a value glued to one of them in
        # the decoded form (`Alice&#65;lice`) is then found too (architecture §4.6), and so is one
        # that a `_` joins to it (`12345678Z_Alice`), which is no word of an identifier once the
        # other is replaced (slice 49).
        forms = [
            None if form is None and not _beside_underscore(text, spans) else _masked(text, spans)
            for text, form, spans in zip(batch, decoded, resolved, strict=True)
        ]
        mapping = Mapping()
        linker = (
            _NameLinker(
                mapping,
                batch,
                forms,
                resolved,
                allow_keys,
                self._min_propagation_length,
                identifier_keys,
                persons=self._person_tokens,
                orgs=self._org_tokens,
            )
            if self._person_tokens or self._org_tokens
            else None
        )
        occurrences: list[list[_Occurrence]] = []
        created: list[tuple[Entity, ...]] = []
        for index, (text, step) in enumerate(zip(batch, detected, strict=True)):
            found = []
            known_entities = len(mapping)
            # By start, so that numbering follows the text; an absorbed span is an entity that is
            # audited and propagated, but is replaced only as part of the value around it.
            walk = sorted(
                [(span, True) for span in step.spans] + [(span, False) for span in step.inside],
                key=lambda item: (item[0].start, not item[1]),
            )
            for span, occurs in walk:
                surface = _surface(text, span)
                entity = (
                    _assign(mapping, span, surface)
                    if linker is None or span in step.built
                    else linker.assign(span, surface)
                )
                if occurs:
                    found.append(
                        (dataclasses.replace(span, entity_type=entity.entity_type), entity)
                    )
            occurrences.append(found)
            if linker is not None and self._propagate:
                linker.find_words(index)
            created.append(mapping.entities()[known_entities:])
        if self._propagate:
            self._propagate_entities(mapping, batch, forms, escaped, occurrences)
        for found in occurrences:
            found.sort(key=lambda occurrence: occurrence[0].start)
        return _Reading(mapping, created, occurrences)

    def _detect(
        self,
        text: str,
        decoded: Decoded | None,
        detectors: tuple[Detector, ...],
        seconds: dict[str, float],
        dropped: frozenset[str],
        allow_keys: frozenset[str],
        key: str | None,
    ) -> _Detection:
        """Step 1 on both forms of a text (architecture §4.6), in its own coordinates: the
        resolved spans, and the spans of a higher layer that a secret, an email or an IBAN
        absorbed, which become entities without an occurrence (§3.3); and both again with the
        values that the resolution cuts joined with what cuts them, when there is any."""
        found = self._run(text, detectors, seconds, key)
        if decoded is not None:
            moved = [
                (dataclasses.replace(span, start=start, end=end), contextual)
                for span, contextual in self._run(decoded.text, detectors, seconds, key)
                for start, end in (decoded.original(span.start, span.end),)
            ]
            # A span of the text as written that cuts an escape sequence, overlapped by a span
            # of the decoded form, read the escape as characters (`nana@` for `\nana@`); one that
            # starts or ends at a removed invisible character read a boundary nobody sees.
            found = [
                (span, contextual)
                for span, contextual in found
                if not (
                    _misread(decoded, span) and any(_overlap(span, other) for other, _ in moved)
                )
            ] + moved
        kept = (
            span
            for span, contextual in found
            if not (contextual and normalize_key(_surface(text, span)) in dropped)
            and _keep(span, text, allow_keys)
        )
        detected = list(kept)
        # A placeholder already in the text is a literal: no value that holds it is kept as an
        # entity below (slice 44), or the audit would find it as the placeholder it is.
        literals = _literal_bounds(detected)

        def free(span: Span) -> bool:
            return not literals.overlaps(span.start, span.end)

        def secret(span: Span) -> bool:
            return _rule_secret(span) and free(span)

        absorbed = absorb_overlaps(detected, URL)
        # The values a URL absorbs stay entities, so that they are replaced where they are written
        # again and audited (slice 44); a literal is part of the URL's surface (`free` leaves it
        # out, with every value that holds one), and an ML span loses to the URL anyway.
        inside: list[Span] = [
            span
            for span in _removed(detected, absorbed)
            if free(span) and (span.priority > PRIORITY_RULE or _other_rule_value(span, URL))
        ]
        # A value that holds words, cut by a span of a higher layer (a dictionary term), would be
        # sent but that span: it absorbs the span, which stays an entity (slice 37). A secret of
        # the rules is found by its context (its place in a URL, its name or its key), which a
        # text that writes it again may lack: when a longer group absorbs it, it stays an entity
        # too (slice 44).
        for kind in (SECRET, EMAIL, IBAN):
            after = absorb_overlaps(absorbed, kind, only_when_cut=True)
            inside.extend(
                span
                for span in _removed(absorbed, after)
                if span.priority > PRIORITY_RULE or _other_rule_value(span, kind) or secret(span)
            )
            absorbed = after
        # An email or a secret also absorbs a value of its layer of another type that cuts it or
        # that it cuts, which would otherwise be sent in part. A value of the rules so absorbed,
        # and every span the resolution would have replaced without these passes, stay entities
        # (slice 38).
        glued = absorbed
        removed: list[Span] = []
        for kind in (SECRET, EMAIL):
            after = absorb_overlaps(glued, kind, only_when_cut=True, same_layer=True)
            gone = _removed(glued, after)
            removed.extend(gone)
            inside.extend(span for span in gone if _other_rule_value(span, kind) or secret(span))
            glued = after
        if removed:
            inside.extend(_replaced_inside(absorbed, glued, removed, set(inside)))
        # Two secrets of the rules that overlap, a value found by its name and a URL password in
        # it, become one, or the part of the one that loses would be sent (slice 43).
        merged = merge_overlaps(merge_overlaps(glued, _rule_number), _rule_secret)
        resolved = resolve_overlaps(merged)
        # A secret that covers other values wins over them, which would then be neither
        # propagated nor audited: they stay entities (slice 43).
        inside.extend(_inside_secrets(glued, resolved, set(inside)))
        # A secret of the rules is found by its context, which a text that writes it again may
        # lack: one that the resolution leaves out, inside an address that wins over it for
        # instance, stays an entity too (slice 44).
        excluded = set(resolved) | set(inside)
        inside.extend(span for span in glued if secret(span) and span not in excluded)
        inside.sort(key=lambda span: (span.start, span.end))
        # A value that the resolution leaves out would be sent but for what the others cover, and
        # so would one that crosses a value of its own detector: it and what cuts it become one
        # value, and each of them stays an entity (slice 50).
        crossing = [
            span
            for span in self._run_crossing(text, decoded, detectors, seconds)
            if _keep(span, text, allow_keys)
        ]
        found_whole = [*merged, *crossing]
        joined, parts = join_cut(found_whole, resolved, _sends(text, decoded, resolved))
        if joined == resolved:
            return _Detection(_Detected(resolved, inside), None)
        known = set(inside)
        members = [*inside, *(span for span in parts if free(span) and span not in known)]
        members.sort(key=lambda span: (span.start, span.end))
        # The words of a value that no detector gave name nobody: `Ana Vidal 4, Madrid`, from a
        # person and an address, is no person called Madrid.
        built = frozenset(joined).difference(found_whole)
        return _Detection(_Detected(resolved, inside), _Detected(joined, members, built))

    def _run_crossing(
        self,
        text: str,
        decoded: Decoded | None,
        detectors: tuple[Detector, ...],
        seconds: dict[str, float],
    ) -> list[Span]:
        """The spans that cross those of their own detector, in both forms of a text, but those of
        the text as written that cut an escape (see `_misread`)."""
        spans: list[Span] = []
        for detector in detectors:
            if not isinstance(detector, CrossingDetector):
                continue
            find = functools.partial(detector.detect_crossing, text)
            found = _found_by(detector, find, text, seconds)
            if decoded is not None:
                find = functools.partial(detector.detect_crossing, decoded.text)
                moved = _found_by(detector, find, decoded.text, seconds)
                found = [span for span in found if not _misread(decoded, span)]
                found += [_moved(span, decoded) for span in moved]
            spans += found
        return spans

    def _run(
        self,
        text: str,
        detectors: tuple[Detector, ...],
        seconds: dict[str, float],
        key: str | None,
    ) -> list[tuple[Span, bool]]:
        """Every detector's spans on one form of a text, each with whether its detector is
        contextual."""
        spans: list[tuple[Span, bool]] = []
        for detector in detectors:
            find = functools.partial(detector.detect, text)
            if key is not None and isinstance(detector, KeyedDetector):
                find = functools.partial(detector.detect_keyed, text, key)
            found = _found_by(detector, find, text, seconds)
            contextual = detector in self._contextual
            spans.extend((span, contextual) for span in found)
        return spans

    def _propagate_entities(
        self,
        mapping: Mapping,
        texts: tuple[str, ...],
        forms: Sequence[Decoded | None],
        escaped: Sequence[bool],
        occurrences: list[list[_Occurrence]],
    ) -> None:
        entities = sorted(
            (
                entity
                for entity in mapping.entities()
                if entity.entity_type != LITERAL and len(entity.key) >= self._min_propagation_length
            ),
            key=lambda entity: -len(entity.surface),
        )
        occupied = [_Occupied((span.start, span.end) for span, _ in found) for found in occurrences]
        patterns = [(entity, build_term_pattern(entity.surface)) for entity in entities]
        for entity, pattern in patterns:
            for text, decoded, taken, found in zip(
                texts, forms, occupied, occurrences, strict=True
            ):
                if decoded is None:  # the common case, kept as cheap as before §4.6
                    for match in pattern.finditer(text):
                        _propagate(entity, match.start(), match.end(), match.group(), taken, found)
                else:
                    _propagate_decoded(entity, pattern, text, decoded, taken, found)
        # A propagated occurrence ends at a boundary of the text as written; read decoded, a
        # value glued to it is readable once it is replaced (`bob%41lice`), so search the decoded
        # form again with every occurrence masked until a pass finds nothing new. So is one that a
        # `_` joins to a replaced value, in any text, but in a bounded number of passes: each finds
        # only the last value of a chain, and the audit refuses what a longer one leaves (slice 49).
        for index, (text, taken, found) in enumerate(
            zip(texts, occupied, occurrences, strict=True)
        ):
            if not escaped[index] and not _beside_underscore(text, [span for span, _ in found]):
                continue
            for _ in itertools.count() if escaped[index] else range(_UNDERSCORE_PASSES):
                count = len(found)
                masked = _masked(text, [span for span, _ in found])
                for entity, pattern in patterns:
                    _propagate_decoded(entity, pattern, text, masked, taken, found)
                if len(found) == count:
                    break

    def _search_again(
        self,
        mapping: Mapping,
        texts: tuple[str, ...],
        occurrences: list[list[_Occurrence]],
        *,
        joined: bool = False,
    ) -> None:
        """Search the forms of each text that has any for every entity of both readings, with
        the occurrences blanked, until a pass finds nothing new: an entity of one reading may be
        written where only the other reads it. With `joined`, search a text beside a `_` too, in a
        bounded number of passes: a value joined to another bounds what a `_` glues to it."""
        patterns = [
            (entity, build_term_pattern(entity.surface))
            for entity in sorted(mapping.entities(), key=lambda entity: -len(entity.surface))
            if entity.entity_type != LITERAL and len(entity.key) >= self._min_propagation_length
        ]
        for text, found in zip(texts, occurrences, strict=True):
            escaped = any(form.changed for form in decodings(text))
            if not escaped and not (
                joined and _beside_underscore(text, [span for span, _ in found])
            ):
                continue
            taken = _Occupied((span.start, span.end) for span, _ in found)
            for _ in itertools.count() if escaped else range(_UNDERSCORE_PASSES):
                count = len(found)
                blanked = _blanked(text, [span for span, _ in found])
                for form in (Decoded(blanked), *decodings(blanked)):  # as the audit reads it
                    for entity, pattern in patterns:
                        for match in pattern.finditer(form.text):
                            start, end = form.original(match.start(), match.end())
                            _propagate(entity, start, end, match.group(), taken, found)
                if len(found) == count:
                    break
            found.sort(key=lambda occurrence: occurrence[0].start)


def _found_by(
    detector: Detector,
    find: abc.Callable[[], Iterable[Span]],
    text: str,
    seconds: dict[str, float],
) -> list[Span]:
    """What `find`, a call of a detector on a text, gives, with the time it took added to
    `seconds`; DetectionError when it fails or gives a span outside the text."""
    started = time.perf_counter()
    try:
        found = list(find())
    except Exception as exc:
        raise DetectionError(detector.name) from exc
    finally:
        seconds[detector.name] += time.perf_counter() - started
    if not all(isinstance(span, Span) and span.end <= len(text) for span in found):
        raise DetectionError(detector.name, "returned a span outside the text")
    return found


class _Copies:
    """The entities of one reading of a batch in the mapping of both readings."""

    def __init__(
        self,
        mapping: Mapping,
        reading: _Reading,
        written: Mapping,
        any_case: Collection[str],
        *,
        linked: bool = False,
    ) -> None:
        self._mapping = mapping
        self._reading = reading
        self._written = written  # the mapping of the batch as it is
        self._any_case = any_case  # the keys that a reading searches in lower case too
        self._families: dict[_Family, Entity] = {}
        self._by_key: dict[str, Entity] = {}
        # With `linked`, the entities of each family in the reading: one that the mapping already
        # has gives its number to the others.
        self._members: dict[_Family, list[Entity]] = {}
        for entity in reading.mapping.entities() if linked else ():
            self._members.setdefault(_family(entity), []).append(entity)

    def _spellings(self, index: int, text: str, form: Decoded | None) -> list[tuple[Entity, str]]:
        """The entity of each value detected in a form of a text, and how the text writes it,
        without backslashes. Its key may be another than the entity's: a URL keeps its percent
        escapes, and a + read as a space stays one (architecture §4.6)."""
        if form is None:
            return []
        return [
            (entity, self._spelling(text, _moved(occurrence, form)))
            for occurrence, entity in self._reading.occurrences[index]
            if occurrence.source != _PROPAGATION_SOURCE and entity.entity_type != LITERAL
        ]

    def _spelling(self, text: str, span: Span) -> str:
        return _plain(text[span.start : span.end], url=span.entity_type == URL)

    def values(self, index: int, text: str, form: Decoded | None) -> set[str]:
        """The keys of the values that the reading found in a text, however it writes them."""
        created = {entity.key for entity in self._reading.created[index]}
        return created | {normalize_key(s) for _, s in self._spellings(index, text, form)}

    def add(self, index: int, text: str, form: Decoded | None, values: Collection[str]) -> None:
        """Copy the entities that the walk of a text created, in order, with their families.

        One written with backslashes becomes two when the reading without them has the value too,
        `values`: the value without them, which its occurrences get and restore, and the value as
        written, which is only searched for. A placeholder is the one the text writes, whatever way
        the reading reads it, and a value that the text writes in another way than its entity is an
        entity of its own."""
        if form is not None:
            for span, _ in self._reading.occurrences[index]:
                if span.entity_type == LITERAL:
                    self._placeholder(text, _moved(span, form))
        spellings = self._spellings(index, text, form)
        first: dict[str, str] = {}
        for entity, spelling in spellings:
            if normalize_key(spelling) == entity.key:
                first.setdefault(entity.key, spelling)
        for entity in self._reading.created[index]:
            if entity.entity_type == LITERAL:
                if form is None:
                    self._mapping.assign(LITERAL, entity.surface, key=entity.key)
                continue
            family = _family(entity)
            root = self._families.get(family) or self._known_member(family)
            if root is not None and root.entity_type != entity.entity_type:
                root = None  # its key is an entity of another type in the other reading
            surface = first.get(entity.key, entity.surface)
            plain = _plain(surface, url=entity.entity_type == URL)
            copy = self._assign(entity, plain if normalize_key(plain) in values else surface, root)
            self._families.setdefault(family, copy)
            self._by_key[entity.key] = copy
            self._assign(entity, entity.surface, None)
        for entity, spelling in spellings:
            self._assign(entity, spelling, None)

    def _comes_later(self, entity: Entity) -> bool:
        """Whether an entity of the reading has not been added yet: a union builds some values with
        a text after the one where they stand."""
        return entity.entity_type != LITERAL and entity.key not in self._by_key

    def _known_member(self, family: _Family) -> Entity | None:
        known = (self._mapping.get(member.key) for member in self._members.get(family, ()))
        return next((entity for entity in known if entity is not None), None)

    def _assign(self, entity: Entity, surface: str, variant_of: Entity | None) -> Entity:
        key = normalize_key(surface)
        capitalised = entity.capitalised and key not in self._any_case
        written = self._written.get(key)
        # A word searched only capitalised is searched by its surface: where the two spellings
        # differ in more than their case, it must be the one of the text as written.
        if (
            capitalised
            and written is not None
            and not build_term_pattern(surface).fullmatch(written.surface)
        ):
            surface = written.surface
        return self._mapping.assign(
            entity.entity_type, surface, variant_of=variant_of, capitalised=capitalised
        )

    def _placeholder(self, text: str, span: Span) -> Entity:
        return _assign(self._mapping, span, text[span.start : span.end])

    def occurrences(
        self, index: int, text: str, form: Decoded | None, *, detected: bool
    ) -> list[_Occurrence]:
        """The occurrences of a text in its own coordinates, with their entities in the mapping;
        with `detected`, only those that propagation did not add."""
        found = []
        for occurrence, entity in self._reading.occurrences[index]:
            propagated = occurrence.source == _PROPAGATION_SOURCE
            if detected and (propagated or self._comes_later(entity)):
                continue
            span = occurrence if form is None else _moved(occurrence, form)
            copy: Entity | None = None
            if span.entity_type == LITERAL:
                copy = self._placeholder(text, span)
            elif form is not None and not propagated:  # which restores as its entity
                copy = self._mapping.get(normalize_key(self._spelling(text, span)))
            if copy is None:
                copy = self._by_key[entity.key]
            found.append((dataclasses.replace(span, entity_type=copy.entity_type), copy))
        return found


def _unite(
    texts: tuple[str, ...],
    forms: Sequence[Decoded | None],
    written: Sequence[_Reading],
    plain: Sequence[_Reading],
    *,
    linked: bool = False,
) -> _Reading:
    """One reading for several of a batch: `written`, of the batch as it is, and `plain`, without
    the backslashes before its punctuation and spaces. Every value of any is an entity of the
    mapping, and every range that any replaces is replaced (architecture §4.7, §4.8). Entities are
    numbered text by text, those of the first reading first, so that a text added at the end
    changes no number; the values built after that come last. With `linked`, a name that a reading
    after the first links to one that the mapping has gets the number of that one."""
    mapping = Mapping()
    any_case = {
        entity.key
        for reading in (*written, *plain)
        for entity in reading.mapping.entities()
        if not entity.capitalised
    }

    copies = [
        _Copies(mapping, reading, written[0].mapping, any_case, linked=linked and order > 0)
        for order, reading in enumerate((*written, *plain))
    ]
    as_written, unescaped = copies[: len(written)], copies[len(written) :]

    def every(index: int, *, detected: bool) -> list[_Occurrence]:
        text = texts[index]
        found: list[_Occurrence] = []
        taken = []
        for copy in as_written:
            occurrences = copy.occurrences(index, text, None, detected=detected)
            taken.append(_Bounds([span for span, _ in occurrences]))
            found += occurrences
        # A placeholder that only a reading without backslashes gives never takes a value.
        return found + [
            (span, entity)
            for copy in unescaped
            for span, entity in copy.occurrences(index, text, forms[index], detected=detected)
            if span.entity_type != LITERAL
            or not any(bounds.overlaps(span.start, span.end) for bounds in taken)
        ]

    created: list[tuple[Entity, ...]] = []
    values: set[str] = set()  # of the readings without backslashes, up to each text
    for index, (text, form) in enumerate(zip(texts, forms, strict=True)):
        known = len(mapping)
        for copy in unescaped:
            values |= copy.values(index, text, form)
        for copy in as_written:
            copy.add(index, text, None, values)
        for copy in unescaped:
            copy.add(index, text, form, values)
        # Numbers the values that the union builds with their text.
        _joined(mapping, text, every(index, detected=True))
        created.append(mapping.entities()[known:])
    union = _Reading(mapping, created, [])
    _join_all(union, texts, [every(index, detected=False) for index in range(len(texts))])
    return union


def _join_all(
    reading: _Reading, texts: tuple[str, ...], every: Sequence[list[_Occurrence]]
) -> None:
    """Make the occurrences of each text those given for it, joined where they overlap. A value
    that this builds comes from the last text that gives one of its parts, or its own; over all
    the texts where it stands, from the first such."""
    births = {entity.key: at for at, given in enumerate(reading.created) for entity in given}
    known = len(reading.mapping)
    built: dict[str, int] = {}
    reading.occurrences[:] = [
        _joined(reading.mapping, text, found) for text, found in zip(texts, every, strict=True)
    ]
    new = {entity.key: entity for entity in reading.mapping.entities()[known:]}
    for index, found in enumerate(reading.occurrences):
        for span, entity in found:
            if entity.key in new:
                parts = (births.get(e.key, 0) for part, e in every[index] if _overlap(part, span))
                birth = max(index, *parts)
                built[entity.key] = min(birth, built.get(entity.key, birth))
    for key, birth in built.items():
        reading.created[birth] += (new[key],)


def _in_order(reading: _Reading) -> _Reading:
    """The reading with its entities numbered in the order of the texts that give them, so that a
    value built after the walk changes no number when a text is added at the end."""
    mapping = Mapping()
    families: dict[_Family, Entity] = {}
    copies: dict[str, Entity] = {}
    for entity in itertools.chain.from_iterable(reading.created):
        family = _family(entity)
        copies[entity.key] = mapping.assign(
            entity.entity_type,
            entity.surface,
            key=entity.key,
            variant_of=families.get(family),
            capitalised=entity.capitalised,
        )
        families.setdefault(family, copies[entity.key])
    occurrences = [
        [(span, copies[entity.key]) for span, entity in found] for found in reading.occurrences
    ]
    return _Reading(mapping, reading.created, occurrences)


def _join_known(reading: _Reading, texts: tuple[str, ...], min_length: int) -> bool:
    """Join each match of a known value that would be sent in part with the occurrences that cut
    it, into one value over them all (architecture §4.8). Returns whether there was any."""
    known = [
        (entity, _words(folded(visible(entity.surface))))
        for entity in reading.mapping.entities()
        if entity.entity_type != LITERAL and len(entity.key) >= min_length
    ]
    by_word: dict[str, list[int]] = {}
    for order, (_, words) in enumerate(known):
        for word in words:
            by_word.setdefault(word, []).append(order)
    patterns: dict[str, re.Pattern[str]] = {}
    every = []
    for text, found in zip(texts, reading.occurrences, strict=True):
        views = (Decoded(text), *(form for form in decodings(text) if form.changed))
        # A value is sent in part only where the text holds all its words, and one of them is not
        # replaced whole.
        present, left = _words_of(views, [span for span, _ in found]) if found else (set(), set())
        orders = {order for word in left for order in by_word.get(word, ())}
        held = [known[order][0] for order in sorted(orders) if known[order][1] <= present]
        for entity in held:
            if entity.key not in patterns:
                patterns[entity.key] = build_term_pattern(entity.surface)
        searched = [(entity, patterns[entity.key]) for entity in held]
        every.append([*found, *_cut_matches(searched, text, views, found)])
    if every == reading.occurrences:
        return False
    _join_all(reading, texts, every)
    return True


def _words(text: str) -> set[str]:
    """The runs of letters and digits of a text, as a search that ignores case compares them."""
    return {run.translate(_DOTTED_I).casefold() for run in _WORD.findall(text)}


def _words_of(views: Sequence[Decoded], replaced: Sequence[Span]) -> tuple[set[str], set[str]]:
    """The words of the forms of a text, and those that no replaced span covers whole."""
    taken = _Occupied((span.start, span.end) for span in replaced)
    runs = [(view, run) for view in views for run in _WORD.finditer(view.text)]
    left = [
        run.group() for view, run in runs if not taken.holds(*view.original(run.start(), run.end()))
    ]
    return _words(" ".join(run.group() for _, run in runs)), _words(" ".join(left))


def _cut_matches(
    patterns: Sequence[tuple[Entity, re.Pattern[str]]],
    text: str,
    views: Sequence[Decoded],
    found: Sequence[_Occurrence],
) -> list[_Occurrence]:
    """The matches of the entities in the forms of a text that would be sent in part when only the
    occurrences found are replaced. One that cuts an escape read it as characters: it is none."""
    if not patterns:
        return []
    decoded = _decoded_or_none(text)
    sends = _sends(text, decoded, [span for span, _ in found])
    cut = []
    for entity, pattern in patterns:
        matches = {
            (*view.original(match.start(), match.end()), match.group())
            for view in views
            for match in pattern.finditer(view.text)
        }
        for start, end, surface in sorted(matches):
            occurrence = _propagated(entity, start, end)
            if (
                (starts_upper(surface) or not entity.capitalised)
                and not (decoded and any(map(decoded.inside_escape, (start, end))))
                and sends(occurrence[0])
            ):
                cut.append(occurrence)
    return cut


def _joined(mapping: Mapping, text: str, every: Iterable[_Occurrence]) -> list[_Occurrence]:
    """The occurrences of a text in both readings, sorted by start. Those that overlap become one
    over the range of them all: the one that covers it, or a new value of the type of the first in
    the order of the layers, a placeholder last."""
    groups: list[list[_Occurrence]] = []
    end = 0
    for occurrence in sorted(every, key=lambda occurrence: occurrence[0].start):
        if groups and occurrence[0].start < end:
            groups[-1].append(occurrence)
        else:
            groups.append([occurrence])
        end = max(end, occurrence[0].end)
    joined = []
    for group in groups:
        start, end = group[0][0].start, max(span.end for span, _ in group)
        covering = [found for found in group if (found[0].start, found[0].end) == (start, end)]
        if covering:
            joined.append(covering[0])
            continue
        values = [span for span, _ in group if span.entity_type != LITERAL]
        first_value = max(values, key=lambda span: (span.priority, span.score, -span.start))
        surface = _plain(text[start:end], url=first_value.entity_type == URL)
        entity = mapping.assign(first_value.entity_type, surface)
        span = dataclasses.replace(
            first_value, start=start, end=end, entity_type=entity.entity_type, link=None
        )
        joined.append((span, entity))
    return joined


def _propagate_decoded(
    entity: Entity,
    pattern: re.Pattern[str],
    text: str,
    decoded: Decoded,
    taken: _Occupied,
    found: list[_Occurrence],
) -> None:
    """Step 3 for a text that holds escapes or encodings: every match of the text or of its
    decoded form, with its decoded surface."""
    for start, end in _matches(pattern, text, decoded):
        _propagate(entity, start, end, _decoded_surface(text, start, end), taken, found)


def _propagate(
    entity: Entity,
    start: int,
    end: int,
    surface: str,
    taken: _Occupied,
    found: list[_Occurrence],
) -> None:
    """Step 3 for one match: claim its range for the entity unless the entity is capitalised
    and the decoded surface is not, or the range overlaps a claimed one."""
    if entity.capitalised and not starts_upper(surface):
        return
    if taken.claim(start, end):
        found.append(_propagated(entity, start, end))


def _propagated(entity: Entity, start: int, end: int) -> _Occurrence:
    """An occurrence of an entity that propagation found."""
    return (
        Span(start, end, entity.entity_type, 1.0, _PROPAGATION_SOURCE, PRIORITY_PROPAGATION),
        entity,
    )


def _rule_number(span: Span) -> bool:
    return span.priority == PRIORITY_RULE and span.entity_type in _RULE_NUMBERS


def _rule_secret(span: Span) -> bool:
    return span.priority == PRIORITY_RULE and span.entity_type == SECRET


def _removed(before: Sequence[Span], after: Sequence[Span]) -> list[Span]:
    """The spans of `before` that an absorption pass left out of `after`."""
    remaining = set(after)
    return [span for span in before if span not in remaining]


def _other_rule_value(span: Span, kind: str) -> bool:
    """Whether a span is a value of the rules of another type than `kind`."""
    return span.priority == PRIORITY_RULE and span.entity_type != kind


def _replaced_inside(
    before: Sequence[Span], after: Sequence[Span], removed: Sequence[Span], kept: Collection[Span]
) -> list[Span]:
    """The spans that the resolution of `before` accepts inside a group that the passes from
    `before` to `after` absorbed, but those in `kept`; `removed` are the spans those passes left
    out. In O(n log n): the absorbed groups do not overlap one another."""
    starts = sorted(span.start for span in removed)
    # A group's span is the one span of `after` that a removed span overlaps, and so starts in.
    groups = sorted(
        (
            span
            for span in after
            if (index := bisect_left(starts, span.end) - 1) >= 0 and starts[index] >= span.start
        ),
        key=lambda span: span.start,
    )
    group_starts = [group.start for group in groups]

    def in_a_group(span: Span) -> bool:
        index = bisect_right(group_starts, span.start) - 1
        return index >= 0 and span.end <= groups[index].end

    return [
        span
        for span in resolve_overlaps(merge_overlaps(before, _rule_number))
        if span not in kept and in_a_group(span)
    ]


def _literal_bounds(spans: Iterable[Span]) -> "_Bounds":
    """The literals among `spans`, merged where they overlap, to tell whether a range overlaps
    one."""
    merged: list[Span] = []
    for span in sorted(
        (span for span in spans if span.entity_type == LITERAL),
        key=lambda span: (span.start, span.end),
    ):
        if merged and span.start < merged[-1].end:
            merged[-1] = dataclasses.replace(merged[-1], end=max(merged[-1].end, span.end))
        else:
            merged.append(span)
    return _Bounds(merged)


def _inside_secrets(
    spans: Sequence[Span], resolved: Sequence[Span], kept: Collection[Span]
) -> list[Span]:
    """The spans inside a secret of `resolved`, other than the secret's own value, that stay
    entities, but those in `kept`: every secret of the rules there, and the other spans that their
    resolution without the secret accepts. In O(n log n): the spans of `resolved` do not overlap
    one another and are sorted."""
    secrets = [span for span in resolved if span.entity_type == SECRET]
    starts = [secret.start for secret in secrets]

    def inside(span: Span) -> bool:
        index = bisect_right(starts, span.start) - 1
        if index < 0:
            return False
        secret = secrets[index]
        return span.end <= secret.end and (span.start, span.end) != (secret.start, secret.end)

    covered = [span for span in spans if span.entity_type != LITERAL and inside(span)]
    # The secrets of the rules that the merge took in stay entities each, even when they overlap:
    # a URL password the value found by its name cuts would otherwise not be one.
    parts = [span for span in covered if _rule_secret(span)]
    others = [span for span in covered if not _rule_secret(span)]
    accepted = parts + resolve_overlaps(merge_overlaps(others, _rule_number))
    return [span for span in accepted if span not in kept]


def _sends(
    text: str, decoded: Decoded | None, replaced: Sequence[Span]
) -> abc.Callable[[Span], bool]:
    """Tells whether a span would be sent in part when only the `replaced` ones are: whether one
    of the letters and digits that a reader of the text sees in it is outside them. `decoded` is
    the decoded form of the text, or None. For a person or an organisation, whole words that name
    nobody do not count."""
    blanked = _blanked(text, replaced)

    def rest(span: Span) -> str:
        if decoded is None:
            return blanked[span.start : span.end]
        # The characters of the decoded form that come whole from the span: a part of an escape
        # (`32;` of `&#32;`) is no letter.
        seen = []
        index = bisect_left(
            range(len(decoded.text)), span.start, key=lambda at: decoded.original(at, at + 1)[0]
        )
        for at in range(index, len(decoded.text)):
            start, end = decoded.original(at, at + 1)
            if end > span.end:
                break
            seen.append(decoded.text[at] if blanked[start:end].strip("\x00") else "\x00")
        return "".join(seen)

    def sends(span: Span) -> bool:
        return any(
            any(char.isalnum() for char in word) and not _names_nobody(word, span.entity_type)
            for word in rest(span).split()
        )

    return sends


def _names_nobody(word: str, entity_type: str) -> bool:
    """Whether a word is a title or a particle of a person, or a legal form or a connector of an
    organisation, by the lists that name linking uses (architecture §4.3)."""
    start, end = unpunctuated(word)
    key = normalize_key(word[start:end])
    if entity_type == PERSON:
        return key.removesuffix(".") in TITLES or key in PARTICLES
    return entity_type == ORG and (key.replace(".", "") in LEGAL_FORMS or key in CONNECTORS)


def _overlap(a: Span, b: Span) -> bool:
    return a.start < b.end and b.start < a.end


def _misread(decoded: Decoded, span: Span) -> bool:
    """Whether a span of the text as written starts or ends inside a decoded sequence, or at
    either end of a removed run of invisible characters (architecture §4.6)."""
    return any(
        decoded.inside_escape(position) or decoded.touches_removed(position)
        for position in (span.start, span.end)
    )


def _decoded_surface(text: str, start: int, end: int) -> str:
    """The decoded form of a range of a text with its invisible characters and its characters
    written in another form kept, so that a value restores as written (architecture §4.6)."""
    return decode(text[start:end], surface=True).text


def _surface(text: str, span: Span) -> str:
    """A span's surface: the decoded form of its range, invisible characters and characters
    written in another form kept; the range as
    written for a `LITERAL`, which restores byte for byte; for a `URL`, its range with JSON
    escapes decoded only, since its percent escapes and character references are part of what it
    means."""
    if span.entity_type == LITERAL:
        return text[span.start : span.end]
    if span.entity_type == URL:
        return decode(text[span.start : span.end], json_only=True).text
    return _decoded_surface(text, span.start, span.end)


def _blanked(text: str, spans: Sequence[Span]) -> str:
    """The text with its spans blanked out."""
    pieces = list(text)
    for span in spans:
        pieces[span.start : span.end] = "\x00" * (span.end - span.start)
    return "".join(pieces)


def _masked(text: str, spans: Sequence[Span]) -> Decoded:
    """The decoded form of a text whose spans are blanked out, in the text's coordinates."""
    return decode(_blanked(text, spans))


def _beside_underscore(text: str, spans: Sequence[Span]) -> bool:
    """Whether a `_` stands right before or after one of the spans."""
    return any(
        text[span.end : span.end + 1] == "_" or (span.start > 0 and text[span.start - 1] == "_")
        for span in spans
    )


def _decoded_or_none(text: str) -> Decoded | None:
    """The decoded form of a text that holds escapes or encodings, or None."""
    decoded = decode(text)
    return decoded if decoded.changed else None


def _unescaped_or_none(text: str) -> Decoded | None:
    """The form of a text without the backslashes before its punctuation and spaces, or None when
    it is its decoded form."""
    form = decodings(text)[-1]
    return form if form.unescaped else None


def _without_backslashes(value: str) -> str:
    """An object key or an allow-list entry as the reading without backslashes reads it."""
    form = _unescaped_or_none(value)
    return value if form is None else form.text


def _plain(value: str, *, url: bool = False) -> str:
    """A value without the backslashes before its punctuation and spaces, decoded as a surface is
    (`_surface`)."""
    return decode(value, json_only=url, surface=True, unescaped=True).text


def _moved(span: Span, form: Decoded) -> Span:
    """A span of a decoded form in the coordinates of its text."""
    start, end = form.original(span.start, span.end)
    return dataclasses.replace(span, start=start, end=end)


def _keep(span: Span, text: str, allow_keys: frozenset[str]) -> bool:
    """Whether a detected span has a key that the allow list does not hold."""
    if span.entity_type == LITERAL:
        return True
    key = normalize_key(_surface(text, span))
    return bool(key) and key not in allow_keys


def _matches(pattern: re.Pattern[str], text: str, decoded: Decoded) -> list[tuple[int, int]]:
    """The ranges of a text where a pattern matches it or its decoded form, in order."""
    found = {match.span() for match in pattern.finditer(text)}
    found.update(
        decoded.original(match.start(), match.end()) for match in pattern.finditer(decoded.text)
    )
    return sorted(found)


def _assign(mapping: Mapping, span: Span, surface: str) -> Entity:
    if span.entity_type == LITERAL:
        return mapping.assign(LITERAL, surface, key=_LITERAL_KEY_PREFIX + surface)
    return mapping.assign(span.entity_type, surface, link=span.link)


def _family(entity: Entity) -> _Family:
    entity_type, number, _ = parse_match(next(TOLERANT.finditer(entity.placeholder)))
    return entity_type, number


class _Bounds:
    """The resolved spans of one text, to tell whether a range overlaps any of them."""

    def __init__(self, spans: Sequence[Span]) -> None:  # sorted by start, disjoint
        self._starts = [span.start for span in spans]
        self._ends = [span.end for span in spans]

    def overlaps(self, start: int, end: int) -> bool:
        index = bisect_left(self._starts, end)
        return index > 0 and self._ends[index - 1] > start


@dataclass(slots=True)
class _Candidate:
    """A name word, name part or bare name nobody detected, pending until it occurs on its own."""

    key: str
    pattern: re.Pattern[str]
    lower: bool  # lower-case eligible: it also occurs on its own where it starts in lower case
    searched: int = 0  # texts before this index have been searched


# The two kinds of candidates of step 2b, in the order they are assigned on a tie.
_PERSON_WORD, _ORG_WORD = 0, 1


def _alone(candidate: _Candidate, surface: str, bounds: _Bounds, start: int, end: int) -> bool:
    """Whether a match of a step 2b candidate occurs on its own: capitalised unless the
    candidate is lower-case eligible, with its key, outside every resolved span."""
    return (
        (candidate.lower or starts_upper(surface))
        and normalize_key(surface) == candidate.key
        and not bounds.overlaps(start, end)
    )


class _NameLinker:
    """Links the shorter forms of a person's or an organisation's name to it, for one batch
    (architecture §4.3, steps 2a and 2b).

    A person is a PERSON entity for which `names.is_person` holds; its forms are the contiguous
    runs of its name tokens and each name part of those tokens. An organisation is any ORG
    entity; its forms are the runs of at least two of its content words and each of its
    distinctive words, and in step 2b also its bare name. Allow-listed words are never forms.
    A word that is a one-word form of a person is never an organisation's (persons first). A
    word whose key is an identifier of the batch is never lower-case eligible.
    """

    def __init__(
        self,
        mapping: Mapping,
        texts: tuple[str, ...],
        forms: Sequence[Decoded | None],
        resolved: Sequence[Sequence[Span]],
        allow_keys: frozenset[str],
        min_length: int,
        identifier_keys: frozenset[str],
        *,
        persons: bool,
        orgs: bool,
    ) -> None:
        self._mapping = mapping
        self._identifier_keys = identifier_keys
        self._texts = texts
        self._decoded = {index: form for index, form in enumerate(forms) if form is not None}
        # The occurrence search of each text: as written, or in both forms when it holds JSON
        # escapes, chosen once so that texts without escapes cost what they did before §4.6.
        self._finders = [
            self._occurrence if form is None else self._decoded_occurrence for form in forms
        ]
        self._bounds = [_Bounds(spans) for spans in resolved]
        self._allow_keys = allow_keys
        self._min_length = min_length
        self._persons = persons
        self._orgs = orgs
        self._first: dict[_Family, Entity] = {}  # in order of assignment
        # Every form of a person (a contiguous run of its name tokens, or one of their name
        # parts as a form of one word) -> the families of such persons.
        self._runs: dict[tuple[str, ...], set[_Family]] = {}
        self._pending: dict[str, _Candidate] = {}
        # Every form of an organisation for step 2a (a run of at least two of its content words,
        # or one of its distinctive words) -> the families of such organisations.
        self._org_runs: dict[tuple[str, ...], set[_Family]] = {}
        # The key of every distinctive word and bare name of an organisation -> its families.
        self._org_names: dict[str, set[_Family]] = {}
        self._org_pending: dict[str, _Candidate] = {}

    def assign(self, span: Span, surface: str) -> Entity:
        """Step 2a: assign a resolved span, as a variant of the one family of persons, or of
        organisations, that have its words as one of their forms, when it is an unlinked PERSON
        or ORG span with a new key."""
        family = None
        if span.link is None and self._mapping.get(normalize_key(surface)) is None:
            families = self._families(span.entity_type, surface)
            if len(families) == 1:
                (family,) = families
        known = len(self._mapping)
        if family is None:
            entity = _assign(self._mapping, span, surface)
        else:
            entity = self._mapping.assign(span.entity_type, surface, variant_of=self._first[family])
        if len(self._mapping) > known:
            self._record(entity)
        return entity

    def find_words(self, index: int) -> None:
        """Step 2b, after the walk of text `index`: assign every pending candidate that occurs on
        its own in texts 0..index. Each candidate searches each text at most once."""
        found: list[tuple[int, int, str, int, str]] = []
        for kind, pending in ((_PERSON_WORD, self._pending), (_ORG_WORD, self._org_pending)):
            for candidate in list(pending.values()):
                if self._mapping.get(candidate.key) is not None:
                    del pending[candidate.key]
                    continue
                for position in range(candidate.searched, index + 1):
                    occurrence = self._finders[position](candidate, position)
                    if occurrence is not None:
                        found.append((position, occurrence[0], candidate.key, kind, occurrence[1]))
                        break
                candidate.searched = index + 1
        for _, _, key, kind, surface in sorted(found):
            if kind == _PERSON_WORD:
                candidate = self._pending.pop(key)
                entity_type, families = PERSON, self._runs.get((key,), set())
            else:
                candidate = self._org_pending.pop(key)
                if (key,) in self._runs:
                    continue  # a person has the word: persons first
                entity_type, families = ORG, self._org_names[key]
            variant_of = self._first[next(iter(families))] if len(families) == 1 else None
            entity = self._mapping.assign(
                entity_type, surface, variant_of=variant_of, capitalised=not candidate.lower
            )
            self._record(entity)

    def _occurrence(self, candidate: _Candidate, position: int) -> tuple[int, str] | None:
        """The start and surface of the first match of the candidate on its own in a text:
        capitalised unless the candidate is lower-case eligible, with the candidate's key, and
        outside every span resolved for the text."""
        bounds = self._bounds[position]
        for match in candidate.pattern.finditer(self._texts[position]):
            if _alone(candidate, match.group(), bounds, match.start(), match.end()):
                return match.start(), match.group()
        return None

    def _decoded_occurrence(self, candidate: _Candidate, position: int) -> tuple[int, str] | None:
        """As `_occurrence`, for a text that holds escapes or encodings: matches of the text and
        of its decoded form, in order of range, with their decoded surfaces (architecture §4.6)."""
        bounds = self._bounds[position]
        text = self._texts[position]
        for start, end in _matches(candidate.pattern, text, self._decoded[position]):
            surface = _decoded_surface(text, start, end)
            if _alone(candidate, surface, bounds, start, end):
                return start, surface
        return None

    def _families(self, entity_type: str, surface: str) -> set[_Family]:
        """The families of the persons, or organisations, that have the words of a PERSON, or
        ORG, surface as one of their forms."""
        if entity_type == PERSON and self._persons:
            return self._runs.get(tuple(key for key, _ in self._words(surface)), set())
        if entity_type == ORG and self._orgs:
            return self._org_runs.get(tuple(word.key for word in self._content(surface)), set())
        return set()

    def _words(self, surface: str) -> tuple[tuple[str, str], ...]:
        return tuple(
            (key, word)
            for key, word in name_words(surface, min_length=self._min_length)
            if key not in self._allow_keys
        )

    def _content(self, surface: str) -> list[OrgWord]:
        """The content words of an ORG surface, without the allow-listed ones."""
        return [
            word
            for word in org_words(surface, min_length=self._min_length)
            if word.content and word.key not in self._allow_keys
        ]

    def _record(self, entity: Entity) -> None:
        """Note a new entity's family and, for a person or an organisation, its forms and
        candidates. The allow list removes forms; it never decides whether an entity is a
        person. A name around a text shaped like a placeholder gives none: its words would be found
        in the placeholders of the request."""
        if TOLERANT.search(entity.surface):
            return
        family = _family(entity)
        self._first.setdefault(family, entity)
        if entity.entity_type == PERSON and self._persons:
            self._record_person(entity, family)
        elif entity.entity_type == ORG and self._orgs:
            self._record_org(entity, family)

    def _record_person(self, entity: Entity, family: _Family) -> None:
        if not is_person(entity.surface, min_length=self._min_length):
            return
        words = self._words(entity.surface)
        keys = tuple(key for key, _ in words)
        for start in range(len(keys)):
            for end in range(start + 1, len(keys) + 1):
                self._runs.setdefault(keys[start:end], set()).add(family)
        parts = [
            (key, part)
            for _, word in words
            for key, part in name_parts(word, min_length=self._min_length)
            if key not in self._allow_keys
        ]
        for key, _ in parts:
            self._runs.setdefault((key,), set()).add(family)
        for key, word in (*words, *parts):
            if key not in self._pending and self._mapping.get(key) is None:
                lower = (
                    key not in COMMON_WORDS
                    and key not in self._identifier_keys
                    and starts_upper(word)
                )
                self._pending[key] = _Candidate(key, build_term_pattern(word), lower)

    def _record_org(self, entity: Entity, family: _Family) -> None:
        content = self._content(entity.surface)
        keys = tuple(word.key for word in content)
        for start in range(len(keys)):
            for end in range(start + 2, len(keys) + 1):
                self._org_runs.setdefault(keys[start:end], set()).add(family)
        # Each distinctive word and the bare name, as written, and whether it is lower-case
        # eligible.
        names = [
            (word.key, word.word, starts_upper(word.word) and word.key not in self._identifier_keys)
            for word in content
            if word.kind is OrgWordKind.DISTINCTIVE
        ]
        for key, _, _ in names:
            self._org_runs.setdefault((key,), set()).add(family)
        bare = bare_name(entity.surface, min_length=self._min_length)
        if bare is not None and normalize_key(bare) not in {entity.key, *self._allow_keys}:
            names.append((normalize_key(bare), bare, False))
        for key, written, lower in names:
            self._org_names.setdefault(key, set()).add(family)
            if (
                key not in self._org_pending
                and self._mapping.get(key) is None
                and (key,) not in self._runs
            ):
                self._org_pending[key] = _Candidate(key, build_term_pattern(written), lower)


def _replace(text: str, occurrences: list[_Occurrence]) -> str:
    pieces: list[str] = []
    position = 0
    for span, entity in occurrences:  # sorted by start
        pieces.append(text[position : span.start])
        pieces.append(entity.placeholder)
        position = span.end
    pieces.append(text[position:])
    return "".join(pieces)


def restore(text: str, mapping: Mapping, *, json_escape: bool = False) -> str:
    """Replace every placeholder of `mapping` in `text` by its canonical surface.

    One left-to-right pass: restored values are not scanned again, and placeholders that are
    not in the mapping, an unknown variant of a known number included, are left exactly as they
    are. With `json_escape`, surfaces are inserted escaped for the inside of a JSON string.
    """

    def replacement(match: re.Match[str]) -> str:
        surface = mapping.lookup(*parse_match(match))
        if surface is None:
            return match.group()
        return json.dumps(surface, ensure_ascii=False)[1:-1] if json_escape else surface

    return TOLERANT.sub(replacement, text)


def count_unresolved(text: str, mapping: Mapping) -> int:
    """Number of TOLERANT matches in `text` that are not in the mapping."""
    return sum(
        1 for match in TOLERANT.finditer(text) if mapping.lookup(*parse_match(match)) is None
    )
