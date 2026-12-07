"""Values written with + for their spaces in a URL query or a form body (slice 34), and in prose or
a log line (slice 36), through the gateway, on both routes.

Each value is written in each place of the reproduction in the slice file, once as a tool result
and once pasted into the user message. The upstream answer echoes every placeholder it received.
"""

import html
import json
import re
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
    {"term": "Juan Ruiz Gil", "type": "PERSON"},
    {"term": "Norte Sur Logistics", "type": "ORG"},
]


def _config(
    tmp_path: Path, *, ml: bool = False, terms: list[dict[str, str]] | None = None
) -> Settings:
    dictionary = {"terms": TERMS if terms is None else terms}
    (tmp_path / "dictionary.yaml").write_text(yaml.safe_dump(dictionary), encoding="utf-8")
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
# references and percent escapes decoded, then every whitespace, +, hyphen and underscore removed,
# and the text case-folded.
_JSON_ESCAPE = re.compile(re.escape(chr(92)) + "u([0-9a-fA-F]{4})")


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


def _fold(text: str) -> str:
    return "".join(c for c in text.casefold() if not (c.isspace() or c in "+-_"))


def _readable(body: bytes) -> list[str]:
    views = []
    for text in _strings(json.loads(body)):
        for _ in range(3):
            views.append(_fold(text))
            text = unquote(html.unescape(_JSON_ESCAPE.sub(lambda m: chr(int(m[1], 16)), text)))
    return views


def _reaches(fragments: tuple[str, ...], sent: bytes) -> bool:
    return any(fragment in view for view in _readable(sent) for fragment in fragments)


# (id, query key, value, fragments that alone identify it, read as _readable reads)
VALUES = [
    ("iban", "iban", "ES91 2100 0418 4502 0005 1332", ("210004184502",)),
    ("card", "card", "4111 1111 1111 1111", ("41111111",)),
    ("phone", "tel", "612 345 678", ("612345678",)),
    ("intl-phone", "tel", "+34 612 345 678", ("612345678",)),
    ("dni", "dni", "12345678 Z", ("12345678z",)),
    ("ssn", "ssn", "078 05 1120", ("078051120",)),
    ("person", "who", "Juan Ruiz Gil", ("ruizgil", "juanruiz")),
    ("organisation", "org", "Norte Sur Logistics", ("nortesur",)),
]


def _plus(value: str) -> str:
    return value.replace(" ", "+")


# (id, the text that writes a value with + under a key)
PLACES: list[tuple[str, Callable[[str, str], str]]] = [
    ("url-query", lambda k, v: f"Ver https://example.com/pay?{k}={_plus(v)}&ok=1 hoy"),
    ("url-query-last", lambda k, v: f"Ver https://example.com/pay?ok=1&{k}={_plus(v)} hoy"),
    ("relative-url", lambda k, v: f"Ver /search?{k}={_plus(v)} hoy"),
    ("log-line", lambda k, v: f'10.0.0.1 - - "GET /pay?{k}={_plus(v)} HTTP/1.1" 200 512'),
    ("form-body", lambda k, v: f"POST /pay body: {k}={_plus(v)}&amount=10"),
    ("json-document", lambda k, v: json.dumps({"url": f"https://example.com/?{k}={_plus(v)}"})),
    ("html-link", lambda k, v: f'<a href="https://example.com/?{k}={_plus(v)}">pagar</a>'),
    ("markdown-link", lambda k, v: f"[pagar](https://example.com/?{k}={_plus(v)})"),
    ("hash-route", lambda k, v: f"https://example.com/#/pay?{k}={_plus(v)}"),
]
# In prose and in a log line the rules for numbers read a + between two letters or digits as a
# space, and terms accept one between their words (slice 36): every value is replaced there but a
# national phone number, which a sum could be, and, in prose, the SSN, whose keyword is missing.
PROSE: Callable[[str, str], str] = lambda _, v: f"Datos: {_plus(v)} gracias"  # noqa: E731
LOG_LINE: Callable[[str, str], str] = lambda k, v: f"level=info {k}={_plus(v)} status=ok"  # noqa: E731
SENT_IN_PROSE = ("phone", "ssn")

PROSE_PLACEMENTS = [
    pytest.param(route, write(key, value), _plus(value), fragments, id=f"{place}-{name}-{route}")
    for place, write in (("prose", PROSE), ("log-line", LOG_LINE))
    for name, key, value, fragments in VALUES
    if name != "phone" and not (place == "prose" and name == "ssn")
    for route in ("openai", "anthropic")
]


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
    pytest.param(route, write(key, value), _plus(value), fragments, id=f"{place}-{name}-{route}")
    for place, write in PLACES
    for name, key, value, fragments in VALUES
    for route in ROUTES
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


@pytest.mark.parametrize(("route", "text", "restored", "fragments"), PLACEMENTS)
async def test_a_value_written_with_plus_in_a_query_or_a_form_body_does_not_reach_the_upstream(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    route: str,
    text: str,
    restored: str,
    fragments: tuple[str, ...],
) -> None:
    async with make_client() as client:
        for user, tool in (("Summarise the page.", text), (f"Summarise this: {text}", None)):
            response, sent = await _send(client, upstream, route, user, tool)
            assert response.status_code == 200
            assert not _reaches(fragments, sent)
            assert restored in _answer(route, response)


@pytest.mark.parametrize(("route", "text", "restored", "fragments"), PROSE_PLACEMENTS)
async def test_a_value_written_with_plus_in_prose_or_a_log_line_does_not_reach_the_upstream(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    route: str,
    text: str,
    restored: str,
    fragments: tuple[str, ...],
) -> None:
    async with make_client() as client:
        for user, tool in (("Summarise the page.", text), (f"Summarise this: {text}", None)):
            response, sent = await _send(client, upstream, route, user, tool)
            assert response.status_code == 200
            assert not _reaches(fragments, sent)
            assert restored in _answer(route, response)


SENT_VALUES = [value for value in VALUES if value[0] in SENT_IN_PROSE]


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(
    ("name", "key", "value", "fragments"), SENT_VALUES, ids=[v[0] for v in SENT_VALUES]
)
async def test_a_national_phone_number_or_an_ssn_without_keyword_written_with_plus_in_prose_is_sent(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    route: str,
    name: str,
    key: str,
    value: str,
    fragments: tuple[str, ...],
) -> None:
    async with make_client() as client:
        response, sent = await _send(client, upstream, route, PROSE(key, value), None)
    assert response.status_code == 200
    assert _reaches(fragments, sent), name


@pytest.mark.parametrize("route", ROUTES)
async def test_an_iban_written_with_plus_in_an_unread_field_fails_the_leak_audit(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str
) -> None:
    path, body = ROUTES[route]("Pay to ES91 2100 0418 4502 0005 1332.", None)
    note = "https://example.com/pay?iban=ES91+2100+0418+4502+0005+1332&ok=1"
    async with make_client() as client:
        response = await client.post(path, json={**body, "x_note": note})
    assert response.status_code == 500
    assert "leak_audit_failed" in response.text  # the code, or Anthropic's message
    assert not upstream.calls


@pytest.mark.parametrize("route", ROUTES)
async def test_an_iban_written_with_plus_in_prose_in_an_unread_field_fails_the_leak_audit(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str
) -> None:
    path, body = ROUTES[route]("Pay to ES91 2100 0418 4502 0005 1332.", None)
    note = "Datos: ES91+2100+0418+4502+0005+1332 gracias"
    async with make_client() as client:
        response = await client.post(path, json={**body, "x_note": note})
    assert response.status_code == 500
    assert "leak_audit_failed" in response.text
    assert not upstream.calls


@pytest.mark.parametrize("route", ROUTES)
async def test_a_term_written_with_plus_inside_an_address_does_not_cut_it(
    make_client: ClientFactory, upstream: respx.MockRouter, tmp_path: Path, route: str
) -> None:
    # Found by the security review: the + joiner let the term cut the address and the rest of it
    # was sent ([PROJECT_1]@ops.example.org); slice 37 has the address absorb the term.
    address = "project+falcon@ops.example.org"
    falcon = _config(tmp_path, terms=[*TERMS, {"term": "Project Falcon", "type": "PROJECT"}])
    text = f"write to {address}"
    async with make_client(falcon) as client:
        for user, tool in (("Summarise the page.", text), (f"Summarise this: {text}", None)):
            response, sent = await _send(client, upstream, route, user, tool)
            assert response.status_code == 200
            assert not _reaches(("projectfalcon", "@ops.example"), sent)
            assert address in _answer(route, response)


@pytest.mark.ml
@pytest.mark.parametrize(("route", "text", "restored", "fragments"), PROSE_PLACEMENTS)
async def test_with_the_ml_layer_a_value_written_with_plus_in_prose_or_a_log_line_is_not_sent(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    tmp_path: Path,
    route: str,
    text: str,
    restored: str,
    fragments: tuple[str, ...],
) -> None:
    pytest.importorskip("gliner")
    async with make_client(_config(tmp_path, ml=True)) as client:
        response, sent = await _send(client, upstream, route, f"Summarise this: {text}", None)
    assert response.status_code == 200
    assert not _reaches(fragments, sent)


@pytest.mark.ml
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(("place", "write"), PLACES, ids=[p for p, _ in PLACES])
async def test_with_the_ml_layer_a_person_written_with_plus_in_a_query_is_not_sent(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    tmp_path: Path,
    route: str,
    place: str,
    write: Callable[[str, str], str],
) -> None:
    pytest.importorskip("gliner")
    text = write("who", "Lucia Fernandez Gil")
    async with make_client(_config(tmp_path, ml=True)) as client:
        for user, tool in (("Summarise the page.", text), (f"Summarise this: {text}", None)):
            response, sent = await _send(client, upstream, route, user, tool)
            assert response.status_code == 200, place
            assert not _reaches(("fernandez", "luciafern"), sent), place
