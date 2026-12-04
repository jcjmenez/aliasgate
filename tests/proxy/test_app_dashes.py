"""Values whose groups are joined by a Unicode hyphen or a dash, through the gateway, on both
routes (slice 30).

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
from urllib.parse import unquote

import httpx
import pytest
import respx
import yaml
from payloads import CHAT, OPENAI, ClientFactory

from aliasgate.config import Settings, load_settings
from aliasgate.placeholders import TOLERANT

ANTHROPIC = "https://api.anthropic.com"
MESSAGES = "/v1/messages"

TERMS = [
    {"term": "Ana-María López", "type": "PERSON"},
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
# references and percent escapes decoded, then every whitespace, hyphen, dash and soft hyphen
# removed and the text case-folded.
_JSON_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})")
_IGNORED = {
    chr(code)
    for code in range(0x110000)
    if unicodedata.category(chr(code)) == "Pd" or chr(code).isspace()
} | {"\u2212", "\u00ad"}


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


# (id, value written with "-", fragments that alone identify it, read as _readable reads)
VALUES = [
    ("ssn", "078-05-1120", ("078051120",)),
    ("card", "4111-1111-1111-1111", ("4111111111111111",)),
    ("iban", "ES91-2100-0418-4502-0005-1332", ("210004184502",)),
    ("dni", "12345678-Z", ("12345678z",)),
    ("nie", "X-1234567-L", ("x1234567l",)),
    ("cif", "A-58818501", ("a58818501",)),
    ("phone", "+34-612-345-678", ("612345678",)),
    ("person", "Ana-María López", ("anamaría",)),
    ("organisation", "Logística Norte-Sur S.L.", ("nortesur",)),
    ("email", "ana-maría.lópez@example.org", ("anamaría.l", "ana[email_")),
]


def _contact(value: str) -> str:
    return f"Contacto: {value}"


# (id, the character that replaces each "-", how the text writes the value with it)
WAYS: list[tuple[str, str, Callable[[str], str]]] = [
    ("hyphen-minus", "-", _contact),
    ("hyphen", "\u2010", _contact),
    ("non-breaking-hyphen", "\u2011", _contact),
    ("figure-dash", "\u2012", _contact),
    ("en-dash", "\u2013", _contact),
    ("em-dash", "\u2014", _contact),
    ("minus-sign", "\u2212", _contact),
    ("small-hyphen-minus", "\ufe63", _contact),
    ("full-width-hyphen-minus", "\uff0d", _contact),
    ("named-reference", "\u2013", lambda v: f"<p>{v.replace(chr(0x2013), '&ndash;')}</p>"),
    ("decimal-reference", "\u2011", lambda v: f"<p>{v.replace(chr(0x2011), '&#8209;')}</p>"),
    ("json-escape", "\u2011", lambda v: json.dumps({"contact": v})),
    ("glued-hyphen-minus", "-", lambda v: f"Ref-{v}-ok"),
    ("glued-en-dash", "\u2013", lambda v: f"Ref\u2013{v}\u2013ok"),
    ("soft-hyphen", "\u00ad", _contact),
]

# Decision 1 of the slice: the email rule reads the hyphens but not the dashes. Slice 31 removes
# the soft hyphen, so an SSN written with it reads as a bare SSN without a keyword nearby, and
# `Ana-María` and `Norte-Sur` as words written together.
FORWARDED = {
    (way, "email")
    for way in (
        "figure-dash",
        "en-dash",
        "em-dash",
        "minus-sign",
        "named-reference",
        "glued-en-dash",
    )
} | {("soft-hyphen", name) for name in ("ssn", "person", "organisation")}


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


def _written(way: str, value: str) -> tuple[str, str]:
    """The text that writes `value` in `way`, and the value as the answer restores it."""
    char, write = next((c, w) for name, c, w in WAYS if name == way)
    dashed = value.replace("-", char)
    return write(dashed), dashed


PLACEMENTS = [
    pytest.param(route, way, value, fragments, id=f"{way}-{name}-{route}")
    for way, _, _ in WAYS
    for name, value, fragments in VALUES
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


@pytest.mark.parametrize(("route", "way", "value", "fragments"), PLACEMENTS)
async def test_a_value_joined_by_a_hyphen_or_a_dash_does_not_reach_the_upstream(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    route: str,
    way: str,
    value: str,
    fragments: tuple[str, ...],
) -> None:
    text, restored = _written(way, value)
    async with make_client() as client:
        for user, tool in (("Summarise the page.", text), (f"Summarise this: {text}", None)):
            response, sent = await _send(client, upstream, route, user, tool)
            assert response.status_code == 200
            assert not _reaches(fragments, sent)
            assert restored in _answer(route, response)


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(("way", "name"), sorted(FORWARDED))
async def test_an_email_with_a_dash_inside_and_a_soft_hyphen_are_sent(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str, way: str, name: str
) -> None:
    value, fragments = next((v, f) for n, v, f in VALUES if n == name)
    text, _ = _written(way, value)
    async with make_client() as client:
        response, sent = await _send(client, upstream, route, f"Summarise: {text}", None)
    assert response.status_code == 200
    assert _reaches(fragments, sent)


@pytest.mark.parametrize("route", ROUTES)
async def test_a_term_written_with_another_dash_in_an_unread_field_fails_the_leak_audit(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str
) -> None:
    path, body = ROUTES[route]("Write to Ana-María López.", None)
    async with make_client() as client:
        response = await client.post(path, json={**body, "x_note": "Ana\u2013María López"})
    assert response.status_code == 500
    assert "leak_audit_failed" in response.text  # the code, or Anthropic's message
    assert not upstream.calls


@pytest.mark.ml
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("way", [name for name, _, _ in WAYS if name != "soft-hyphen"])
async def test_with_the_ml_layer_a_person_or_an_ssn_joined_by_a_dash_does_not_reach_the_upstream(
    make_client: ClientFactory, upstream: respx.MockRouter, tmp_path: Path, route: str, way: str
) -> None:
    pytest.importorskip("gliner")
    async with make_client(_config(tmp_path, ml=True)) as client:
        for name, value, fragments in VALUES:
            if name not in ("person", "ssn"):
                continue
            text, _ = _written(way, value)
            for user, tool in (("Summarise the page.", text), (f"Summarise this: {text}", None)):
                response, sent = await _send(client, upstream, route, user, tool)
                assert response.status_code == 200, (way, name)
                assert not _reaches(fragments, sent), (way, name)
