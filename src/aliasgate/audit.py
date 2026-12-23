"""Outbound leak audit (architecture §8): the gateway checks its own work before forwarding."""

import json
import re
import unicodedata
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass
from itertools import chain

from aliasgate.escapes import decodings
from aliasgate.mapping import Entity, Mapping, normalize_key
from aliasgate.terms import TERM_END, TERM_START, build_term_pattern, starts_upper, term_body
from aliasgate.types import LITERAL


@dataclass(frozen=True, slots=True)
class AuditResult:
    """How many entities of the mapping were found in the outbound body, and their types.

    Never which ones: it holds no surface.
    """

    leaked_entities: int
    leaked_types: tuple[str, ...]


def audit_outbound(
    payload: object,
    mapping: Mapping,
    *,
    min_length: int,
    whole_fields: Collection[str] = (),
    readings: Iterable[str] = (),
) -> AuditResult:
    """Search every string value, every key and every number of the outbound JSON payload for
    the entities of the mapping.

    Every string value, every key and every number (as JSON writes it, booleans excepted) is
    searched, wherever it is, so a field or key no dialect processes is caught too, and so is
    each decoded form of one that holds JSON escapes, percent escapes, HTML character references,
    invisible characters or a backslash before punctuation or a space (architecture §4.6).
    `LITERAL` entities and entities whose key is shorter than `min_length` are skipped. An entity is
    found when its whole-term pattern matches (case-insensitive, flexible whitespace, as
    propagation searches), or when its key matches the string after NFKC normalisation and
    case folding, which also catches variants with the same key that the pattern misses, such
    as "STRASSE" for "Straße". A capitalised entity is found only by a match of its pattern
    that starts with an upper-case or title-case letter, as propagation replaces it.

    When the payload is an object, the string value of each top-level field named in
    `whole_fields` is not searched: the field holds an entity only when the `normalize_key` of
    its value equals the entity's key. Its key, and every other value, are searched as above.
    `readings` are other readings of strings the payload holds, searched like them.
    """
    entities = [
        entity
        for entity in mapping.entities()
        if entity.entity_type != LITERAL and len(entity.key) >= min_length
    ]
    if not entities:
        return AuditResult(0, ())
    payload, whole_keys = _split_whole(payload, whole_fields)
    whole = {entity.key for entity in entities} & whole_keys
    strings = [view for value in chain(_strings(payload), readings) for view in _forms(value)]
    folded = [_fold(text) for text in strings]
    # One alternation per side finds whether any entity may occur, in one pass per string.
    # Only when one may is each entity searched on its own, to decide and count. Capitalised
    # entities join the term alternation as a pre-filter, never the key alternation.
    longest_first = sorted(entities, key=lambda entity: -len(entity.surface))
    any_term = _whole_terms((term_body(entity.surface) for entity in longest_first), re.IGNORECASE)
    keyed = [entity for entity in longest_first if not entity.capitalised]
    any_key = _whole_terms(term_body(entity.key) for entity in keyed) if keyed else None
    if (
        not whole
        and not _search(any_term, strings)
        and (any_key is None or not _search(any_key, folded))
    ):
        return AuditResult(0, ())
    leaked = [
        entity for entity in entities if entity.key in whole or _found(entity, strings, folded)
    ]
    return AuditResult(len(leaked), tuple(sorted({entity.entity_type for entity in leaked})))


def _split_whole(payload: object, whole_fields: Collection[str]) -> tuple[object, set[str]]:
    """The payload with the string values of its top-level `whole_fields` taken out (their keys
    stay), and the keys of those values."""
    if not isinstance(payload, dict) or not whole_fields:
        return payload, set()
    names = frozenset(whole_fields)
    kept: dict[object, object] = {}
    keys: set[str] = set()
    for name, value in payload.items():
        if name in names and isinstance(value, str):
            keys.add(normalize_key(value))
            kept[name] = None
        else:
            kept[name] = value
    return kept, keys


def _forms(text: str) -> tuple[str, ...]:
    """A string and its decoded forms that differ from it, without its invisible characters, with
    its characters written in another form read as ASCII, and with and without its backslashes
    before punctuation or a space (architecture §4.6)."""
    return (text, *(decoded.text for decoded in decodings(text) if decoded.changed))


def _found(entity: Entity, strings: list[str], folded: list[str]) -> bool:
    pattern = build_term_pattern(entity.surface)
    if entity.capitalised:
        return any(
            starts_upper(match.group()) for text in strings for match in pattern.finditer(text)
        )
    return _search(pattern, strings) or _search(_whole_terms([term_body(entity.key)]), folded)


def _whole_terms(bodies: Iterable[str], flags: int = 0) -> re.Pattern[str]:
    """Any of the bodies as a whole term, with the boundaries of `build_term_pattern`. Folded
    text is matched by folded keys, without IGNORECASE."""
    return re.compile(f"{TERM_START}(?:{'|'.join(bodies)}){TERM_END}", flags)


def _search(pattern: re.Pattern[str], strings: list[str]) -> bool:
    return any(pattern.search(text) for text in strings)


def _fold(text: str) -> str:
    """The text as keys are made (architecture §4.2), without collapsing whitespace, without
    reading hyphens and dashes as "-", without removing invisible characters and without reading
    characters written in another form as ASCII: the pattern of a key matches any hyphen or dash,
    and the strings folded include the decoded forms, which hold neither."""
    return unicodedata.normalize("NFKC", text).casefold()


def _strings(payload: object) -> Iterator[str]:
    """Every string value and every key of a JSON value, and every number as JSON writes it
    (never a boolean), iteratively, so that nesting depth is no limit."""
    stack = [payload]
    while stack:
        value = stack.pop()
        if isinstance(value, str):
            yield value
        elif isinstance(value, int | float) and not isinstance(value, bool):
            yield json.dumps(value)
        elif isinstance(value, dict):
            stack.extend(value)
            stack.extend(value.values())
        elif isinstance(value, list):
            stack.extend(value)
