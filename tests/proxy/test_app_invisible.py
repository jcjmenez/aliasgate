"""Values with an invisible character inside, through the gateway, on both routes (slice 31).

Each value is written in each way of the reproduction in the slice file, once as a tool result
and once pasted into the user message. The upstream answer echoes every placeholder it received.
"""

import html
import json
import re
import unicodedata
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

import httpx
import pytest
import respx
import yaml
from payloads import CHAT, OPENAI, ClientFactory

from aliasgate.config import Settings, load_settings
from aliasgate.placeholders import TOLERANT
from test_invisible import REPRODUCED

ANTHROPIC = "https://api.anthropic.com"
MESSAGES = "/v1/messages"

TERMS = [
    {"term": "Ana María López", "type": "PERSON"},
    {"term": "Logística Norte-Sur S.L.", "type": "ORG"},
]


def _config(tmp_path: Path, *, ml: bool = False) -> Settings:
    (tmp_path / "dictionary.yaml").write_text(
        yaml.safe_dump({"terms": TERMS}, allow_unicode=True), encoding="utf-8"
    )
    config = {"detection": {"dictionary": {"files": ["dictionary.yaml"]}, "ml": {"enabled": ml}}}
    path = tmp_path / "aliasgate.yaml"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    return load_settings(path, env={})


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Default settings plus the dictionary of the reproduction."""
    return _config(tmp_path)


@pytest.fixture
def upstream() -> Iterator[respx.MockRouter]:
    """Both mocked APIs, answering with every placeholder they received."""
    with respx.mock(assert_all_called=False) as mock:
        mock.post(f"{OPENAI}{CHAT}").mock(side_effect=_echo_openai)
        mock.post(f"{ANTHROPIC}{MESSAGES}").mock(side_effect=_echo_anthropic)
        yield mock


def _placeholders(request: httpx.Request) -> str:
    found = (match.group() for match in TOLERANT.finditer(request.content.decode()))
    return " | ".join(dict.fromkeys(p for p in found if "LITERAL" not in p))


def _echo_openai(request: httpx.Request) -> httpx.Response:
    message = {"role": "assistant", "content": f"Seen: {_placeholders(request)}"}
    choice = {"index": 0, "message": message, "finish_reason": "stop"}
    return httpx.Response(200, json={"id": "x", "object": "chat.completion", "choices": [choice]})


def _echo_anthropic(request: httpx.Request) -> httpx.Response:
    body = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "content": [{"type": "text", "text": f"Seen: {_placeholders(request)}"}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
    return httpx.Response(200, json=body)


# An independent reading of what the provider's model could read: JSON escapes, character
# references and percent escapes decoded, then every whitespace, hyphen, dash, format character,
# combining mark and Hangul filler removed, and the text case-folded. The values are written
# composed, so removing combining marks loses none of their letters.
_JSON_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})")
_IGNORED = {
    chr(code)
    for code in range(0x110000)
    if unicodedata.category(chr(code)) in ("Pd", "Cf", "Mn") or chr(code).isspace()
} | {"\u2212", "\u115f", "\u1160", "\u3164", "\uffa0"}


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _readable(body: bytes) -> list[str]:
    views = []
    for text in _strings(json.loads(body)):
        for _ in range(3):
            views.append("".join(c for c in text.casefold() if c not in _IGNORED))
            text = unquote(html.unescape(_JSON_ESCAPE.sub(lambda m: chr(int(m[1], 16)), text)))
    return views


def _reaches(fragments: tuple[str, ...], sent: bytes) -> bool:
    return any(fragment in view for view in _readable(sent) for fragment in fragments)


# (id, value, index inside it where a character is inserted, fragments that alone identify it,
# read as _readable reads)
VALUES = [
    ("ssn", "078-05-1120", 5, ("078051120",)),
    ("card", "4111 1111 1111 1111", 7, ("41111111",)),
    ("iban", "ES91 2100 0418 4502 0005 1332", 12, ("210004184502",)),
    ("dni", "12345678Z", 4, ("12345678z",)),
    ("phone", "+34 612 345 678", 6, ("612345678",)),
    ("email", "ana.lopez@example.org", 6, ("ana.lo", "pez@ex")),
    ("person", "Ana María López", 12, ("lópez", "anamaría")),
    ("organisation", "Logística Norte-Sur S.L.", 13, ("nortesur",)),
]


def _contact(value: str) -> str:
    return f"SSN: {value}" if value.startswith("078") else f"Contacto: {value}"


def _inside(char: str) -> Callable[[str, int], str]:
    return lambda value, at: value[:at] + char + value[at:]


def _for_each_separator(char: str) -> Callable[[str, int], str]:
    return lambda value, _: re.sub(r"(?<=\w)[ -](?=\w)", char, value)


def _between_every_character(char: str) -> Callable[[str, int], str]:
    return lambda value, _: char.join(value)


# (id, how the value is written with the character, how the text holds that)
WAYS: list[tuple[str, Callable[[str, int], str], Callable[[str], str]]] = [
    *((f"inside-U+{ord(c):04X}", _inside(c), _contact) for c in REPRODUCED),
    ("soft-hyphen-for-each-space", _for_each_separator("\u00ad"), _contact),
    ("zero-width-space-for-each-space", _for_each_separator("\u200b"), _contact),
    ("zero-width-space-between-every-character", _between_every_character("\u200b"), _contact),
    ("soft-hyphen-between-every-character", _between_every_character("\u00ad"), _contact),
    (
        "named-reference",
        _inside("\u00ad"),
        lambda v: f"<p>{_contact(v).replace(chr(0xAD), '&shy;')}</p>",
    ),
    (
        "decimal-reference",
        _inside("\u200b"),
        lambda v: f"<p>{_contact(v).replace(chr(0x200B), '&#8203;')}</p>",
    ),
    ("json-escape", _inside("\u200b"), lambda v: json.dumps({"contact": _contact(v)})),
    ("percent", _inside("\u200b"), lambda v: f"https://example.com/?q={quote(_contact(v))}"),
]

# An invisible character in place of the space between the words of a term reads as the words
# written together, which the dictionary does not match written plainly either.
FORWARDED = {
    (way, name)
    for way in ("soft-hyphen-for-each-space", "zero-width-space-for-each-space")
    for name in ("person", "organisation")
}


def _openai(user: str, tool: str | None) -> tuple[str, dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "user", "content": user}]
    if tool is not None:
        call = {
            "id": "call_1",
            "type": "function",
            "function": {"name": "fetch", "arguments": "{}"},
        }
        messages += [
            {"role": "assistant", "content": None, "tool_calls": [call]},
            {"role": "tool", "tool_call_id": "call_1", "content": tool},
        ]
    return CHAT, {"model": "gpt-example", "messages": messages}


def _anthropic(user: str, tool: str | None) -> tuple[str, dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "user", "content": user}]
    if tool is not None:
        use = {"type": "tool_use", "id": "toolu_1", "name": "fetch", "input": {}}
        result = {"type": "tool_result", "tool_use_id": "toolu_1", "content": tool}
        messages += [
            {"role": "assistant", "content": [use]},
            {"role": "user", "content": [result]},
        ]
    return MESSAGES, {"model": "claude-example", "max_tokens": 64, "messages": messages}


ROUTES = {"openai": _openai, "anthropic": _anthropic}


def _written(way: str, value: str, at: int) -> tuple[str, str]:
    """The text that writes `value` in `way`, and the value as the answer restores it."""
    change, hold = next((c, h) for name, c, h in WAYS if name == way)
    changed = change(value, at)
    return hold(changed), changed


PLACEMENTS = [
    pytest.param(route, way, value, at, fragments, id=f"{way}-{name}-{route}")
    for way, _, _ in WAYS
    for name, value, at, fragments in VALUES
    for route in ROUTES
    if (way, name) not in FORWARDED
]


async def _send(
    client: httpx.AsyncClient, upstream: respx.MockRouter, route: str, user: str, tool: str | None
) -> tuple[httpx.Response, bytes]:
    path, body = ROUTES[route](user, tool)
    response = await client.post(path, json=body)
    sent = upstream.calls.last.request.content if upstream.calls else b"{}"
    return response, sent


def _answer(route: str, response: httpx.Response) -> str:
    body = response.json()
    if route == "openai":
        return str(body["choices"][0]["message"]["content"])
    return str(body["content"][0]["text"])


@pytest.mark.parametrize(("route", "way", "value", "at", "fragments"), PLACEMENTS)
async def test_a_value_with_an_invisible_character_inside_does_not_reach_the_upstream(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    route: str,
    way: str,
    value: str,
    at: int,
    fragments: tuple[str, ...],
) -> None:
    text, restored = _written(way, value, at)
    async with make_client() as client:
        for user, tool in (("Summarise the page.", text), (f"Summarise this: {text}", None)):
            response, sent = await _send(client, upstream, route, user, tool)
            assert response.status_code == 200
            assert not _reaches(fragments, sent)
            assert restored in _answer(route, response)


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(("way", "name"), sorted(FORWARDED))
async def test_a_term_with_an_invisible_character_for_each_space_is_sent(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str, way: str, name: str
) -> None:
    value, at, fragments = next((v, a, f) for n, v, a, f in VALUES if n == name)
    text, _ = _written(way, value, at)
    async with make_client() as client:
        response, sent = await _send(client, upstream, route, f"Summarise: {text}", None)
    assert response.status_code == 200
    assert _reaches(fragments, sent)


@pytest.mark.parametrize("route", ROUTES)
async def test_a_term_with_an_invisible_character_in_an_unread_field_fails_the_leak_audit(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str
) -> None:
    path, body = ROUTES[route]("Write to Ana María López.", None)
    async with make_client() as client:
        response = await client.post(path, json={**body, "x_note": "Ana María Ló\u200bpez"})
    assert response.status_code == 500
    assert "leak_audit_failed" in response.text  # the code, or Anthropic's message
    assert not upstream.calls


ML_VALUES = [
    ("ssn", "078-05-1120", 5, ("078051120",)),
    ("ml-person", "Lucía Fernández Gil", 9, ("fernández", "lucía")),
]


@pytest.mark.ml
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("way", [name for name, _, _ in WAYS if "for-each-space" not in name])
async def test_with_the_ml_layer_a_person_or_an_ssn_with_an_invisible_character_is_not_sent(
    make_client: ClientFactory, upstream: respx.MockRouter, tmp_path: Path, route: str, way: str
) -> None:
    pytest.importorskip("gliner")
    async with make_client(_config(tmp_path, ml=True)) as client:
        for name, value, at, fragments in ML_VALUES:
            text, _ = _written(way, value, at)
            for user, tool in (("Summarise the page.", text), (f"Summarise this: {text}", None)):
                response, sent = await _send(client, upstream, route, user, tool)
                assert response.status_code == 200, (way, name)
                assert not _reaches(fragments, sent), (way, name)
