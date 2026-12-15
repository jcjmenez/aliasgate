"""A password, a key or a token under a name that names it, through the gateway, on both routes
(slice 43).

A text is sent once as a tool result and once pasted into the user message; a value under a key
once as tool-call arguments (OpenAI) or a tool input (Anthropic). The upstream answer echoes every
placeholder it received. Secret-shaped values are assembled at run time (docs/plan/README.md,
"Secrets").
"""

import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import respx
from payloads import CHAT, OPENAI, ClientFactory

from aliasgate.placeholders import TOLERANT

ANTHROPIC = "https://api.anthropic.com"
MESSAGES = "/v1/messages"

PASSWORD = "Zq7v" + "Px3L" + "m9Kd"
PASSWORD_FRAGMENT = PASSWORD.casefold()
# Forty hexadecimal digits, the shape of a Django REST framework token.
HEX = "9f3c" * 10
HEX_FRAGMENT = "9f3c9f3c9f3c"
# Twenty letters, the shape of a credential written without a digit (slice 45).
LETTERS = "AbCdEf" + "GhIjKlMnOpQrSt"
LETTERS_FRAGMENT = LETTERS.casefold()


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


def _reaches(fragment: str, sent: bytes) -> bool:
    """Whether the fragment is readable in any string of the body, case-folded, with every
    whitespace removed (JSON escapes are decoded by `json.loads`)."""
    texts = _strings(json.loads(sent))
    return any(fragment in "".join(text.casefold().split()) for text in texts)


def _holds(kept: str, sent: bytes) -> bool:
    """Whether a string of the body holds `kept` as written."""
    return any(kept in text for text in _strings(json.loads(sent)))


# (id, the text, a fragment that alone identifies the value, what still reaches the provider
# as written, the value the answer restores)
TEXTS = [
    (
        "ado-net",
        "Server=db.example.com;Database=app;User Id=app;Password=" + PASSWORD + ";",
        PASSWORD_FRAGMENT,
        ("User Id=app;Password=",),
        PASSWORD,
    ),
    (
        "odbc",
        "Driver={PostgreSQL};Server=db;Uid=app;Pwd={" + PASSWORD + "};",
        PASSWORD_FRAGMENT,
        ("Uid=app;Pwd={",),
        PASSWORD,
    ),
    (
        "env",
        "DB_HOST=db\nDB_PASSWORD=" + PASSWORD + "\n",
        PASSWORD_FRAGMENT,
        ("DB_PASSWORD=",),
        PASSWORD,
    ),
    ("yaml", "db:\n  password: " + PASSWORD + "\n", PASSWORD_FRAGMENT, ("password: ",), PASSWORD),
    (
        "json-text",
        '{"user": "app", "password": "' + PASSWORD + '"}',
        PASSWORD_FRAGMENT,
        ('"password": "',),
        PASSWORD,
    ),
    (
        "authorization-token",
        "Authorization: Token " + HEX,
        HEX_FRAGMENT,
        ("Authorization: Token ",),
        HEX,
    ),
    (
        "oauth-answer",
        json.dumps({"access_token": HEX, "token_type": "Bearer", "expires_in": 3600}),
        HEX_FRAGMENT,
        ('"access_token": "', '"token_type": "Bearer"'),
        HEX,
    ),
    ("query", "GET /v1/items?api_key=" + HEX + "&q=x", HEX_FRAGMENT, ("?api_key=",), HEX),
    ("xml", "<password>" + PASSWORD + "</password>", PASSWORD_FRAGMENT, ("<password>",), PASSWORD),
    # Slice 45.
    (
        "xml-attributes",
        '<password type="string">' + PASSWORD + "</password>",
        PASSWORD_FRAGMENT,
        ('<password type="string">',),
        PASSWORD,
    ),
    (
        "ws-security",
        '<wsse:Password Type="#PasswordText">' + PASSWORD + "</wsse:Password>",
        PASSWORD_FRAGMENT,
        ('<wsse:Password Type="#PasswordText">',),
        PASSWORD,
    ),
    (
        "xml-cdata",
        "<password><![CDATA[" + PASSWORD + "]]></password>",
        PASSWORD_FRAGMENT,
        ("<password><![CDATA[",),
        PASSWORD,
    ),
    (
        "app-settings",
        '<add key="DbPassword" value="' + PASSWORD + '" />',
        PASSWORD_FRAGMENT,
        ('<add key="DbPassword" value="',),
        PASSWORD,
    ),
    (
        "xml-authorization",
        '<add key="Authorization" value="Token ' + PASSWORD + '"/>\nIt fails with ' + PASSWORD,
        PASSWORD_FRAGMENT,
        ('<add key="Authorization" value="Token ', "It fails with "),
        PASSWORD,
    ),
    (
        "authorization-letters",
        "Authorization: Token " + LETTERS,
        LETTERS_FRAGMENT,
        ("Authorization: Token ",),
        LETTERS,
    ),
]
TEXT_IDS = [text[0] for text in TEXTS]


def _openai(user: str, tool: str | None, arguments: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "user", "content": user}]
    if tool is not None:
        call = {
            "id": "call_1",
            "type": "function",
            "function": {"name": "login", "arguments": json.dumps(arguments)},
        }
        messages += [
            {"role": "assistant", "content": None, "tool_calls": [call]},
            {"role": "tool", "tool_call_id": "call_1", "content": tool},
        ]
    return CHAT, {"model": "gpt-example", "messages": messages}


def _anthropic(
    user: str, tool: str | None, arguments: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "user", "content": user}]
    if tool is not None:
        use = {"type": "tool_use", "id": "toolu_1", "name": "login", "input": arguments}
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


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(("name", "text", "fragment", "kept", "restored"), TEXTS, ids=TEXT_IDS)
async def test_a_value_named_in_a_text_does_not_reach_the_upstream_and_is_restored(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    route: str,
    name: str,
    text: str,
    fragment: str,
    kept: tuple[str, ...],
    restored: str,
) -> None:
    async with make_client() as client:
        for user, tool in (("Why does this fail?", text), (f"Why does this fail? {text}", None)):
            path, body = ROUTES[route](user, tool, {})
            response = await client.post(path, json=body)
            assert response.status_code == 200
            sent = upstream.calls.last.request.content
            assert not _reaches(fragment, sent), name
            assert b"[SECRET_1]" in sent
            assert all(_holds(written, sent) for written in kept), name
            assert restored in _answer(route, response)


KEYED = [
    ("password", PASSWORD, PASSWORD_FRAGMENT),
    ("apiKey", HEX, HEX_FRAGMENT),
    ("client_secret", "tangerine" + "harbor", "tangerineharbor"),
    ("DB_PASSWORD", "violet tangerine harbor 42", "violettangerine"),
]


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(("key", "value", "fragment"), KEYED, ids=[k[0] for k in KEYED])
async def test_a_value_under_a_key_that_names_a_secret_does_not_reach_the_upstream(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    route: str,
    key: str,
    value: str,
    fragment: str,
) -> None:
    path, body = ROUTES[route]("Log me in.", "done", {"user": "app", key: value})
    async with make_client() as client:
        response = await client.post(path, json=body)
    assert response.status_code == 200
    sent = upstream.calls.last.request.content
    assert not _reaches(fragment, sent)
    assert _holds(key, sent)
    assert value in _answer(route, response)


def _with_a_login_tool(route: str, body: dict[str, Any]) -> dict[str, Any]:
    properties = {"user": {"type": "string"}, "password": {"type": "string"}}
    schema = {"type": "object", "properties": properties}
    if route == "openai":
        tool = {"type": "function", "function": {"name": "login", "parameters": schema}}
    else:
        tool = {"name": "login", "input_schema": schema}
    return {**body, "tools": [tool]}


@pytest.mark.parametrize("route", ROUTES)
async def test_a_value_that_names_a_secret_is_sent_and_the_request_passes_the_audit(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str
) -> None:
    # Decision 3: the property name `password` is forwarded as written, so replacing the word
    # would fail the leak audit.
    path, body = ROUTES[route]("Log me in.", "done", {"user": "app", "password": "password"})
    async with make_client() as client:
        response = await client.post(path, json=_with_a_login_tool(route, body))
    assert response.status_code == 200
    sent = upstream.calls.last.request.content
    assert b"[SECRET_" not in sent


@pytest.mark.parametrize("route", ROUTES)
async def test_a_word_under_a_secret_key_is_replaced_wherever_it_appears(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str
) -> None:
    # Decision 3: any other word is a secret, and propagation replaces it everywhere, as slice
    # 42's decision 5 does for URL passwords.
    user = "Open the admin console for me."
    path, body = ROUTES[route](user, "done", {"user": "app", "password": "admin"})
    async with make_client() as client:
        response = await client.post(path, json=_with_a_login_tool(route, body))
    assert response.status_code == 200
    sent = upstream.calls.last.request.content
    assert not _reaches("admin", sent)
    assert "admin" in _answer(route, response)


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("value", ["Token " + LETTERS, LETTERS], ids=["after-a-scheme", "alone"])
async def test_letters_under_an_authorization_key_do_not_reach_the_upstream(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str, value: str
) -> None:
    # Slice 45: letters after a scheme word count under a key, as slice 43 says, and 16 letters
    # or more alone are a credential, not a scheme word.
    arguments = {"url": "https://api.example.com/v1/items", "Authorization": value}
    path, body = ROUTES[route]("Fetch the items.", "done", arguments)
    async with make_client() as client:
        response = await client.post(path, json=body)
    assert response.status_code == 200
    sent = upstream.calls.last.request.content
    assert not _reaches(LETTERS_FRAGMENT, sent)
    assert _holds(value.replace(LETTERS, "[SECRET_1]"), sent)
    assert LETTERS in _answer(route, response)
