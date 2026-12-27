"""Values between Markdown's marks of emphasis and code, as models and READMEs write them, through
the gateway, on both routes (slice 49).

Each value is sent once as a tool result and once pasted into the user message. The upstream
answer echoes every placeholder it received. Secret-shaped values are assembled at run time
(docs/plan/README.md, "Secrets").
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
PASSWORD = "Zq7v" + "Px3L" + "m9Kd"

TERMS = [
    {"term": "Ana María López", "type": "PERSON"},
    {"term": "Logística Norte-Sur S.L.", "type": "ORG"},
]
# (the text around the value, the value)
VALUES = {
    "person": ("Contacto: _{}_, gracias", "Ana María López"),
    "person-bold": ("Contacto: __{}__, gracias", "Ana María López"),
    "organisation": ("_{} y otros_", "Logística Norte-Sur S.L."),
    "email": ("Contacto: _{}_", "ana.vidal@example.org"),
    "email-file-name": ("{}_2024.mbox", "ana.vidal@example.org"),
    "ipv6": ("Host __{}__", "2001:db8::8a2e:370:7334"),
    "password": ("- **Password:** {}", PASSWORD),
    "password-in-code": ("`DB_PASSWORD`: `{}`", PASSWORD),
    "password-in-bold": ("Password: **{}**", PASSWORD),
    "api-key": ("**API key**: {}", PASSWORD),
}


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Default settings plus a dictionary of two synthetic terms."""
    (tmp_path / "dictionary.yaml").write_text(
        yaml.safe_dump({"terms": TERMS}, allow_unicode=True), encoding="utf-8"
    )
    path = tmp_path / "aliasgate.yaml"
    path.write_text(
        yaml.safe_dump({"detection": {"dictionary": {"files": ["dictionary.yaml"]}}}),
        encoding="utf-8",
    )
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


def _openai(text: str, *, result: bool) -> tuple[str, dict[str, Any]]:
    if not result:
        return CHAT, {"model": "gpt-example", "messages": [{"role": "user", "content": text}]}
    function = {"name": "lookup", "arguments": "{}"}
    call = {"id": "call_1", "type": "function", "function": function}
    messages = [
        {"role": "user", "content": "Look it up."},
        {"role": "assistant", "content": None, "tool_calls": [call]},
        {"role": "tool", "tool_call_id": "call_1", "content": text},
    ]
    return CHAT, {"model": "gpt-example", "messages": messages}


def _anthropic(text: str, *, result: bool) -> tuple[str, dict[str, Any]]:
    body: dict[str, Any] = {"model": "claude-example", "max_tokens": 64}
    if not result:
        return MESSAGES, {**body, "messages": [{"role": "user", "content": text}]}
    use = {"type": "tool_use", "id": "toolu_1", "name": "lookup", "input": {}}
    outcome = {"type": "tool_result", "tool_use_id": "toolu_1", "content": text}
    messages = [
        {"role": "user", "content": "Look it up."},
        {"role": "assistant", "content": [use]},
        {"role": "user", "content": [outcome]},
    ]
    return MESSAGES, {**body, "messages": messages}


ROUTES = {"openai": _openai, "anthropic": _anthropic}


def _answer(route: str, response: httpx.Response) -> str:
    body = response.json()
    if route == "openai":
        return str(body["choices"][0]["message"]["content"])
    return str(body["content"][0]["text"])


@pytest.mark.parametrize("result", [False, True], ids=["pasted", "tool-result"])
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("name", VALUES)
async def test_a_value_between_marks_does_not_reach_the_upstream_and_is_restored(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    name: str,
    route: str,
    result: bool,
) -> None:
    around, value = VALUES[name]
    path, payload = ROUTES[route](around.format(value), result=result)
    async with make_client() as client:
        response = await client.post(path, json=payload)
    assert response.status_code == 200
    (call,) = upstream.calls
    sent = json.dumps(json.loads(call.request.content), ensure_ascii=False)
    assert value not in sent
    before, after = around.split("{}")
    assert re.search(re.escape(before) + r"\[[A-Z_]+_1\]" + re.escape(after), sent) is not None
    assert _answer(route, response) == f"Seen: {value}"


@pytest.mark.parametrize("route", ROUTES)
async def test_a_term_between_marks_in_a_field_sent_as_it_is_rejects_the_request(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str
) -> None:
    path, payload = ROUTES[route]("Write to Ana María López", result=False)
    payload["x_note"] = "_Ana María López_"
    async with make_client() as client:
        response = await client.post(path, json=payload)
    assert response.status_code == 500
    assert "leak_audit_failed" in response.text
    assert not upstream.calls
