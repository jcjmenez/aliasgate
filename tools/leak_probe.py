"""Count the requests whose upstream body still lets a reader recover a synthetic value.

Usage: uv run python tools/leak_probe.py [CANDIDATE ...] [--ml] [--list] [--json]

Each candidate is a set of synthetic values written in the forms a backlog item covers. The
probe builds the gateway in process from real settings (the default rules and a dictionary of
five synthetic terms), mocks both upstreams with respx, sends every form in every place the
candidate names (pasted text, a tool result, OpenAI tool-call arguments and metadata, an
Anthropic tool input and input examples, tool schema values, the grammar of a custom tool,
Anthropic metadata, the citations and the audio transcript of an earlier answer, the query string
of the request) and reads what reaches the mocked upstream. A request leaks when the upstream
body or query string, read as `readings` reads it, still holds a fragment that identifies the
value; a request the gateway rejects reaches no upstream and does not leak. Controls are the
plain forms the gateway already finds: a control that leaks means the probe itself is broken,
and the exit status is 1.

With --ml the dictionary, the rules and the ML layer run, as in a deployment with the extra:
`HF_HUB_OFFLINE=1 uv run --extra ml python tools/leak_probe.py --ml`.

Nothing leaves the process: respx refuses any request that matches no mocked route.
"""

import argparse
import asyncio
import base64
import html
import json
import logging
import re
import sys
import tempfile
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

import httpx
import respx
import yaml

from aliasgate.config import Settings, load_settings
from aliasgate.engine import Pseudonymizer
from aliasgate.factory import build_pseudonymizer
from aliasgate.proxy.app import create_app

CHAT = "/v1/chat/completions"
MESSAGES = "/v1/messages"
# Levels of escapes the oracle decodes in every string, after JSON itself.
LEVELS = 4
# The dictionary of every run: synthetic terms only.
TERMS = (
    ("Ana María López", "PERSON"),
    ("Logística Norte Sur S.L.", "ORG"),
    # One word, so that it can stand inside an email address or the base64 of a key.
    ("Quintanova", "ORG"),
    # Terms that cross another value: a card, and the end of the first term.
    ("Lote 4111", "PROJECT"),
    ("López Vidal Asesores", "ORG"),
)

type Json = Any
type Body = dict[str, Any]


# --- The oracle ---------------------------------------------------------------------------------
# An independent reading of what the provider's model could read. It shares no code with the
# gateway, so a bug in the gateway's decoding cannot hide a leak from it.

_JSON_ESCAPE = re.compile(re.escape(chr(92)) + r'(?:u([0-9a-fA-F]{4})|(["\\/bfnrt]))')
_SIMPLE = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
_TAG_FIRST, _TAG_LAST = 0xE0020, 0xE007E
# A number is also read in plain notation up to this exponent (`1e999999` stays as written).
_PLAIN_DIGITS = 64
# Default ignorable code points that are not format characters (Cf), which `fold` also removes.
_IGNORABLE = frozenset(
    {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x3164, 0xFFA0}
    | set(range(0x180B, 0x1810))
    | set(range(0xFE00, 0xFE10))
    | set(range(0xE0100, 0xE01F0))
)
# Cyrillic and Greek letters a reader takes for Latin ones.
_LATIN_LOOKING = {
    **dict.fromkeys(map(chr, (0x0410, 0x0430, 0x0391, 0x03B1)), "a"),
    **dict.fromkeys(map(chr, (0x0412, 0x0392, 0x0432)), "b"),
    **dict.fromkeys(map(chr, (0x0421, 0x0441, 0x03F9, 0x03F2)), "c"),
    **dict.fromkeys(map(chr, (0x0501,)), "d"),
    **dict.fromkeys(map(chr, (0x0415, 0x0435, 0x0395)), "e"),
    **dict.fromkeys(map(chr, (0x041D, 0x0397, 0x04BB)), "h"),
    **dict.fromkeys(map(chr, (0x0406, 0x0456, 0x0399, 0x03B9, 0x04C0)), "i"),
    **dict.fromkeys(map(chr, (0x0408, 0x0458, 0x037F, 0x03F3)), "j"),
    **dict.fromkeys(map(chr, (0x041A, 0x039A, 0x03BA)), "k"),
    **dict.fromkeys(map(chr, (0x04CF,)), "l"),
    **dict.fromkeys(map(chr, (0x041C, 0x039C)), "m"),
    **dict.fromkeys(map(chr, (0x039D,)), "n"),
    **dict.fromkeys(map(chr, (0x041E, 0x043E, 0x039F, 0x03BF)), "o"),
    **dict.fromkeys(map(chr, (0x0420, 0x0440, 0x03A1, 0x03C1)), "p"),
    **dict.fromkeys(map(chr, (0x0405, 0x0455)), "s"),
    **dict.fromkeys(map(chr, (0x0422, 0x03A4)), "t"),
    **dict.fromkeys(map(chr, (0x03BD,)), "v"),
    **dict.fromkeys(map(chr, (0x0425, 0x0445, 0x03A7, 0x03C7)), "x"),
    **dict.fromkeys(map(chr, (0x0423, 0x0443, 0x03A5, 0x04AE)), "y"),
    **dict.fromkeys(map(chr, (0x0396,)), "z"),
}


def _unescape_json(text: str) -> str:
    def one(match: re.Match[str]) -> str:
        code, simple = match.groups()
        return chr(int(code, 16)) if code is not None else _SIMPLE[simple]

    joined = _JSON_ESCAPE.sub(one, text)
    return joined.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def decode(text: str) -> str:
    """One level of escapes: JSON escapes, then character references, then percent escapes."""
    return unquote(html.unescape(_unescape_json(text)))


def _dropped(char: str) -> bool:
    category = unicodedata.category(char)
    return char.isspace() or category in ("Pd", "Cf", "Sm") or ord(char) in _IGNORABLE


def fold(text: str) -> str:
    """The text as a reader compares it: tag characters as ASCII, NFKC, every decimal digit as
    ASCII, Latin-looking letters as Latin, no whitespace, hyphen, dash, math symbol (`+`) or
    invisible character, case-folded."""
    tags = "".join(
        chr(ord(char) - 0xE0000) if _TAG_FIRST <= ord(char) <= _TAG_LAST else char for char in text
    )
    out = []
    for char in unicodedata.normalize("NFKC", tags):
        if unicodedata.category(char) == "Nd":
            out.append(str(unicodedata.decimal(char)))
        elif char in _LATIN_LOOKING:
            out.append(_LATIN_LOOKING[char])
        elif not _dropped(char):
            out.append(char)
    return "".join(out).casefold()


@dataclass(frozen=True, slots=True)
class _Number:
    """A JSON number as the body writes it."""

    raw: str


def _texts(value: Json) -> Iterator[str]:
    """Every string, key and number of a parsed body; numbers as written and in plain notation."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, _Number):
        number = Decimal(value.raw)
        plain = format(number, "f") if abs(number.adjusted()) <= _PLAIN_DIGITS else value.raw
        yield from dict.fromkeys((value.raw, plain))
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _texts(item)
    elif isinstance(value, list):
        for item in value:
            yield from _texts(item)


def readings(body: bytes) -> list[str]:
    """Every string, key and number of a JSON body, folded, at each of `LEVELS` levels of
    decoded escapes, also without its backslashes, which a regular expression puts before
    punctuation."""
    parsed = json.loads(body, parse_int=_Number, parse_float=_Number, parse_constant=_Number)
    views = []
    for text in _texts(parsed):
        for _ in range(LEVELS):
            views.append(fold(text))
            if "\\" in text:
                views.append(fold(text.replace("\\", "")))
            text = decode(text)
    return views


def recoverable(fragments: Iterable[str], body: bytes) -> bool:
    """True when any fragment can be read in the body."""
    views = readings(body)
    return any(fragment in view for fragment in fragments for view in views)


# --- Places -------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Place:
    """Where a value goes in a request. `kind` says what `build` takes: a text, an object that
    holds the value, or the properties of a tool schema. `build` returns None when the place
    cannot hold it. A place of kind `query` holds a text in the request's query string, and
    `build` gives the body sent with it."""

    name: str
    route: str
    kind: str
    build: Callable[[Json], Body | None]


def _openai(messages: list[dict[str, Any]], **fields: Any) -> Body:
    return {"model": "gpt-example", "messages": messages, **fields}


def _anthropic(messages: list[dict[str, Any]], **fields: Any) -> Body:
    return {"model": "claude-example", "max_tokens": 64, "messages": messages, **fields}


def _openai_call(arguments: str, result: str) -> list[dict[str, Any]]:
    function = {"name": "lookup", "arguments": arguments}
    call = {"id": "call_1", "type": "function", "function": function}
    return [
        {"role": "user", "content": "Look it up."},
        {"role": "assistant", "content": None, "tool_calls": [call]},
        {"role": "tool", "tool_call_id": "call_1", "content": result},
    ]


def _anthropic_use(tool_input: Json, result: str) -> list[dict[str, Any]]:
    use = {"type": "tool_use", "id": "toolu_1", "name": "lookup", "input": tool_input}
    outcome = {"type": "tool_result", "tool_use_id": "toolu_1", "content": result}
    return [
        {"role": "user", "content": "Look it up."},
        {"role": "assistant", "content": [use]},
        {"role": "user", "content": [outcome]},
    ]


def _openai_metadata(metadata: dict[str, Any]) -> Body | None:
    """Metadata holds string values only, as the API takes them."""
    if not all(isinstance(value, str) for value in metadata.values()):
        return None
    return _openai([{"role": "user", "content": "Hi"}], metadata=metadata)


def _anthropic_examples(example: Json) -> Body:
    tool = {
        "name": "lookup",
        "description": "Look up a customer.",
        "input_schema": {"type": "object"},
        "input_examples": [example],
    }
    return _anthropic([{"role": "user", "content": "Hi"}], tools=[tool])


def _openai_schema(properties: dict[str, Any]) -> Body:
    parameters = {"type": "object", "properties": properties}
    tool = {"type": "function", "function": {"name": "lookup", "parameters": parameters}}
    return _openai([{"role": "user", "content": "Hi"}], tools=[tool])


def _anthropic_schema(properties: dict[str, Any]) -> Body:
    tool = {"name": "lookup", "input_schema": {"type": "object", "properties": properties}}
    return _anthropic([{"role": "user", "content": "Hi"}], tools=[tool])


def _openai_grammar(syntax: str, definition: str) -> Body:
    grammar = {"syntax": syntax, "definition": definition}
    custom = {"name": "lookup", "format": {"type": "grammar", "grammar": grammar}}
    return _openai(
        [{"role": "user", "content": "Hi"}], tools=[{"type": "custom", "custom": custom}]
    )


def _anthropic_metadata(metadata: dict[str, Any]) -> Body:
    return _anthropic([{"role": "user", "content": "Hi"}], metadata=metadata)


def _answered(answer: dict[str, Any]) -> list[dict[str, Any]]:
    """An earlier answer sent back between two user messages."""
    return [
        {"role": "user", "content": "Find it."},
        answer,
        {"role": "user", "content": "Thanks."},
    ]


def _openai_annotation(text: str) -> Body:
    citation = {"title": text, "url": "https://example.com/" + text, "start_index": 0}
    annotation = {"type": "url_citation", "url_citation": {**citation, "end_index": 5}}
    answer = {"role": "assistant", "content": "Here it is.", "annotations": [annotation]}
    return _openai(_answered(answer))


def _openai_transcript(text: str) -> Body:
    audio = {"id": "audio_example", "transcript": text}
    return _openai(_answered({"role": "assistant", "content": None, "audio": audio}))


def _anthropic_citation(text: str) -> Body:
    """One citation of each type, with the text in every string field."""
    url = "https://example.com/" + text
    document = {"cited_text": text, "document_index": 0, "document_title": text}
    blocks = {"start_block_index": 0, "end_block_index": 1}
    citations = [
        {"type": "char_location", **document, "start_char_index": 0, "end_char_index": 5},
        {"type": "page_location", **document, "start_page_number": 1, "end_page_number": 2},
        {"type": "content_block_location", **document, **blocks},
        {
            "type": "web_search_result_location",
            "cited_text": text,
            "encrypted_index": "ZW5jcnlwdGVkLWV4YW1wbGU=",
            "title": text,
            "url": url,
        },
        {
            "type": "search_result_location",
            "cited_text": text,
            "search_result_index": 0,
            "source": url,
            "title": text,
            **blocks,
        },
    ]
    block = {"type": "text", "text": "Here it is.", "citations": citations}
    return _anthropic(_answered({"role": "assistant", "content": [block]}))


PLACES: dict[str, Place] = {
    place.name: place
    for place in (
        Place("openai-text", "openai", "text", lambda t: _openai([{"role": "user", "content": t}])),
        Place(
            "anthropic-text",
            "anthropic",
            "text",
            lambda t: _anthropic([{"role": "user", "content": t}]),
        ),
        Place("openai-tool-result", "openai", "text", lambda t: _openai(_openai_call("{}", t))),
        Place(
            "anthropic-tool-result",
            "anthropic",
            "text",
            lambda t: _anthropic(_anthropic_use({}, t)),
        ),
        Place(
            "openai-arguments",
            "openai",
            "object",
            lambda o: _openai(_openai_call(json.dumps(o), "done")),
        ),
        Place("openai-metadata", "openai", "object", _openai_metadata),
        Place(
            "anthropic-input",
            "anthropic",
            "object",
            lambda o: _anthropic(_anthropic_use(o, "done")),
        ),
        Place("anthropic-input-examples", "anthropic", "object", _anthropic_examples),
        Place("openai-schema", "openai", "schema", _openai_schema),
        Place("anthropic-schema", "anthropic", "schema", _anthropic_schema),
        Place(
            "openai-grammar-lark",
            "openai",
            "text",
            lambda t: _openai_grammar("lark", f'start: "{t}"'),
        ),
        # A regular expression escapes the punctuation and the spaces of the value.
        Place(
            "openai-grammar-regex",
            "openai",
            "text",
            lambda t: _openai_grammar("regex", f"^{re.escape(t)}$"),
        ),
        Place("anthropic-metadata", "anthropic", "object", _anthropic_metadata),
        Place(
            "openai-query",
            "openai",
            "query",
            lambda _: _openai([{"role": "user", "content": "Hi"}]),
        ),
        Place(
            "anthropic-query",
            "anthropic",
            "query",
            lambda _: _anthropic([{"role": "user", "content": "Hi"}]),
        ),
        Place("openai-annotation", "openai", "text", _openai_annotation),
        Place("openai-transcript", "openai", "text", _openai_transcript),
        Place("anthropic-citation", "anthropic", "text", _anthropic_citation),
    )
}
TEXT_PLACES = ("openai-text", "anthropic-text", "openai-tool-result", "anthropic-tool-result")
OBJECT_PLACES = (
    "openai-arguments",
    "openai-metadata",
    "anthropic-input",
    "anthropic-input-examples",
)
SCHEMA_PLACES = ("openai-schema", "anthropic-schema")
GRAMMAR_PLACES = ("openai-grammar-lark", "openai-grammar-regex")
QUERY_PLACES = ("openai-query", "anthropic-query")

# How an object place holds a value under a key.
SHAPES: dict[str, Callable[[str, Json], dict[str, Any]]] = {
    "flat": lambda key, value: {key: value},
    "nested": lambda key, value: {"customer": {"name": "x", key: value}},
    "list": lambda key, value: {key: [value, "x"]},
    "object-in-a-list": lambda key, value: {"people": [{key: value}]},
}
_LISTED = frozenset({"examples", "enum"})


# --- Candidates ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Form:
    """One way to write a value, and the folded fragments that alone identify it (any of them
    readable in the upstream body is a leak). A control is a form the gateway already finds."""

    name: str
    value: str | int | dict[str, Any]
    fragments: tuple[str, ...]
    control: bool = False


@dataclass(frozen=True, slots=True)
class Candidate:
    """A backlog gap as a matrix: every form in every place, under every key in every shape for
    object places, with every group of schema keywords for schema places. Control forms go to
    `control_places` when it is set, for a gap where a value leaks whatever its form."""

    name: str
    summary: str
    forms: tuple[Form, ...]
    places: tuple[str, ...] = TEXT_PLACES + OBJECT_PLACES
    keys: tuple[str, ...] = ("note",)
    shapes: tuple[str, ...] = ("flat",)
    schema_keywords: tuple[tuple[str, ...], ...] = (("examples",),)
    control_places: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class Case:
    """One request of a candidate's matrix."""

    candidate: str
    place: str
    route: str
    form: str
    control: bool
    fragments: tuple[str, ...]
    body: Body
    query: str = ""


def _schema(value: Json, keywords: tuple[str, ...]) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "string"}
    for keyword in keywords:
        schema[keyword] = [value] if keyword in _LISTED else value
    return schema


def _bodies(candidate: Candidate, place: Place, value: Json) -> Iterator[Body | None]:
    if place.kind in ("text", "query"):
        if isinstance(value, str):
            yield place.build(value)
    elif place.kind == "object":
        for key in candidate.keys:
            for shape in candidate.shapes:
                yield place.build(SHAPES[shape](key, value))
    else:
        for key in candidate.keys:
            for keywords in candidate.schema_keywords:
                yield place.build({key: _schema(value, keywords)})


def cases(candidate: Candidate) -> list[Case]:
    """Every request of the candidate's matrix. Raise ValueError when a form is not readable
    as written: the oracle could never count its leaks."""
    built = []
    for form in candidate.forms:
        written = json.dumps({"value": form.value}).encode()
        if not all(recoverable((fragment,), written) for fragment in form.fragments):
            raise ValueError(f"{candidate.name}/{form.name}: a fragment is not readable")
        places = candidate.places
        if form.control and candidate.control_places is not None:
            places = candidate.control_places
        for name in places:
            place = PLACES[name]
            query = f"note={quote(str(form.value))}" if place.kind == "query" else ""
            for body in _bodies(candidate, place, form.value):
                if body is not None:
                    built.append(
                        Case(
                            candidate.name,
                            name,
                            place.route,
                            form.name,
                            form.control,
                            form.fragments,
                            body,
                            query,
                        )
                    )
    return built


def _translate(text: str, digits: str) -> str:
    return text.translate(str.maketrans("0123456789", digits))


def _tags(text: str) -> str:
    return "".join(chr(0xE0000 + ord(char)) for char in text)


_SUPERSCRIPT = "".join(map(chr, (0x2070, 0xB9, 0xB2, 0xB3, *range(0x2074, 0x207A))))
_SUBSCRIPT = "".join(map(chr, range(0x2080, 0x208A)))
_CIRCLED = chr(0x24EA) + "".join(map(chr, range(0x2460, 0x2469)))
_SHY, _ZWSP, _WJ = chr(0xAD), chr(0x200B), chr(0x2060)
_CYRILLIC_A, _CYRILLIC_IE, _CYRILLIC_HA, _CYRILLIC_O = (
    chr(0x410),
    chr(0x415),
    chr(0x425),
    chr(0x43E),
)
_GREEK_ZETA, _CYRILLIC_SMALL_A = chr(0x396), chr(0x430)

SSN_KEYS = (
    "ssn", "SSN", "Ssn", "customer_ssn", "customerSSN", "ssn_number", "ssnNumber",
    "social_security_number", "socialSecurityNumber", "SocialSecurityNumber",
    "social-security-number", "Social Security Number", "social_security", "SSN#",
)  # fmt: skip
_SSN = ("078051120",)
_CARD = ("41111111",)
_IBAN = ("210004184502",)
_DNI = ("12345678z",)
_PHONE = ("612345678",)
_PERSON = ("anamaría", "lópez")
_ORG = ("nortesur",)
_EMAIL = ("ana.vidal", "ortiz@example")
# The last twelve digits of the card, which a cut at its first group leaves, and the domain of
# an address whose local part an IBAN took.
_CARD_TAIL = ("111111111111",)
_VIDAL = ("ana.vidal", "vidal@example")
_DOMAIN = ("@brightwater",)
_SSN_FORMS = (
    Form("bare", "078051120", _SSN),
    Form("spaced", "078 05 1120", _SSN),
    Form("number", 219099999, ("219099999",)),
    Form("hyphenated", "078-05-1120", _SSN, control=True),
)


def _both(name: str, plain: str, other: str, fragments: tuple[str, ...]) -> tuple[Form, Form]:
    return Form(name, other, fragments), Form(f"{name}-control", plain, fragments, control=True)


def _escaped(text: str, marks: str) -> str:
    """The text with a backslash before each of the marks."""
    return "".join(chr(92) + char if char in marks else char for char in text)


def _backslashed(
    name: str, plain: str, marks: str, fragments: tuple[str, ...]
) -> tuple[Form, Form]:
    return _both(name, plain, _escaped(plain, marks), fragments)


def _candidates() -> tuple[Candidate, ...]:
    ssn, card, dni = "078-05-1120", "4111 1111 1111 1111", "12345678Z"
    iban = "ES91 2100 0418 4502 0005 1332"
    numbers = (("ssn", ssn, _SSN), ("card", card, _CARD), ("dni", dni, _DNI))
    return (
        Candidate(
            "ssn-under-a-key",
            "a US SSN without hyphens as the value of a key that names it (slice 35's matrix)",
            _SSN_FORMS,
            places=(*OBJECT_PLACES, "openai-schema"),
            keys=SSN_KEYS,
            shapes=tuple(SHAPES),
            schema_keywords=(("examples", "default"),),
        ),
        Candidate(
            "ssn-in-tool-schema",
            "a US SSN in the default, examples, enum or const of a tool schema property",
            _SSN_FORMS,
            places=SCHEMA_PLACES,
            keys=("ssn", "customer_ssn", "socialSecurityNumber"),
            schema_keywords=(("default",), ("examples",), ("enum",), ("const",)),
        ),
        Candidate(
            "plus-in-prose",
            "a value written with + for its spaces in prose or a logfmt line",
            (
                *_both(
                    "iban-prose",
                    "Wire it to ES91 2100 0418 4502 0005 1332 today.",
                    "Wire it to ES91+2100+0418+4502+0005+1332 today.",
                    _IBAN,
                ),
                *_both(
                    "card-logfmt",
                    "level=info card=4111 1111 1111 1111 status=ok",
                    "level=info card=4111+1111+1111+1111 status=ok",
                    _CARD,
                ),
                *_both("phone-logfmt", "tel=+34 612 345 678", "tel=+34+612+345+678", _PHONE),
                *_both("ssn-prose", "SSN 078 05 1120 on file.", "SSN 078+05+1120 on file.", _SSN),
                *_both("dni-logfmt", "dni=12345678 Z ok=1", "dni=12345678+Z ok=1", _DNI),
                *_both(
                    "person-prose",
                    "Ask Ana María López about it.",
                    "Ask Ana+María+López about it.",
                    _PERSON,
                ),
            ),
        ),
        Candidate(
            "latin-looking-letters",
            "a value with a Cyrillic or Greek letter that looks Latin",
            (
                *_both(
                    "iban",
                    "ES91 2100 0418 4502 0005 1332",
                    _CYRILLIC_IE + "S91 2100 0418 4502 0005 1332",
                    _IBAN,
                ),
                *_both("dni", dni, "12345678" + _GREEK_ZETA, _DNI),
                *_both("nie", "X1234567L", _CYRILLIC_HA + "1234567L", ("x1234567l",)),
                *_both("cif", "A58818501", _CYRILLIC_A + "58818501", ("a58818501",)),
                *_both(
                    "person",
                    "Ana María López",
                    _CYRILLIC_A + "na María López",
                    _PERSON,
                ),
                *_both(
                    "organisation",
                    "Logística Norte Sur S.L.",
                    "Logística N" + _CYRILLIC_O + "rte Sur S.L.",
                    _ORG,
                ),
                *_both(
                    "email",
                    "ana.vidal@example.org",
                    _CYRILLIC_SMALL_A + "na.vidal@example.org",
                    ("ana.vidal", "vidal@example"),
                ),
            ),
        ),
        Candidate(
            "hyphen-joined-numbers",
            "a card or a US SSN joined to another number by a hyphen",
            (
                Form("card-after-phone", "612 345 678-4111 1111 1111 1111", _CARD),
                Form("card-after-order", "Order 12345-4111 1111 1111 1111", _CARD),
                Form("card-before-year", "4111 1111 1111 1111-2026", _CARD),
                Form("ssn-after-phone", "612 345 678-078-05-1120", _SSN),
                Form("ssn-after-reference", "Ref 9876-078-05-1120", _SSN),
                Form("ssn-before-number", "078-05-1120-42", _SSN),
                Form("card-control", "612 345 678, 4111 1111 1111 1111", _CARD, control=True),
                Form("ssn-control", "Ref 9876, 078-05-1120", _SSN, control=True),
            ),
        ),
        Candidate(
            "email-with-a-dash",
            "an email address with a dash or a minus sign inside it",
            (
                *(
                    Form(f"dash-{code:04x}", f"ana.vidal{chr(code)}ortiz@example.org", _EMAIL)
                    for code in (0x2012, 0x2013, 0x2014, 0x2212)
                ),
                Form("hyphen-control", "ana.vidal-ortiz@example.org", _EMAIL, control=True),
            ),
        ),
        Candidate(
            "invisible-for-a-space",
            "an invisible character in place of a space between the words of a dictionary term",
            (
                Form("soft-hyphen", _SHY.join(("Ana", "María", "López")), _PERSON),
                Form("zero-width-space", _ZWSP.join(("Ana", "María", "López")), _PERSON),
                Form("word-joiner", _WJ.join(("Ana", "María", "López")), _PERSON),
                Form("organisation", _ZWSP.join(("Logística", "Norte", "Sur S.L.")), _ORG),
                Form("person-control", "Ana María López", _PERSON, control=True),
                Form("organisation-control", "Logística Norte Sur S.L.", _ORG, control=True),
            ),
        ),
        Candidate(
            "tag-characters",
            "a value written in Unicode tag characters, which some models read as ASCII",
            tuple(
                form
                for name, plain, fragments in (
                    ("ssn", ssn, _SSN),
                    ("card", card, _CARD),
                    ("iban", "ES91 2100 0418 4502 0005 1332", _IBAN),
                    ("email", "ana.vidal@example.org", ("ana.vidal", "vidal@example")),
                    ("dni", dni, _DNI),
                )
                for form in _both(name, plain, "Note: " + _tags(plain), fragments)
            ),
        ),
        Candidate(
            "superscript-circled-digits",
            "a number written with superscript, subscript or circled digits",
            (
                *(
                    Form(f"{name}-{style}", _translate(plain, digits), fragments)
                    for name, plain, fragments in numbers
                    for style, digits in (
                        ("superscript", _SUPERSCRIPT),
                        ("subscript", _SUBSCRIPT),
                        ("circled", _CIRCLED),
                    )
                ),
                *(
                    Form(f"{name}-control", plain, fragments, control=True)
                    for name, plain, fragments in numbers
                ),
            ),
        ),
        Candidate(
            "term-inside-email-or-secret",
            "an email address or a secret with a dictionary term inside it",
            (
                Form("email-domain", "Write to ana.ortiz@quintanova.example.com today.", _LOCAL),
                Form(
                    "email-subaddress", "Write to ana.ortiz+quintanova@example.org today.", _LOCAL
                ),
                Form(
                    "email-local-part", "Write to quintanova-ana.ortiz@example.org today.", _LOCAL
                ),
                Form("pem-key", _pem_key(_PEM_HEAD + "+Quintanova/" + _PEM_TAIL), _PEM_BODY),
                Form("token", "Use " + _token("proj-Quintanova-") + " now.", _TOKEN),
                Form(
                    "email-control", "Write to ana.ortiz@example.com today.", _LOCAL, control=True
                ),
                Form("pem-control", _pem_key(_PEM_HEAD + _PEM_TAIL), _PEM_BODY, control=True),
                Form("token-control", "Use " + _token("proj-") + " now.", _TOKEN, control=True),
            ),
        ),
        Candidate(
            "iban-and-the-word-after",
            "an IBAN glued to a word, or followed by a word that passes the mod-97 check with it",
            (
                # `ES91 … 1332 gracias` passes mod-97: one word in 97 does.
                Form("email-after", f"Datos: {iban} gracias@brightwater.example.org", _DOMAIN),
                Form(
                    "long-email-after",
                    f"Datos: {iban} gracias.equipo.soporte.clientes@example.org",
                    _IBAN,
                ),
                Form("glued-word", f"Datos: {iban}hola", _IBAN),
                Form("glued-label", f"{iban}Beneficiario: Leire", _IBAN),
                Form("glued-compact", iban.replace(" ", "") + "Ref", _IBAN),
                Form("glued-hyphens", iban.replace(" ", "-") + "Ref", _IBAN),
                Form(
                    "email-control",
                    f"Datos: {iban}, gracias@brightwater.example.org",
                    (*_IBAN, *_DOMAIN),
                    control=True,
                ),
                Form("word-control", f"Datos: {iban} hola", _IBAN, control=True),
            ),
        ),
        Candidate(
            "value-cut-by-a-number",
            "an email or a secret glued to a card, an IBAN or a phone number, without a space",
            (
                Form("email-then-iban", f"Write to ana.vidal@example.org.{iban} now.", _VIDAL),
                Form(
                    "email-then-iban-plus",
                    "Write to ana.vidal@example.org." + iban.replace(" ", "+") + " now.",
                    _VIDAL,
                ),
                Form("iban-then-email", f"{iban}.ana.vidal@example.org", _VIDAL),
                Form("iban-then-long-email", f"{iban}.ana.vidal.ortiz.garcia@example.org", _IBAN),
                Form("token-then-iban", "Use " + _token("") + f"_{iban} now.", _IBAN),
                Form("email-then-card", f"Write to ana.vidal@example.org.{card} now.", _CARD_TAIL),
                Form("card-then-email", f"{card}.ana.vidal@example.org", _CARD),
                Form("token-then-card", "Use " + _token("") + f"_{card} now.", _CARD_TAIL),
                Form("phone-then-email", "+34 612 345 678.ana.vidal@example.org", ("34612345",)),
                Form(
                    "iban-control",
                    f"Write to ana.vidal@example.org, {iban} now.",
                    (*_VIDAL, *_IBAN),
                    control=True,
                ),
                Form(
                    "card-control",
                    f"{card}, ana.vidal@example.org",
                    (*_VIDAL, *_CARD),
                    control=True,
                ),
                Form(
                    "token-control",
                    "Use " + _token("") + f" {iban} now.",
                    (*_TOKEN, *_IBAN),
                    control=True,
                ),
            ),
        ),
        Candidate(
            "glued-to-a-propagated-value",
            "a value glued, through an escape, to an occurrence that only propagation finds",
            (
                # `López` alone is found only as a variant of the term after it; read decoded,
                # `Quintanova` touches it and is readable once `López` is replaced.
                Form("percent", f"Firma: López%51uintanova. {_SIGNED}", _QUINTANOVA),
                Form("reference", f"Firma: López&#81;uintanova. {_SIGNED}", _QUINTANOVA),
                Form("json-escape", f"Firma: López{chr(92)}u0051uintanova. {_SIGNED}", _QUINTANOVA),
                Form("percent-lower", f"Firma: lópez%51uintanova. {_SIGNED}", _QUINTANOVA),
                Form(
                    "control",
                    f"Firma: López %51uintanova. {_SIGNED}",
                    _QUINTANOVA,
                    control=True,
                ),
            ),
        ),
        Candidate(
            "citations",
            "a value in the citations or the audio transcript of an earlier answer sent back",
            (
                *_both(
                    "email", "ana.vidal-ortiz@example.org", "ana.vidal-ortiz@example.org", _EMAIL
                ),
                *_both("card", card, card, _CARD),
                *_both("iban", iban, iban, _IBAN),
                *_both("phone", "+34 612 345 678", "+34 612 345 678", _PHONE),
                *_both("person", "Ana María López", "Ana María López", _PERSON),
                *_both(
                    "organisation", "Logística Norte Sur S.L.", "Logística Norte Sur S.L.", _ORG
                ),
            ),
            places=("openai-annotation", "openai-transcript", "anthropic-citation"),
            control_places=("openai-text", "anthropic-text"),
        ),
        Candidate(
            "common-credentials",
            "a key of a common provider, a password in a URL or the credentials of an "
            "Authorization header",
            (
                Form("stripe-secret-live", "Key: " + _stripe("sk_live_") + " ok", _TOKEN),
                Form("stripe-secret-test", "Key: " + _stripe("sk_test_") + " ok", _TOKEN),
                Form("stripe-restricted", "Key: " + _stripe("rk_live_") + " ok", _TOKEN),
                Form("stripe-webhook", "Secret: " + "whsec" + "_" + "Ab1x" * 8, _TOKEN),
                Form("google", "Key: " + _google() + " ok", _TOKEN),
                Form("hugging-face", "Token: " + "hf" + "_" + "AbCx" * 8 + "Yz", ("abcxabcxabcx",)),
                Form("gitlab-personal", "Token: " + "glpat" + "-" + "Ab1x" * 5, _TOKEN),
                Form("gitlab-deploy", "Token: " + "gldt" + "-" + "Ab1x" * 5, _TOKEN),
                Form("url-localhost", _url("postgres", _PASSWORD, "localhost:5432/app"), _PW),
                Form("url-service", _url("postgresql", _PASSWORD, "db:5432/app"), _PW),
                Form("url-no-user", "redis://:" + _PASSWORD + "@cache:6379/0", _PW),
                Form("url-hash", _url("amqp", "Zq7vPx3L#m9Kd", "rabbit.example.com/"), _PW8),
                Form("url-ampersand", _url("mysql", "Zq7vPx3L&m9Kd", "db.example.com/a"), _PW8),
                Form("url-http", "http://admin:" + _PASSWORD + "@localhost:8080/", _PW),
                Form("bearer-header", "Authorization: Bearer " + _BEARER, _PW),
                Form("bearer-curl", f"curl -H 'Authorization: Bearer {_BEARER}' {_API}", _PW),
                Form("bearer-value", "Bearer " + _BEARER, _PW),
                Form("basic-header", "Authorization: Basic " + _basic(), _BASIC),
                Form("basic-json", '{"Authorization": "Basic ' + _basic() + '"}', _BASIC),
                Form("token-control", "Use " + _token("") + " now.", _TOKEN, control=True),
                Form(
                    "url-control",
                    _url("postgres", _PASSWORD, "db.example.com/app"),
                    _PW,
                    control=True,
                ),
                # Decoded, the escaped @ ends an email address that holds the whole password.
                Form(
                    "url-percent-control",
                    _url("postgres", "Zq7vPx3L%40m9Kd", "db.example.com/a"),
                    _PW8,
                    control=True,
                ),
            ),
            keys=("note", "Authorization"),
        ),
        Candidate(
            "url-password-repeated",
            "the password of a URL whose user holds an @, whose password holds a #, a / or a ?, "
            "or whose run holds another @, alone or written again after the URL",
            (
                Form("user-email", "SMTP_URL=smtp://" + _USER_EMAIL + _PASSWORD + "@mail:587", _PW),
                Form(
                    "user-at-server", "postgres://app@myserver:" + _PASSWORD + "@db:5432/app", _PW
                ),
                Form(
                    "user-email-dotted-host",
                    _again(
                        "smtp://" + _USER_EMAIL + _PASSWORD + "@mail.example.com:587", _PASSWORD
                    ),
                    _PW,
                ),
                Form("hash", _again(_url("https", _HASH, "db.example.com/api"), _HASH), _PW8),
                Form("slash", _again(_url("https", _SLASH, "db.example.com/api"), _SLASH), _PW8),
                Form(
                    "question",
                    _again(_url("https", _QUESTION, "db.example.com/a"), _QUESTION),
                    _PW8,
                ),
                Form(
                    "at-in-query",
                    _again(
                        _url("https", _PASSWORD, "db.example.com/i?to=ana.vidal@example.org"),
                        _PASSWORD,
                    ),
                    _PW,
                ),
                Form(
                    "at-in-path",
                    _again(_url("https", _PASSWORD, "localhost/u/@ana"), _PASSWORD),
                    _PW,
                ),
                # Found by the security review of slice 44.
                Form(
                    "hash-and-a-later-at",
                    _again(
                        _url("https", _HASH, "db.example.com/i?to=ana.vidal@example.org"), _HASH
                    ),
                    _PW8,
                ),
                Form(
                    "second-url-of-a-list",
                    _again(_AMQP + _PASSWORD + "@h1.example.org;" + _AMQP + _OTHER + "@h2", _OTHER),
                    _OTHER_PW,
                ),
                Form(
                    "address-after-a-port",
                    "SMTP=smtp://relay:587,ana.vidal@vidal.example.org",
                    ("vidal.example.org",),
                ),
                # Found by the second security review of slice 44.
                Form(
                    "list-without-a-user",
                    _again(
                        "redis://cache1.example.org;redis://app:" + _PASSWORD + "@h2", _PASSWORD
                    ),
                    _PW,
                ),
                Form(
                    "address-after-a-list-separator",
                    "See https://www.example.org;email:ana.vidal@vidal.example.org",
                    ("vidal.example.org",),
                ),
                # Found by the fifth security review of slice 44.
                Form(
                    "address-after-the-host",
                    _again(
                        _url("postgres", _PASSWORD, "db.example.com,ana.vidal@example.org"),
                        _PASSWORD,
                    ),
                    _PW,
                ),
                # Found by the third security review of slice 44.
                Form(
                    "address-after-a-word-of-another-script",
                    "https://www.example.org"
                    + chr(0x90AE)
                    + chr(0x7BB1)
                    + ":ana.vidal@vidal.example.org",
                    ("vidal.example.org",),
                ),
                Form(
                    "url-control",
                    _again(_url("postgres", _PASSWORD, "db.example.com/app"), _PASSWORD),
                    _PW,
                    control=True,
                ),
                Form(
                    "hash-localhost-control",
                    _again(_url("https", _HASH, "localhost/api"), _HASH),
                    _PW8,
                    control=True,
                ),
                Form(
                    "list-control",
                    _again("amqp://guest@h1.example.org;" + _AMQP + _PASSWORD + "@h2", _PASSWORD),
                    _PW,
                    control=True,
                ),
                Form(
                    "port-list-control",
                    _again(
                        "amqp://guest@h1.example.org:5672;" + _AMQP + _PASSWORD + "@h2", _PASSWORD
                    ),
                    _PW,
                    control=True,
                ),
                Form(
                    "digits-and-a-hyphen-control",
                    _again(_url("postgres", "2024-Spring", "db.example.com/app"), "2024-Spring"),
                    ("2024spring",),
                    control=True,
                ),
                Form(
                    "joined-list-control",
                    _again("amqp://guest@h1.example.org_" + _AMQP + _PASSWORD + "@h2", _PASSWORD),
                    _PW,
                    control=True,
                ),
                Form(
                    "smb-domain-control",
                    _again("smb://CORP;ana:" + _PASSWORD + "@fs.example.org/share", _PASSWORD),
                    _PW,
                    control=True,
                ),
                Form(
                    "query-key-control",
                    _again("GET https://api.example.com/v1/items?api_key=" + _HEX + "&q=x", _HEX),
                    _HEX_PW,
                    control=True,
                ),
            ),
        ),
        Candidate(
            "secret-named-in-text",
            "a password, key or token after the name of its field in a text: a connection "
            "string, an environment line, YAML, INI, JSON text, a header, a query, a command",
            (
                Form("ado-net", _ADO + "Password=" + _PASSWORD + ";", _PW),
                Form("ado-net-quoted", _ADO + "Password='" + _PASSWORD + "';", _PW),
                Form("odbc", "Driver={PostgreSQL};Server=db;Uid=app;Pwd=" + _PASSWORD + ";", _PW),
                Form("env", "DB_HOST=db.example.com\nDB_PASSWORD=" + _PASSWORD + "\n", _PW),
                Form("env-quoted", 'export API_KEY="' + _HEX + '"', _HEX_PW),
                Form("yaml", "database:\n  user: app\n  password: " + _PASSWORD + "\n", _PW),
                Form("ini", "[db]\nhost = db.example.com\npassword = " + _PASSWORD + "\n", _PW),
                Form("json-text", '{"user": "app", "password": "' + _PASSWORD + '"}', _PW),
                Form("authorization-token", "Authorization: Token " + _HEX, _HEX_PW),
                Form("api-key-header", "X-API-Key: " + _HEX, _HEX_PW),
                Form("oauth-answer", _OAUTH, _HEX_PW),
                Form("query", "GET /v1/items?page=2&api_key=" + _HEX + "&q=x", _HEX_PW),
                Form("cli", "mysql -h db.example.com -u app --password=" + _PASSWORD, _PW),
                Form("python", 'connect(host="db", user="app", password="' + _PASSWORD + '")', _PW),
                Form("xml", "<user>app</user><password>" + _PASSWORD + "</password>", _PW),
                Form(
                    "url-control",
                    _url("postgres", _PASSWORD, "db.example.com/app"),
                    _PW,
                    control=True,
                ),
                Form("token-control", "OPENAI_API_KEY=" + _token(""), _TOKEN, control=True),
            ),
        ),
        Candidate(
            "secret-under-a-key",
            "a password, key or token as the value of an object key that names it",
            (
                Form("mixed", _PASSWORD, _PW),
                Form("short", "Kd9" + "xP2q", ("kd9xp2q",)),
                Form("letters", "tangerine" + "harbor", ("tangerineharbor",)),
                Form("passphrase", "violet tangerine harbor 42", ("violettangerineharbor",)),
                Form("hex", _HEX, _HEX_PW),
                Form("uuid", "3f2b9c1e-7a4d-4e8b-9c2f-1a2b3c4d5e6f", ("3f2b9c1e7a4d4e8b",)),
                Form("token-control", _token(""), _TOKEN, control=True),
            ),
            places=OBJECT_PLACES,
            keys=SECRET_KEYS,
            shapes=("flat", "nested"),
        ),
        Candidate(
            "secret-in-xml",
            "a password in an XML element with attributes, a namespace prefix or a CDATA "
            "section, or named by a key or name attribute",
            (
                Form("attributes", '<password type="string">' + _PASSWORD + "</password>", _PW),
                Form("prefix", "<ns:password>" + _PASSWORD + "</ns:password>", _PW),
                Form(
                    "ws-security",
                    '<wsse:Password Type="' + _WSSE_TYPE + '">' + _PASSWORD + "</wsse:Password>",
                    _PW,
                ),
                Form("cdata", "<password><![CDATA[" + _PASSWORD + "]]></password>", _PW),
                Form("app-settings", '<add key="DbPassword" value="' + _PASSWORD + '" />', _PW),
                Form("property", '<property name="password" value="' + _PASSWORD + '"/>', _PW),
                Form(
                    "hibernate",
                    '<property name="hibernate.connection.password">' + _PASSWORD + "</property>",
                    _PW,
                ),
                Form("java-properties", '<entry key="db.password">' + _PASSWORD + "</entry>", _PW),
                Form(
                    "element-control", "<password>" + _PASSWORD + "</password>", _PW, control=True
                ),
            ),
        ),
        Candidate(
            "letters-after-an-authorization-name",
            "a credential of letters only after an Authorization name in a text, after a "
            "scheme word or alone, quoted or not",
            (
                Form("unquoted", "Authorization: Token " + _LETTERS, _LETTERS_PW),
                Form("unquoted-16", "Authorization: ApiKey " + _LETTERS[:16], _LETTERS16_PW),
                Form("quoted", '{"Authorization": "Token ' + _LETTERS + '"}', _LETTERS_PW),
                Form("quoted-short", '{"Authorization": "Token ' + _SHORT + '"}', _SHORT_PW),
                Form("alone", "Authorization: " + _LETTERS, _LETTERS_PW),
                Form("alone-quoted", '{"Authorization": "' + _LETTERS + '"}', _LETTERS_PW),
                # Below 16 letters an unquoted credential stays: slice 45's decision 2.
                Form("unquoted-short", "Authorization: Token " + _SHORT, _SHORT_PW),
                Form("hex-control", "Authorization: Token " + _HEX, _HEX_PW, control=True),
            ),
        ),
        Candidate(
            "letters-under-an-authorization-key",
            "a credential of letters only under an Authorization key, after a scheme word or alone",
            (
                Form("token", "Token " + _LETTERS, _LETTERS_PW),
                Form("api-key", "ApiKey " + _LETTERS, _LETTERS_PW),
                Form("short", "Token " + _SHORT, _SHORT_PW),
                Form("alone", _LETTERS, _LETTERS_PW),
                Form("hex-control", "Token " + _HEX, _HEX_PW, control=True),
            ),
            places=OBJECT_PLACES,
            keys=("Authorization", "proxy_authorization"),
            shapes=("flat", "nested"),
        ),
        Candidate(
            "ssn-key-in-another-form",
            "a US SSN without hyphens under a key that names an SSN in another form: an "
            "invisible character, full-width or bold letters, or an escape inside it",
            _SSN_FORMS,
            places=OBJECT_PLACES,
            keys=_SSN_KEYS_IN_ANOTHER_FORM,
            shapes=("flat", "nested"),
        ),
        Candidate(
            "secret-key-in-another-form",
            "a password, key or token under a key that names it in another form: an invisible "
            "character, full-width or bold letters, or an escape inside it",
            (
                Form("mixed", _PASSWORD, _PW),
                Form("letters", "tangerine" + "harbor", ("tangerineharbor",)),
                Form("hex", _HEX, _HEX_PW),
                Form("token-control", _token(""), _TOKEN, control=True),
            ),
            places=OBJECT_PLACES,
            keys=_SECRET_KEYS_IN_ANOTHER_FORM,
            shapes=("flat", "nested"),
        ),
        Candidate(
            "key-in-a-schema-value",
            "a value as the key of an object inside the examples, default, enum or const of a "
            "tool schema, or under a key of that object that names an SSN or a secret",
            (
                Form("email-key", {_MAIL: "approved"}, _MAIL_READ),
                Form("dni-key", {"orders": [{dni: 2}]}, _DNI),
                Form("person-key", {"Ana María López": {"vip": True}}, _PERSON),
                Form("ssn-under-a-key", {"ssn": "078051120"}, _SSN),
                Form("password-under-a-key", {"password": _PASSWORD}, _PW),
                Form("email-control", {"mail": _MAIL}, _MAIL_READ, control=True),
            ),
            places=SCHEMA_PLACES,
            schema_keywords=(("examples",), ("default",), ("enum",), ("const",)),
        ),
        Candidate(
            "grammar-and-metadata",
            "a value in the grammar of an OpenAI custom tool, or in Anthropic metadata as a value "
            "or a key",
            (
                Form("email", _MAIL, _MAIL_READ),
                Form("card", card, _CARD),
                Form("dni", dni, _DNI),
                Form("person", "Ana María López", _PERSON),
                Form("email-key", {_MAIL: "x"}, _MAIL_READ),
                Form("control", _MAIL, _MAIL_READ, control=True),
            ),
            places=(*GRAMMAR_PLACES, "anthropic-metadata"),
            control_places=("openai-metadata",),
        ),
        Candidate(
            "query-string",
            "a value in the query string of the request",
            (
                Form("email", _MAIL, _MAIL_READ),
                Form("card", card, _CARD),
                Form("person", "Ana María López", _PERSON),
                Form("control", _MAIL, _MAIL_READ, control=True),
            ),
            places=QUERY_PLACES,
            control_places=("openai-text", "anthropic-text"),
        ),
        Candidate(
            "backslash-before-punctuation",
            "a value with a backslash before its punctuation or its spaces, as Markdown converters "
            "and shells write it, or named by a word written so",
            (
                *_backslashed("email-underscore", "vidal_ortiz@example.org", "_", _UNDERSCORED),
                *_backslashed("email-at-and-dots", _MAIL, "@.", _MAIL_READ),
                *_backslashed("email-plus", "ana.vidal+crm@example.org", "+", _MAIL_READ),
                *_backslashed("ssn", ssn, "-", _SSN),
                *_backslashed("card-hyphens", card.replace(" ", "-"), "-", _CARD),
                *_backslashed("card-spaces", card, " ", _CARD),
                *_backslashed("iban", iban.replace(" ", "-"), "-", _IBAN),
                *_backslashed("dni", "12345678-Z", "-", _DNI),
                *_backslashed("phone", "(415) 555-2671", "()-", ("5552671",)),
                *_backslashed("ip-address", "192.0.2.44", ".", ("192.0.2.44",)),
                *_backslashed("person-path", "/home/Ana María López/a.txt", " ", _PERSON),
                *_backslashed("organisation", "Logística Norte Sur S.L.", ".", _ORG),
                *_backslashed("token", "ghp_" + "Ab1x" * 9, "_", _TOKEN),
                *_backslashed("password-name", f"api_key: {_PASSWORD}", "_", _PW),
                Form(
                    "email-in-a-json-text",
                    json.dumps({"to": _escaped("vidal_ortiz@example.org", "_@.")}),
                    _UNDERSCORED,
                ),
            ),
        ),
        Candidate(
            "markdown-emphasis",
            "a dictionary term, an email or an IPv6 address between the _ of Markdown's "
            "emphasis, or next to a _ that is no part of it",
            (
                *_both("person", "Ana María López", "_Ana María López_", _PERSON),
                Form("person-bold", "__Ana María López__", _PERSON),
                Form("person-opens", "Ask _Ana María López or her team_ now.", _PERSON),
                Form("person-closes", "_Ask Ana María López_ now.", _PERSON),
                Form("person-fill-in", "Name: ______Ana María López______", _PERSON),
                *_both(
                    "organisation", "Logística Norte Sur S.L.", "_Logística Norte Sur S.L._", _ORG
                ),
                *_both("one-word", "Quintanova", "Ask _Quintanova_ now.", _QUINTANOVA),
                *_both("email", _MAIL, f"_{_MAIL}_", _MAIL_READ),
                Form("email-bold", f"__{_MAIL}__", _MAIL_READ),
                Form("email-closes", f"_Write to {_MAIL}_", _MAIL_READ),
                Form("email-file-name", f"{_MAIL}_2024.mbox", _MAIL_READ),
                Form("emails-joined", f"quilezana@example.org_{_MAIL}", ("quilezana", *_MAIL_READ)),
                *_both("ipv6", _IPV6, f"_{_IPV6}_", (_IPV6,)),
                Form("person-stars", "**Ana María López**", _PERSON, control=True),
                Form("email-stars", f"*{_MAIL}*", _MAIL_READ, control=True),
            ),
        ),
        Candidate(
            "secret-with-markdown-marks",
            "a password or a key whose name or value has Markdown's marks of emphasis or code, or "
            "after a name of two words (API key)",
            (
                *_both(
                    "bold-colon-in", f"Password: {_PASSWORD}", f"**Password:** {_PASSWORD}", _PW
                ),
                Form("bold-colon-out", f"**Password**: {_PASSWORD}", _PW),
                Form("italic", f"*Password*: {_PASSWORD}", _PW),
                Form("italic-underscore", f"_Password:_ {_PASSWORD}", _PW),
                Form("bold-words", f"**Database password:** {_PASSWORD}", _PW),
                Form("name-in-code", f"`DB_PASSWORD`: {_PASSWORD}", _PW),
                Form("value-in-code", f"password: `{_PASSWORD}`", _PW),
                Form("both-in-code", f"- `password`: `{_PASSWORD}`", _PW),
                Form("bold-and-code", f"- **Password:** `{_PASSWORD}`", _PW),
                Form("code-with-symbols", f"**Password:** `{_SYMBOLS}`", _SYMBOLS_PW),
                Form("assignment", f"**DB_PASSWORD**={_PASSWORD}", _PW),
                Form("two-words", f"API key: {_PASSWORD}", _PW),
                Form("two-words-bold", f"- **Secret key**: `{_PASSWORD}`", _PW),
            ),
        ),
        Candidate(
            "value-cut-by-another",
            "a value that another one cuts: a card or a dictionary term that a term crosses, an IP "
            "address a card runs into, a phone number after a placeholder, a password known from "
            "another line that an address crosses",
            (
                *_both(
                    "term-card", "Lote 7: 4111 1111 1111 1111", "Lote 4111 1111 1111 1111", _CARD
                ),
                *_both(
                    "term-term",
                    "Ana María López y López Vidal Asesores",
                    "Ana María López Vidal Asesores",
                    ("anamaría", "vidalasesores"),
                ),
                *_both(
                    "card-ip",
                    "4111 1111 1111 1111, 192.0.2.44",
                    "4111 1111 1111 1111 192.0.2.44",
                    ("0.2.44", *_CARD),
                ),
                *_both(
                    "placeholder-phone",
                    "[EMAIL_1], (415) 555-2671",
                    "[EMAIL_1] (415) 555-2671",
                    ("5552671",),
                ),
                *_both(
                    "password-address",
                    f'password: "{_CROSSED}"\nref {_CROSSED} x@example.org',
                    f'password: "{_CROSSED}"\nref {_CROSSED}.x@example.org',
                    _CROSSED_READ,
                ),
                Form(
                    "address-password",
                    f'password: "{_CROSSED}"\nref x@example.org.{_CROSSED}',
                    _CROSSED_READ,
                ),
            ),
        ),
        Candidate(
            "secret-in-a-markdown-table",
            "a password in a Markdown table, in the cell after its name or under a column it names",
            (
                Form("control", f"Password: {_PASSWORD}", _PW, control=True),
                Form("row", f"| User | ana |\n| Password | {_PASSWORD} |", _PW),
                Form("row-in-code", f"| `password` | `{_PASSWORD}` |", _PW),
                Form("column", f"| User | Password |\n|---|---|\n| ana | {_PASSWORD} |", _PW),
            ),
        ),
    )


# Secret-shaped values are assembled at run time, so that no credential-like literal exists in
# the source tree (docs/plan/README.md, "Secrets").
_PEM_HEAD, _PEM_TAIL = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASC", "BKcwggSjAgEAAoIBAQC7"
_LOCAL = ("ana.ortiz",)
_PEM_BODY = (_PEM_HEAD.casefold(),)
_TOKEN = ("ab1xab1xab1x",)
_SIGNED = "Ana María López, de Quintanova."
_QUINTANOVA = ("quintanova",)


def _pem_key(body: str) -> str:
    return "-----BEGIN " + "PRIVATE KEY-----\n" + body + "\n-----END " + "PRIVATE KEY-----"


def _token(middle: str) -> str:
    return "sk-" + middle + "Ab1x" * 6


_CARD = ("111111111111",)
_CROSSED = "Zq7v:" + "Px3L"
_CROSSED_READ = ("zq7v", "px3l")
_MAIL = "ana.vidal@example.org"
_MAIL_READ = ("ana.vidal",)
_UNDERSCORED = ("vidal_ortiz",)
# A synthetic password, assembled so that no URL with credentials is written in the source.
_PASSWORD = "Zq7v" + "Px3L" + "m9Kd"
_PW = ("zq7vpx3lm9kd",)
# What a password cut at its first character outside an email address's local part leaves.
_PW8 = ("zq7vpx3l",)
_BEARER = _PASSWORD + "Ab1x" * 3
# A generated password: what an unquoted value stops at stands between its letters.
_SYMBOLS = "G7#kPz" + "&2m,Qx" + "(9Tw"
_SYMBOLS_PW = (_SYMBOLS.casefold(), "2m,qx", "9tw")
_IPV6 = "2001:db8::8a2e:370:7334"
_API = "https://api.example.com/v1"


def _stripe(prefix: str) -> str:
    return prefix + "51H" + "Ab1x" * 6


def _google() -> str:
    """The shape of the example key on Google Cloud's API keys page: 39 characters."""
    return "AI" + "za" + "Sy" + "Ab1x" * 8 + "_"


def _url(scheme: str, password: str, rest: str) -> str:
    return "DATABASE_URL=" + scheme + "://app:" + password + "@" + rest


_USER_EMAIL = "ana.vidal" + "@" + "example.org:"
_AMQP = "amqp://app:"
_OTHER = "Xr4w" + "Nq8T" + "b2Hs"
_OTHER_PW = ("xr4wnq8tb2hs",)
# A password with a #, a / or a ? written unescaped, which a URL parser would cut.
_HASH, _SLASH, _QUESTION = ("Zq7vPx3L" + mark + "m9Kd" for mark in "#/?")


def _again(url: str, password: str) -> str:
    """A URL, then its password alone on the next line, as an error message repeats it."""
    return url + "\nAuthentication failed for password " + password + " (code 28P01)"


def _basic() -> str:
    return base64.b64encode(b"deploy:" + _PASSWORD.encode()).decode()


_ADO = "Server=db.example.com;Database=app;User Id=app;"
# Forty hexadecimal digits, the shape of a Django REST framework token.
_HEX = "9f3c" * 10
_HEX_PW = ("9f3c9f3c9f3c",)
_OAUTH = json.dumps({"access_token": _HEX, "token_type": "Bearer", "expires_in": 3600})
# A credential of letters only (slice 45): twenty letters, sixteen of them, and eight.
_LETTERS = "AbCdEf" + "GhIjKlMnOpQrSt"
_LETTERS_PW = ("abcdefghijklmnopqrst",)
_LETTERS16_PW = ("abcdefghijklmnop",)
_SHORT = "AbCd" + "EfGh"
_SHORT_PW = ("abcdefgh",)
# WS-Security's password type: a long URI ending in `#PasswordText`, on a synthetic host.
_WSSE_TYPE = "http://docs.example.org/wss/2004/01/username-token-profile-1.0#PasswordText"
SECRET_KEYS = (
    "password", "db_password", "adminPassword", "DB_PASSWORD", "passwd", "pwd", "api_key",
    "apiKey", "x-api-key", "client_secret", "secret", "access_token", "refresh_token", "token",
    "auth_token", "private_key", "secret_access_key",
)  # fmt: skip


_BASIC = (_basic()[:16].casefold(),)

_FULL_WIDTH = str.maketrans({chr(code): chr(code + 0xFEE0) for code in range(0x21, 0x7F)})
_BOLD = str.maketrans(
    {
        **{chr(ord("A") + index): chr(0x1D400 + index) for index in range(26)},
        **{chr(ord("a") + index): chr(0x1D41A + index) for index in range(26)},
    }
)


def _key_forms(key: str, split: int) -> tuple[str, ...]:
    """The key in the forms the engine reads in a text (architecture 4.6): an invisible
    character before its character at `split`, full-width or bold letters, and that character
    as a percent escape, an HTML character reference, a JSON escape that the request's own
    JSON does not decode, or a percent-encoded invisible character before it."""
    head, char, tail = key[:split], key[split], key[split + 1 :]
    return (
        head + _ZWSP + char + tail,
        head + _SHY + char + tail,
        key.translate(_FULL_WIDTH),
        key.translate(_BOLD),
        f"{head}%{ord(char):02X}{tail}",
        f"{head}&#{ord(char)};{tail}",
        f"{head}{chr(92)}u{ord(char):04x}{tail}",
        f"{head}%E2%80%8B{char}{tail}",
    )


_SSN_KEYS_IN_ANOTHER_FORM = tuple(
    form
    for key, split in (("ssn", 1), ("customer_ssn", 10), ("socialSecurityNumber", 3))
    for form in _key_forms(key, split)
)
_SECRET_KEYS_IN_ANOTHER_FORM = tuple(
    form
    for key, split in (("password", 4), ("api_key", 3), ("client_secret", 9))
    for form in _key_forms(key, split)
)


CANDIDATES: dict[str, Candidate] = {candidate.name: candidate for candidate in _candidates()}


# --- Running ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Outcome:
    """What one request did: the gateway's status, whether it reached the upstream and whether
    the upstream body still lets a reader recover the value."""

    case: Case
    status: int
    forwarded: bool
    readable: bool

    @property
    def leaked(self) -> bool:
        """The value reached the upstream in a form a reader recovers."""
        return self.forwarded and self.readable

    @property
    def rejected(self) -> bool:
        """The gateway sent nothing upstream."""
        return not self.forwarded


def settings_for(directory: Path, *, ml: bool) -> Settings:
    """The probe's settings: default rules, the synthetic dictionary, the ML layer if asked."""
    terms = [{"term": term, "type": kind} for term, kind in TERMS]
    (directory / "dictionary.yaml").write_text(
        yaml.safe_dump({"terms": terms}, allow_unicode=True), encoding="utf-8"
    )
    detection = {"dictionary": {"files": ["dictionary.yaml"]}, "ml": {"enabled": ml}}
    path = directory / "aliasgate.yaml"
    path.write_text(yaml.safe_dump({"detection": detection}), encoding="utf-8")
    return load_settings(path, env={})


def _openai_answer(request: httpx.Request) -> httpx.Response:
    message = {"role": "assistant", "content": "ok"}
    choice = {"index": 0, "message": message, "finish_reason": "stop"}
    return httpx.Response(200, json={"id": "x", "object": "chat.completion", "choices": [choice]})


def _anthropic_answer(request: httpx.Request) -> httpx.Response:
    body = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "content": [{"type": "text", "text": "ok"}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
    return httpx.Response(200, json=body)


def _sent(case: Case, request: httpx.Request) -> bool:
    """Whether the value can be read in the body or the query string of an upstream request."""
    query = json.dumps(request.url.query.decode("ascii")).encode()
    return recoverable(case.fragments, request.content) or recoverable(case.fragments, query)


async def run(
    selected: Sequence[Case], settings: Settings, pseudonymizer: Pseudonymizer
) -> list[Outcome]:
    """Send every case through one in-process gateway with both upstreams mocked."""
    openai = settings.upstreams.openai.base_url
    anthropic = settings.upstreams.anthropic.base_url
    outcomes = []
    with respx.mock(assert_all_called=False, assert_all_mocked=True) as mock:
        routes = {
            "openai": mock.post(f"{openai}{CHAT}").mock(side_effect=_openai_answer),
            "anthropic": mock.post(f"{anthropic}{MESSAGES}").mock(side_effect=_anthropic_answer),
        }
        paths = {"openai": CHAT, "anthropic": MESSAGES}
        async with httpx.AsyncClient() as http_client:
            app = create_app(settings, pseudonymizer=pseudonymizer, http_client=http_client)
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://probe.test") as gw:
                for case in selected:
                    route = routes[case.route]
                    before = route.call_count
                    target = paths[case.route] + (f"?{case.query}" if case.query else "")
                    response = await gw.post(target, json=case.body)
                    forwarded = route.call_count > before
                    readable = forwarded and _sent(case, route.calls.last.request)
                    outcomes.append(Outcome(case, response.status_code, forwarded, readable))
    return outcomes


# --- Counting and the report --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Counts:
    """Requests, how many leaked the value and how many the gateway rejected."""

    requests: int
    leaked: int
    rejected: int


def count(outcomes: Iterable[Outcome]) -> Counts:
    """Tally a group of outcomes."""
    items = list(outcomes)
    return Counts(
        len(items),
        sum(outcome.leaked for outcome in items),
        sum(outcome.rejected for outcome in items),
    )


@dataclass(frozen=True, slots=True)
class Summary:
    """One candidate's counts: per place for the forms under test, in total, and for controls."""

    candidate: str
    places: dict[str, Counts]
    total: Counts
    controls: Counts


def summarize(candidate: str, outcomes: Sequence[Outcome]) -> Summary:
    """Group one candidate's outcomes by place, in the order the places first appear."""
    own = [outcome for outcome in outcomes if outcome.case.candidate == candidate]
    tested = [outcome for outcome in own if not outcome.case.control]
    places = dict.fromkeys(outcome.case.place for outcome in tested)
    return Summary(
        candidate,
        {place: count(o for o in tested if o.case.place == place) for place in places},
        count(tested),
        count(outcome for outcome in own if outcome.case.control),
    )


def render(summary: Summary, title: str) -> str:
    """A plain-text table of one summary."""
    lines = [f"{summary.candidate}: {title}"]
    lines.append(f"  {'place':<28}{'leaked':>8}{'of':>8}{'rejected':>10}")
    rows = [*summary.places.items(), ("total", summary.total), ("controls", summary.controls)]
    for name, counts in rows:
        lines.append(f"  {name:<28}{counts.leaked:>8}{counts.requests:>8}{counts.rejected:>10}")
    return "\n".join(lines)


def as_json(summary: Summary) -> dict[str, Any]:
    """A summary as plain JSON data."""

    def plain(counts: Counts) -> dict[str, int]:
        return {"leaked": counts.leaked, "requests": counts.requests, "rejected": counts.rejected}

    return {
        "candidate": summary.candidate,
        "places": {place: plain(counts) for place, counts in summary.places.items()},
        "total": plain(summary.total),
        "controls": plain(summary.controls),
    }


def probe(names: Sequence[str], settings: Settings, pseudonymizer: Pseudonymizer) -> list[Summary]:
    """Run the named candidates through one gateway and summarize each."""
    selected = [case for name in names for case in cases(CANDIDATES[name])]
    outcomes = asyncio.run(run(selected, settings, pseudonymizer))
    return [summarize(name, outcomes) for name in names]


def main(argv: list[str] | None = None) -> int:
    """Run the command line; exit 0 when every control was replaced, 1 otherwise or when the
    gateway cannot be built, 2 on a usage error."""
    parser = argparse.ArgumentParser(prog="leak_probe", description=__doc__.splitlines()[0])
    parser.add_argument("candidates", nargs="*", help="candidates to run (default: all)")
    parser.add_argument("--ml", action="store_true", help="also run the ML layer")
    parser.add_argument("--list", action="store_true", help="list the candidates and exit")
    parser.add_argument("--json", action="store_true", help="print JSON instead of tables")
    args = parser.parse_args(argv)
    if args.list:
        for candidate in CANDIDATES.values():
            print(f"{candidate.name}: {candidate.summary}")
        return 0
    names: list[str] = args.candidates or list(CANDIDATES)
    unknown = [name for name in names if name not in CANDIDATES]
    if unknown:
        parser.error(f"unknown candidate: {', '.join(unknown)} (see --list)")
    # Rejections log an error line each (counts only); keep the report readable.
    logger = logging.getLogger("aliasgate")
    level = logger.level
    logger.setLevel(logging.CRITICAL)
    try:
        with tempfile.TemporaryDirectory(prefix="leak-probe-") as directory:
            settings = settings_for(Path(directory), ml=args.ml)
            try:
                pseudonymizer = build_pseudonymizer(settings)
            except RuntimeError as exc:
                print(f"leak_probe: cannot build the gateway: {exc}", file=sys.stderr)
                return 1
            summaries = probe(names, settings, pseudonymizer)
    finally:
        logger.setLevel(level)
    if args.json:
        print(json.dumps([as_json(summary) for summary in summaries], indent=2))
    else:
        titles = {name: CANDIDATES[name].summary for name in names}
        print("\n\n".join(render(summary, titles[summary.candidate]) for summary in summaries))
    broken = [summary.candidate for summary in summaries if summary.controls.leaked]
    if broken:
        print(f"leak_probe: a control leaked in {', '.join(broken)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
