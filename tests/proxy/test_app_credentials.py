"""Keys of common providers, passwords in URLs and Authorization credentials, through the
gateway, on both routes (slice 42).

Each text is sent once as a tool result and once pasted into the user message. The upstream
answer echoes every placeholder it received. Secret-shaped values are assembled at run time
(docs/plan/README.md, "Secrets").
"""

import base64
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


def _config(tmp_path: Path, *, ml: bool = False) -> Settings:
    path = tmp_path / "aliasgate.yaml"
    path.write_text(yaml.safe_dump({"detection": {"ml": {"enabled": ml}}}), encoding="utf-8")
    return load_settings(path, env={})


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


# A synthetic password, assembled so that no URL with credentials is written in the source.
PASSWORD = "Zq7v" + "Px3L" + "m9Kd"
PASSWORD_FRAGMENT = PASSWORD.casefold()
BODY = "Ab1x" * 6
BODY_FRAGMENT = BODY.casefold()
STRIPE = "sk" + "_live_" + "51H" + BODY
GOOGLE = "AI" + "za" + "Sy" + "Ab1x" * 8 + "_"
HUGGING_FACE = "hf" + "_" + "AbCx" * 8 + "Yz"
GITLAB = "gl" + "pat-" + "Ab1x" * 5
BEARER = PASSWORD + "Ab1x" * 3
BASIC = base64.b64encode(f"deploy:{PASSWORD}".encode()).decode()
HASHED = "Zq7vPx3L" + "#m9Kd"


def _url(scheme: str, user: str, password: str, rest: str) -> str:
    return scheme + "://" + user + ":" + password + "@" + rest


# (id, the text, a fragment that alone identifies the value, what still reaches the provider
# as written, the value the answer restores)
VALUES = [
    ("stripe", f"Key: {STRIPE} ok", BODY_FRAGMENT, ("Key: ",), STRIPE),
    ("google", f"Key: {GOOGLE} ok", BODY_FRAGMENT, ("Key: ",), GOOGLE),
    ("hugging-face", f"Token: {HUGGING_FACE}", "abcxabcxabcx", ("Token: ",), HUGGING_FACE),
    ("gitlab", f"Token: {GITLAB}", "ab1xab1xab1x", ("Token: ",), GITLAB),
    (
        "url-localhost",
        "DATABASE_URL=" + _url("postgres", "app", PASSWORD, "localhost:5432/app"),
        PASSWORD_FRAGMENT,
        ("postgres://app:", "@localhost:5432/app"),
        PASSWORD,
    ),
    (
        "url-dotted-host",
        "DATABASE_URL=" + _url("postgres", "app", PASSWORD, "db.example.com/app"),
        PASSWORD_FRAGMENT,
        ("postgres://app:", "@db.example.com/app"),
        PASSWORD,
    ),
    (
        "url-hash",
        _url("amqp", "guest", HASHED, "rabbit.example.com:5672/"),
        "zq7vpx3l",
        # A # may end the authority, so the host goes with the password.
        ("amqp://guest:", ":5672/"),
        HASHED,
    ),
    (
        "url-then-address",
        "dsn=" + _url("postgres", "app", PASSWORD, "db/app,owner=ana.vidal@vidal.example.org"),
        "vidal.example",
        ("dsn=postgres://app:",),
        f"{PASSWORD}@db/app,owner=ana.vidal@vidal.example.org",
    ),
    (
        "url-then-path-address",
        "http://localhost:${PORT}/api/invite?email=ana.vidal@vidal.example.org",
        "vidal.example",
        ("http://localhost:",),
        "${PORT}/api/invite?email=ana.vidal@vidal.example.org",
    ),
    (
        "url-then-escaped-address",
        _url(
            "https", "deploy", PASSWORD, "git.example.com/hook?notify=ana.vidal%40vidal.example.org"
        ),
        "vidal.example",
        ("https://deploy:",),
        # Found decoded, so restored decoded, as any value found only so.
        "ana.vidal@vidal.example.org",
    ),
    (
        "bearer",
        f"Authorization: Bearer {BEARER}",
        PASSWORD_FRAGMENT,
        ("Authorization: Bearer ",),
        BEARER,
    ),
    (
        "bearer-json",
        '{"Authorization": "Bearer ' + BEARER + '"}',
        PASSWORD_FRAGMENT,
        ('"Authorization": "Bearer ',),
        BEARER,
    ),
    (
        "basic",
        f"Authorization: Basic {BASIC}",
        BASIC[:16].casefold(),
        ("Authorization: Basic ",),
        BASIC,
    ),
]
IDS = [value[0] for value in VALUES]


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


def _answer(route: str, response: httpx.Response) -> str:
    body = response.json()
    if route == "openai":
        return str(body["choices"][0]["message"]["content"])
    return str(body["content"][0]["text"])


async def _sent_and_answers(
    client: httpx.AsyncClient, upstream: respx.MockRouter, route: str, text: str
) -> list[tuple[bytes, str]]:
    """The upstream body and the restored answer of the text as a tool result and pasted."""
    results = []
    for user, tool in (("Why does this fail?", text), (f"Why does this fail? {text}", None)):
        path, body = ROUTES[route](user, tool)
        response = await client.post(path, json=body)
        assert response.status_code == 200
        results.append((upstream.calls.last.request.content, _answer(route, response)))
    return results


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(("name", "text", "fragment", "kept", "restored"), VALUES, ids=IDS)
async def test_a_credential_does_not_reach_the_upstream_and_its_answer_restores_it(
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
        for sent, answer in await _sent_and_answers(client, upstream, route, text):
            assert not _reaches(fragment, sent), name
            assert b"[SECRET_1]" in sent
            assert all(_holds(written, sent) for written in kept), name
            assert restored in answer


@pytest.mark.ml
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(("name", "text", "fragment", "kept", "restored"), VALUES, ids=IDS)
async def test_with_the_ml_layer_a_credential_does_not_reach_the_upstream(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    tmp_path: Path,
    route: str,
    name: str,
    text: str,
    fragment: str,
    kept: tuple[str, ...],
    restored: str,
) -> None:
    pytest.importorskip("gliner")
    async with make_client(_config(tmp_path, ml=True)) as client:
        for sent, answer in await _sent_and_answers(client, upstream, route, text):
            assert not _reaches(fragment, sent), name
            assert restored in answer


@pytest.mark.parametrize("route", ROUTES)
async def test_a_url_password_that_is_a_word_is_replaced_wherever_the_word_is(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str
) -> None:
    # Decided with the maintainer after the security review: a weak or default password is
    # still the credential of something, and propagation replaces it everywhere.
    text = (
        "Why does " + _url("postgres", "postgres", "postgres", "localhost:5432/postgres") + " fail?"
    )
    path, body = ROUTES[route](text, None)
    async with make_client() as client:
        response = await client.post(path, json=body)
    assert response.status_code == 200
    sent = upstream.calls.last.request.content
    assert not _reaches("postgres", sent)
    assert _holds("@localhost:5432/", sent)
    assert "postgres" in _answer(route, response)


def _with_a_password_property(route: str, body: dict[str, Any]) -> dict[str, Any]:
    schema = {"type": "object", "properties": {"password": {"type": "string"}}}
    if route == "openai":
        tool = {"type": "function", "function": {"name": "login", "parameters": schema}}
    else:
        tool = {"name": "login", "input_schema": schema}
    return {**body, "tools": [tool]}


@pytest.mark.parametrize("route", ROUTES)
async def test_a_url_password_named_by_a_schema_property_fails_the_leak_audit(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str
) -> None:
    # Property names are forwarded as written, so the audit finds the password there and the
    # request fails closed.
    text = "Why does " + _url("postgres", "app", "password", "db.example.com/app") + " fail?"
    path, body = ROUTES[route](text, None)
    async with make_client() as client:
        response = await client.post(path, json=_with_a_password_property(route, body))
    assert response.status_code == 500
    assert "leak_audit_failed" in response.text
    assert not upstream.calls
