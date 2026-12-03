"""Values written with percent-encoding, HTML character references or Unicode spaces, through
the gateway, on both routes (slice 29).

Each value is written in each way of the reproduction in the slice file, once as a tool result
and once pasted into the user message. The upstream answer echoes every placeholder it received.
"""

import html
import json
import re
import unicodedata
from collections.abc import Callable, Iterator
from html.entities import codepoint2name
from pathlib import Path
from typing import Any
from urllib.parse import quote, quote_plus, unquote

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
    {"term": "José Pérez", "type": "PERSON"},
    {"term": "Ibérica Logística S.L.", "type": "ORG"},
    {"term": "Proyecto Águila", "type": "PROJECT"},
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


# An independent reading of every encoding, to judge what the provider's model could read: the
# standard library's HTML and URL decoders (more lenient than the gateway's), JSON escapes, and
# Unicode spaces as spaces.
_JSON_ESCAPE = re.compile(r'\\(u[0-9a-fA-F]{4}|["\\/bfnrt])')
_SIMPLE = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}


def _one_level(text: str) -> str:
    def json_escape(match: re.Match[str]) -> str:
        code = match.group(1)
        return chr(int(code[1:], 16)) if code[0] == "u" else _SIMPLE[code]

    text = _JSON_ESCAPE.sub(json_escape, text)
    text = text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    return unquote(html.unescape(text).replace("+", " "))


def _spaces(text: str) -> str:
    return "".join(" " if unicodedata.category(c) == "Zs" else c for c in text)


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
    """Every string of a JSON body, with up to four levels decoded, folded, spaces removed."""
    views = []
    for text in _strings(json.loads(body)):
        for _ in range(5):
            views.append(re.sub(r"\s+", "", _spaces(text)).casefold())
            text = _one_level(text)
    return views


def _reaches(fragment: str, sent: bytes) -> bool:
    folded = re.sub(r"\s+", "", fragment).casefold()
    return any(folded in view for view in _readable(sent))


# (id, value, a fragment that alone identifies it)
VALUES = [
    ("person", "José Pérez", "Pérez"),
    ("organisation", "Ibérica Logística S.L.", "Ibérica"),
    ("email", "maría.núñez@example.org", "maría.n"),
    ("iban", "ES91 2100 0418 4502 0005 1332", "2100 0418 4502"),
    ("phone", "+34 612 345 678", "612 345 678"),
    ("dni", "12345678Z", "12345678Z"),
    ("card", "4111 1111 1111 1111", "1111 1111 1111"),
]

_NAMES = {chr(code): name for code, name in codepoint2name.items()}


def _named(value: str) -> str:
    named = "".join(f"&{_NAMES[c]};" if ord(c) > 127 else c for c in value)
    return named.replace(" ", "&nbsp;")


def _decimal(value: str) -> str:
    return "".join(f"&#{ord(c)};" if ord(c) > 127 or c in "@. " else c for c in value)


def _hexadecimal(value: str) -> str:
    return "".join(f"&#x{ord(c):x};" if ord(c) > 127 or c in "@. " else c for c in value)


ENCODINGS: list[tuple[str, Callable[[str], str]]] = [
    ("percent", lambda v: f"Link: https://example.com/form?who={quote(v, safe='')}&lang=es"),
    ("form", lambda v: f"Link: https://example.com/form?who={quote_plus(v, safe='')}&lang=es"),
    (
        "percent-twice",
        lambda v: (
            "Redirect: https://example.com/r?next=%2Fform%3Fwho%3D"
            + quote(quote(v, safe=""), safe="")
        ),
    ),
    ("named", lambda v: f"<p>Contacto: {_named(v)}</p>"),
    ("decimal", lambda v: f"<p>Contacto: {_decimal(v)}</p>"),
    ("hexadecimal", lambda v: f"<p>Contacto: {_hexadecimal(v)}</p>"),
    ("escaped-twice", lambda v: f'<a title="{_decimal(v).replace("&", "&amp;")}">x</a>'),
    ("no-break-space", lambda v: "Contacto: " + v.replace(" ", "\u00a0")),
    ("narrow-no-break-space", lambda v: "Contacto : " + v.replace(" ", "\u202f")),
    ("thin-space", lambda v: "Contacto: " + v.replace(" ", "\u2009")),
    ("named-in-json", lambda v: json.dumps({"html": f"<td>{_named(v)}</td>"})),
    (
        "percent-in-json",
        lambda v: json.dumps({"url": f"https://example.com/?q={quote(v, safe='')}"}),
    ),
]

# Decision 2 of the slice: a + of a text without percent escapes stays a +.
FORWARDED = {("form", "iban"), ("form", "card")}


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

PLACEMENTS = [
    pytest.param(route, encode(value), value, fragment, id=f"{encoding}-{name}-{route}")
    for encoding, encode in ENCODINGS
    for name, value, fragment in VALUES
    for route in ROUTES
    if (encoding, name) not in FORWARDED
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


@pytest.mark.parametrize(("route", "text", "value", "fragment"), PLACEMENTS)
async def test_a_value_written_with_an_encoding_does_not_reach_the_upstream(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    route: str,
    text: str,
    value: str,
    fragment: str,
) -> None:
    async with make_client() as client:
        for user, tool in (("Summarise the page.", text), (f"Summarise this: {text}", None)):
            response, sent = await _send(client, upstream, route, user, tool)
            assert response.status_code == 200
            assert not _reaches(fragment, sent)
            assert value in _spaces(_answer(route, response))


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(("encoding", "name"), sorted(FORWARDED))
async def test_an_ascii_value_written_with_plus_in_a_text_without_percent_escapes_is_sent(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str, encoding: str, name: str
) -> None:
    encode = dict(ENCODINGS)[encoding]
    value, fragment = next((v, f) for n, v, f in VALUES if n == name)
    async with make_client() as client:
        response, sent = await _send(client, upstream, route, f"Summarise: {encode(value)}", None)
    assert response.status_code == 200
    assert _reaches(fragment, sent)


@pytest.mark.parametrize("route", ROUTES)
async def test_an_encoded_value_in_an_unread_field_fails_the_leak_audit(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str
) -> None:
    path, body = ROUTES[route]("Mail ana.lopez@example.org or José Pérez.", None)
    for note in ("ana.lopez%40example.org", "Jos&eacute; P&eacute;rez", "Jos&#233;&#32;P&#233;rez"):
        async with make_client() as client:
            response = await client.post(path, json={**body, "x_note": note})
        assert response.status_code == 500
        assert "leak_audit_failed" in response.text  # the code, or Anthropic's message
    assert not upstream.calls


@pytest.mark.ml
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(("encoding", "encode"), ENCODINGS, ids=[name for name, _ in ENCODINGS])
async def test_with_the_ml_layer_a_person_written_with_an_encoding_does_not_reach_the_upstream(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    tmp_path: Path,
    route: str,
    encoding: str,
    encode: Callable[[str], str],
) -> None:
    pytest.importorskip("gliner")
    text = encode("José Pérez")
    async with make_client(_config(tmp_path, ml=True)) as client:
        for user, tool in (("Summarise the page.", text), (f"Summarise this: {text}", None)):
            response, sent = await _send(client, upstream, route, user, tool)
            assert response.status_code == 200, encoding
            assert not _reaches("Pérez", sent), encoding
