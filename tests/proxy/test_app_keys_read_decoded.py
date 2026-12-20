"""A bare SSN and a secret under an object key written with an escape, an invisible character
or letters in another form, through the gateway, on both routes (slice 46).

The value is sent as tool-call arguments (OpenAI) or a tool input (Anthropic). The upstream answer
echoes every placeholder it received. Secret-shaped values are assembled at run time
(docs/plan/README.md, "Secrets"); other characters are built with `chr` and the helpers of
tests/test_forms.py.
"""

import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import respx
from payloads import CHAT, OPENAI, ClientFactory

from aliasgate.placeholders import TOLERANT
from test_forms import MATH_BOLD, full_width, mathematical

ANTHROPIC = "https://api.anthropic.com"
MESSAGES = "/v1/messages"

PASSWORD = "Zq7v" + "Px3L" + "m9Kd"
SSN = "078051120"
ZWSP, SHY = chr(0x200B), chr(0x00AD)
SSN_KEYS = {
    "zwsp": "s" + ZWSP + "sn",
    "soft-hyphen": "s" + SHY + "sn",
    "full-width": full_width("ssn"),
    "bold": mathematical("customer_ssn", MATH_BOLD),
    "percent": "customer%5Fssn",
    "reference": "&#115;sn",
    "json-escape": chr(92) + "u0073sn",
}
SECRET_KEYS = {
    "full-width": full_width("password"),
    "bold": mathematical("client_secret", MATH_BOLD),
    "percent": "api%5Fkey",
    "reference": "api&#95;key",
    "json-escape": "client" + chr(92) + "u005fsecret",
    "percent-zwsp": "pass%E2%80%8Bword",
}


@pytest.fixture
def upstream() -> Iterator[respx.MockRouter]:
    """Both mocked APIs, answering with every placeholder they received."""
    with respx.mock(assert_all_called=False) as mock:
        mock.post(f"{OPENAI}{CHAT}").mock(side_effect=_echo_openai)
        mock.post(f"{ANTHROPIC}{MESSAGES}").mock(side_effect=_echo_anthropic)
        yield mock


def _placeholders(request: httpx.Request) -> str:
    found = (match.group() for match in TOLERANT.finditer(request.content.decode()))
    return " | ".join(dict.fromkeys(found))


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


def _openai(arguments: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    call = {
        "id": "call_1",
        "type": "function",
        "function": {"name": "lookup", "arguments": json.dumps(arguments)},
    }
    messages = [
        {"role": "user", "content": "Look it up."},
        {"role": "assistant", "content": None, "tool_calls": [call]},
        {"role": "tool", "tool_call_id": "call_1", "content": "done"},
    ]
    return CHAT, {"model": "gpt-example", "messages": messages}


def _anthropic(tool_input: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    use = {"type": "tool_use", "id": "toolu_1", "name": "lookup", "input": tool_input}
    result = {"type": "tool_result", "tool_use_id": "toolu_1", "content": "done"}
    messages = [
        {"role": "user", "content": "Look it up."},
        {"role": "assistant", "content": [use]},
        {"role": "user", "content": [result]},
    ]
    return MESSAGES, {"model": "claude-example", "max_tokens": 64, "messages": messages}


ROUTES = {"openai": _openai, "anthropic": _anthropic}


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


def _bodies(sent: bytes) -> Iterator[Any]:
    """The body, and the tool-call arguments it holds as a JSON string."""
    body = json.loads(sent)
    yield body
    for message in body["messages"]:
        for call in message.get("tool_calls") or ():
            yield json.loads(call["function"]["arguments"])


def _holds(fragment: str, sent: bytes) -> bool:
    """Whether a string or a key of the body, or of the arguments it holds, holds `fragment`."""
    return any(fragment in text for body in _bodies(sent) for text in _strings(body))


def _answer(route: str, response: httpx.Response) -> str:
    body = response.json()
    if route == "openai":
        return str(body["choices"][0]["message"]["content"])
    return str(body["content"][0]["text"])


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("key", list(SSN_KEYS.values()), ids=list(SSN_KEYS))
async def test_a_bare_ssn_under_a_key_in_another_form_does_not_reach_the_upstream(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str, key: str
) -> None:
    path, body = ROUTES[route]({"name": "x", key: SSN})
    async with make_client() as client:
        response = await client.post(path, json=body)
    assert response.status_code == 200
    sent = upstream.calls.last.request.content
    assert not _holds(SSN, sent)
    assert _holds(key, sent)
    assert SSN in _answer(route, response)


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("key", list(SECRET_KEYS.values()), ids=list(SECRET_KEYS))
async def test_a_secret_under_a_key_in_another_form_does_not_reach_the_upstream_and_is_restored(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str, key: str
) -> None:
    path, body = ROUTES[route]({"user": "app", key: PASSWORD})
    async with make_client() as client:
        response = await client.post(path, json=body)
    assert response.status_code == 200
    sent = upstream.calls.last.request.content
    assert not _holds(PASSWORD, sent)
    assert _holds(key, sent)
    assert PASSWORD in _answer(route, response)
