"""A URL password written again after the URL, through the gateway, on both routes (slice 44).

Each text holds a URL and, on the next line, its password written again. It is sent once as a
tool result and once pasted into the user message, with the default rules and with `URL` enabled.
The upstream answer echoes every placeholder it received. Secret-shaped values are assembled at
run time (docs/plan/README.md, "Secrets").
"""

import json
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

PASSWORD = "Zq7v" + "Px3L" + "m9Kd"
# A password with a #, a / or a ? written unescaped, cut where a URL parser would cut it.
HASH, SLASH, QUESTION = ("Zq7vPx3L" + mark + "m9Kd" for mark in "#/?")
RULE_TYPES = ["EMAIL", "PHONE", "IBAN", "CREDIT_CARD", "NATIONAL_ID", "TAX_ID", "IP_ADDRESS"]


@pytest.fixture
def upstream() -> Iterator[respx.MockRouter]:
    """Both mocked APIs, answering with every placeholder they received."""
    with respx.mock(assert_all_called=False) as mock:
        mock.post(f"{OPENAI}{CHAT}").mock(side_effect=_echo_openai)
        mock.post(f"{ANTHROPIC}{MESSAGES}").mock(side_effect=_echo_anthropic)
        yield mock


@pytest.fixture
def with_url(tmp_path: Path) -> Settings:
    """Default settings with the `URL` rule added."""
    rules = {"enabled_types": [*RULE_TYPES, "SECRET", "URL"]}
    path = tmp_path / "with-url.yaml"
    path.write_text(yaml.safe_dump({"detection": {"rules": rules}}), encoding="utf-8")
    return load_settings(path, env={})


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


def _reaches(password: str, sent: bytes) -> bool:
    """Whether a part of the password that alone identifies it (its first eight characters, or
    the four after its mark) is readable in any string of the body, case-folded (JSON escapes
    are decoded by `json.loads`)."""
    parts = (password[:8], password[-4:])
    texts = [text.casefold() for text in _strings(json.loads(sent))]
    return any(part.casefold() in text for part in parts for text in texts)


def _again(url: str, password: str) -> str:
    return url + "\nAuthentication failed for password " + password + " (code 28P01)"


# (id, the text, the password)
TEXTS = [
    ("user-email", "smtp://ana.vidal@example.org:" + PASSWORD + "@mail:587", PASSWORD),
    ("user-at-server", "postgres://app@myserver:" + PASSWORD + "@db:5432/app", PASSWORD),
    (
        "user-email-dotted-host",
        _again("smtp://ana.vidal@example.org:" + PASSWORD + "@mail.example.com:587", PASSWORD),
        PASSWORD,
    ),
    ("hash", _again("https://app:" + HASH + "@db.example.com/api", HASH), HASH),
    ("slash", _again("https://app:" + SLASH + "@db.example.com/api", SLASH), SLASH),
    ("question", _again("https://app:" + QUESTION + "@db.example.com/a", QUESTION), QUESTION),
    (
        "at-in-query",
        _again("https://app:" + PASSWORD + "@db.example.com/i?to=ana.vidal@example.org", PASSWORD),
        PASSWORD,
    ),
    ("at-in-path", _again("https://app:" + PASSWORD + "@localhost/u/@ana", PASSWORD), PASSWORD),
]
TEXT_IDS = [text[0] for text in TEXTS]
# With `URL` enabled, the URLs the `URL` rule finds, and a query's key.
URL_TEXTS = [
    ("password", _again("https://app:" + PASSWORD + "@db.example.com/api", PASSWORD), PASSWORD),
    ("hash", _again("https://app:" + HASH + "@db.example.com/api", HASH), HASH),
    (
        "query-key",
        _again("GET https://api.example.com/v1/items?api_key=" + "9f3c" * 10 + "&q=x", "9f3c" * 10),
        "9f3c" * 10,
    ),
]


def _openai(user: str, tool: str | None) -> tuple[str, dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "user", "content": user}]
    if tool is not None:
        call = {
            "id": "call_1",
            "type": "function",
            "function": {"name": "connect", "arguments": "{}"},
        }
        messages += [
            {"role": "assistant", "content": None, "tool_calls": [call]},
            {"role": "tool", "tool_call_id": "call_1", "content": tool},
        ]
    return CHAT, {"model": "gpt-example", "messages": messages}


def _anthropic(user: str, tool: str | None) -> tuple[str, dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "user", "content": user}]
    if tool is not None:
        use = {"type": "tool_use", "id": "toolu_1", "name": "connect", "input": {}}
        result = {"type": "tool_result", "tool_use_id": "toolu_1", "content": tool}
        messages += [
            {"role": "assistant", "content": [use]},
            {"role": "user", "content": [result]},
        ]
    return MESSAGES, {"model": "claude-example", "max_tokens": 64, "messages": messages}


ROUTES = {"openai": _openai, "anthropic": _anthropic}


def _answer(route: str, response: httpx.Response) -> str:
    body = response.json()
    if route == "openai":
        return str(body["choices"][0]["message"]["content"])
    return str(body["content"][0]["text"])


async def _check(
    client: httpx.AsyncClient, upstream: respx.MockRouter, route: str, text: str, password: str
) -> None:
    """The password reaches the upstream in no form of the request, and comes back restored."""
    for user, tool in (("Why does this fail?", text), (f"Why does this fail? {text}", None)):
        path, body = ROUTES[route](user, tool)
        response = await client.post(path, json=body)
        assert response.status_code == 200
        sent = upstream.calls.last.request.content
        assert not _reaches(password, sent)
        assert password in _answer(route, response)


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(("name", "text", "password"), TEXTS, ids=TEXT_IDS)
async def test_a_url_password_does_not_reach_the_upstream_and_is_restored(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    route: str,
    name: str,
    text: str,
    password: str,
) -> None:
    async with make_client() as client:
        await _check(client, upstream, route, text, password)


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(("name", "text", "password"), URL_TEXTS, ids=[t[0] for t in URL_TEXTS])
async def test_with_url_enabled_a_value_inside_a_url_does_not_reach_the_upstream(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    with_url: Settings,
    route: str,
    name: str,
    text: str,
    password: str,
) -> None:
    async with make_client(with_url) as client:
        await _check(client, upstream, route, text, password)
