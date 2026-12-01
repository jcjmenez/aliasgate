"""Values written with JSON escapes, through the gateway, on both routes (slice 28).

Each value sits in a JSON document written as Python's `json.dumps` writes it by default
(non-ASCII letters as \\uXXXX, line breaks as \\n), once as a tool result and once pasted into
the user message. The upstream answer echoes every placeholder it received.
"""

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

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
    {"term": "Ana Ruiz", "type": "PERSON"},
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
    return " ".join(dict.fromkeys(p for p in found if "LITERAL" not in p))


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


# An independent reading of JSON escapes, to judge what the provider's model could read.
_ESCAPE = re.compile(r'\\(u[0-9a-fA-F]{4}|["\\/bfnrt])')
_SIMPLE = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}


def _unescape(text: str) -> str:
    def one(match: re.Match[str]) -> str:
        code = match.group(1)
        return chr(int(code[1:], 16)) if code[0] == "u" else _SIMPLE[code]

    return _ESCAPE.sub(one, text).encode("utf-16", "surrogatepass").decode("utf-16", "replace")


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
    """Every string of a JSON body, with up to three levels of escapes decoded, folded."""
    views = []
    for text in _strings(json.loads(body)):
        for _ in range(4):
            views.append(text.casefold())
            text = _unescape(text)
    return views


def _openai(user: str, tool: str | None) -> tuple[str, dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "user", "content": user}]
    if tool is not None:
        call = {
            "id": "call_1",
            "type": "function",
            "function": {"name": "get_order", "arguments": "{}"},
        }
        messages += [
            {"role": "assistant", "content": None, "tool_calls": [call]},
            {"role": "tool", "tool_call_id": "call_1", "content": tool},
        ]
    return CHAT, {"model": "gpt-example", "messages": messages}


def _anthropic(user: str, tool: str | None) -> tuple[str, dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "user", "content": user}]
    if tool is not None:
        use = {"type": "tool_use", "id": "toolu_1", "name": "get_order", "input": {}}
        result = {"type": "tool_result", "tool_use_id": "toolu_1", "content": tool}
        messages += [
            {"role": "assistant", "content": [use]},
            {"role": "user", "content": [result]},
        ]
    return MESSAGES, {"model": "claude-example", "max_tokens": 64, "messages": messages}


ROUTES = {"openai": _openai, "anthropic": _anthropic}


def _dumps(value: Any) -> str:
    return json.dumps(value)  # ensure_ascii=True, as Python tools write by default


# (id, the document, the value, a fragment that alone identifies it)
CASES = [
    ("dictionary-person", _dumps({"customer": "José Pérez"}), "José Pérez", "Pérez"),
    (
        "dictionary-organisation",
        _dumps({"carrier": "Ibérica Logística S.L."}),
        "Ibérica Logística S.L.",
        "Ibérica",
    ),
    ("dictionary-project", _dumps({"project": "Proyecto Águila"}), "Proyecto Águila", "Águila"),
    ("email", _dumps({"email": "maría.núñez@example.com"}), "maría.núñez@example.com", "maría.n"),
    (
        "person-after-line-break",
        _dumps({"note": "Hello,\nAna Ruiz will call."}),
        "Ana Ruiz",
        "Ruiz",
    ),
    ("person-after-tab", _dumps({"row": "id\tAna Ruiz"}), "Ana Ruiz", "Ruiz"),
    (
        "iban-after-line-break",
        _dumps({"note": "IBAN:\nES91 2100 0418 4502 0005 1332"}),
        "ES91 2100 0418 4502 0005 1332",
        "2100 0418 4502",
    ),
    ("dni-after-tab", _dumps({"row": "dni\t12345678Z"}), "12345678Z", "12345678Z"),
    (
        "phone-after-line-break",
        _dumps({"note": "Call:\n+34 612 345 678"}),
        "+34 612 345 678",
        "612 345 678",
    ),
    (
        "email-after-line-break",
        _dumps({"note": "Mail:\nana.ruiz@example.com"}),
        "ana.ruiz@example.com",
        "ruiz@example.com",
    ),
    ("person-in-escaped-quotes", _dumps({"note": 'Ask "Ana Ruiz" first.'}), "Ana Ruiz", "Ruiz"),
    (
        "nested-document",
        _dumps({"payload": _dumps({"customer": "José Pérez"})}),
        "José Pérez",
        "Pérez",
    ),
    (
        "nested-line-break",
        _dumps({"payload": _dumps({"note": "Hi\nAna Ruiz"})}),
        "Ana Ruiz",
        "Ruiz",
    ),
    (
        "plain-control",
        json.dumps({"customer": "José Pérez"}, ensure_ascii=False),
        "José Pérez",
        "Pérez",
    ),
]

# (id, the user message holding the value in plain text, the tool result, value, fragment)
LINKED = [
    (
        "short-form",
        "Customer José Pérez asked.",
        _dumps({"contact": "Sr. Pérez"}),
        "Pérez",
        "Pérez",
    ),
    (
        "same-email",
        "My email is maría.núñez@example.com.",
        _dumps({"email": "maría.núñez@example.com"}),
        "maría.núñez@example.com",
        "maría.n",
    ),
]

PLACEMENTS = [
    *[
        pytest.param(
            route, "Summarise the order.", text, value, fragment, id=f"{name}-tool-{route}"
        )
        for name, text, value, fragment in CASES
        for route in ROUTES
    ],
    *[
        pytest.param(
            route,
            f"Summarise this record: {text}",
            None,
            value,
            fragment,
            id=f"{name}-pasted-{route}",
        )
        for name, text, value, fragment in CASES
        for route in ROUTES
    ],
    *[
        pytest.param(route, user, tool, value, fragment, id=f"{name}-{route}")
        for name, user, tool, value, fragment in LINKED
        for route in ROUTES
    ],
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


@pytest.mark.parametrize(("route", "user", "tool", "value", "fragment"), PLACEMENTS)
async def test_a_value_written_with_escapes_does_not_reach_the_upstream(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    route: str,
    user: str,
    tool: str | None,
    value: str,
    fragment: str,
) -> None:
    async with make_client() as client:
        response, sent = await _send(client, upstream, route, user, tool)
    assert response.status_code == 200
    views = _readable(sent)
    assert not any(fragment.casefold() in view for view in views)
    assert value in _answer(route, response)


@pytest.mark.parametrize("route", ROUTES)
async def test_an_escaped_value_in_an_unread_field_fails_the_leak_audit(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str
) -> None:
    path, body = ROUTES[route](
        "Mail maría.núñez@example.com, IBAN ES91 2100 0418 4502 0005 1332.", None
    )
    for note in (
        "mar\\u00eda.n\\u00fa\\u00f1ez@example.com",
        "IBAN:\\nES91 2100 0418 4502 0005 1332",
    ):
        async with make_client() as client:
            response = await client.post(path, json={**body, "x_note": note})
        assert response.status_code == 500
        assert "leak_audit_failed" in response.text  # the code, or Anthropic's message
    assert not upstream.calls


ML_CASES = [
    (
        "ml-person",
        _dumps({"note": "Lucía Fernández called about her order."}),
        "Lucía Fernández",
        "Fernández",
    ),
    (
        "ml-person-after-line-break",
        _dumps({"note": "Order 41.\nLaura Gomez called about it."}),
        "Laura Gomez",
        "Gomez",
    ),
    (
        "ml-address",
        _dumps({"note": "Ship to Calle Mayor 12, Málaga."}),
        "Calle Mayor 12",
        "Calle Mayor",
    ),
]


@pytest.mark.ml
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(("name", "text", "value", "fragment"), ML_CASES)
async def test_with_the_ml_layer_a_value_written_with_escapes_does_not_reach_the_upstream(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    tmp_path: Path,
    route: str,
    name: str,
    text: str,
    value: str,
    fragment: str,
) -> None:
    pytest.importorskip("gliner")
    async with make_client(_config(tmp_path, ml=True)) as client:
        for user, tool in (
            ("Summarise the order.", text),
            (f"Summarise this record: {text}", None),
        ):
            response, sent = await _send(client, upstream, route, user, tool)
            assert response.status_code == 200, name
            assert not any(fragment.casefold() in view for view in _readable(sent)), name
