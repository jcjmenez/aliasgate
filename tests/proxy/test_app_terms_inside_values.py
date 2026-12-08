"""An email address, a secret or an IBAN with a dictionary term inside it, through the gateway, on
both routes (slice 37).

Each value is sent once as a tool result and once pasted into the user message. The upstream
answer echoes every placeholder it received.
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
TERMS = [{"term": "Quintanova", "type": "ORG"}, {"term": "West", "type": "ORG"}]
PEM_HEAD, PEM_TAIL = "MIIEvQIBADANBgkqhkiG9w0BAQEFAASC", "BKcwggSjAgEAAoIBAQC7"


def _config(tmp_path: Path, *, ml: bool = False) -> Settings:
    (tmp_path / "dictionary.yaml").write_text(yaml.safe_dump({"terms": TERMS}), encoding="utf-8")
    config = {"detection": {"dictionary": {"files": ["dictionary.yaml"]}, "ml": {"enabled": ml}}}
    path = tmp_path / "aliasgate.yaml"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    return load_settings(path, env={})


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Default settings plus a dictionary of one-word terms."""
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


def _pem_key(body: str) -> str:
    return "-----BEGIN " + "PRIVATE KEY-----\n" + body + "\n-----END " + "PRIVATE KEY-----"


_PEM = _pem_key(PEM_HEAD + "+Quintanova/" + PEM_TAIL)
_TOKEN = "sk-" + "proj-Quintanova-" + "Ab1x" * 6

# (id, the value, a fragment that alone identifies it, the value's placeholder)
VALUES = [
    ("email-domain", "ana.ortiz@quintanova.example.com", "ana.ortiz", "[EMAIL_1]"),
    ("email-subaddress", "ana.ortiz+quintanova@example.org", "ana.ortiz", "[EMAIL_1]"),
    ("email-local-part", "quintanova-ana.ortiz@example.org", "ana.ortiz", "[EMAIL_1]"),
    ("pem-key", _PEM, PEM_HEAD.casefold(), "[SECRET_1]"),
    ("token", _TOKEN, "ab1xab1x", "[SECRET_1]"),
    ("iban", "GB82 WEST 1234 5698 7654 32", "123456987654", "[IBAN_1]"),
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
    client: httpx.AsyncClient, upstream: respx.MockRouter, route: str, value: str
) -> list[tuple[bytes, str]]:
    """The upstream body and the restored answer of the value as a tool result and pasted."""
    results = []
    text = f"Write to {value} today."
    for user, tool in (("Summarise the page.", text), (f"Summarise this: {text}", None)):
        path, body = ROUTES[route](user, tool)
        response = await client.post(path, json=body)
        assert response.status_code == 200
        results.append((upstream.calls.last.request.content, _answer(route, response)))
    return results


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(("name", "value", "fragment", "placeholder"), VALUES, ids=IDS)
async def test_a_value_with_a_term_inside_does_not_reach_the_upstream_and_restores(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    route: str,
    name: str,
    value: str,
    fragment: str,
    placeholder: str,
) -> None:
    async with make_client() as client:
        for sent, answer in await _sent_and_answers(client, upstream, route, value):
            assert not _reaches(fragment, sent), name
            assert placeholder.encode() in sent
            assert value in answer


@pytest.mark.parametrize("route", ROUTES)
async def test_an_address_with_a_term_inside_in_an_unread_field_fails_the_leak_audit(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str
) -> None:
    address = "ana.ortiz@quintanova.example.com"
    path, body = ROUTES[route](f"Write to {address} today.", None)
    async with make_client() as client:
        response = await client.post(path, json={**body, "x_note": f"cc {address}"})
    assert response.status_code == 500
    assert "leak_audit_failed" in response.text  # the code, or Anthropic's message
    assert not upstream.calls


@pytest.mark.parametrize("route", ROUTES)
async def test_a_term_absorbed_by_an_address_in_an_unread_field_fails_the_leak_audit(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str
) -> None:
    path, body = ROUTES[route]("Write to ana.ortiz@quintanova.example.com today.", None)
    async with make_client() as client:
        response = await client.post(path, json={**body, "x_note": "Quintanova"})
    assert response.status_code == 500
    assert "leak_audit_failed" in response.text
    assert not upstream.calls


@pytest.mark.ml
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(("name", "value", "fragment", "placeholder"), VALUES, ids=IDS)
async def test_with_the_ml_layer_a_value_with_a_term_inside_is_not_sent(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    tmp_path: Path,
    route: str,
    name: str,
    value: str,
    fragment: str,
    placeholder: str,
) -> None:
    pytest.importorskip("gliner")
    async with make_client(_config(tmp_path, ml=True)) as client:
        for sent, _ in await _sent_and_answers(client, upstream, route, value):
            assert not _reaches(fragment, sent), name
