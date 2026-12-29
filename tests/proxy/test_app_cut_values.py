"""A value that another one cuts, through the gateway, on both routes (slice 50): a dictionary
term, a secret, a card or a placeholder crosses it, or an address crosses a password known from
another line.

Each text is sent once as a tool result and once pasted into the user message. The upstream answer
echoes every placeholder it received. Secret-shaped values are assembled at run time
(docs/plan/README.md, "Secrets").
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
CROSSED = "Zq7v:" + "Px3L"

TERMS = [
    {"term": "Ana María López", "type": "PERSON"},
    {"term": "López Vidal Asesores", "type": "ORG"},
    {"term": "Lote 4111", "type": "PROJECT"},
    {"term": "Quintanova", "type": "ORG"},
]
# (the text, what must not reach the upstream, the values that the answer restores)
VALUES = {
    "term-card": ("Ref: Lote 4111 1111 1111 1111.", ["1111"], ["Lote 4111 1111 1111 1111"]),
    "term-term": (
        "Firma Ana María López Vidal Asesores hoy",
        ["López", "Vidal"],
        ["Ana María López Vidal Asesores"],
    ),
    "card-ip": ("4111 1111 1111 1111 192.0.2.44", ["2.44"], ["4111 1111 1111 1111 192.0.2.44"]),
    "placeholder-phone": (
        "Call [EMAIL_1] (415) 555-2671 now",
        ["555"],
        ["[EMAIL_1] (415) 555-2671"],
    ),
    "password-address": (
        f'password: "{CROSSED}" ref {CROSSED}.x@example.org ok',
        ["Zq7v", "Px3L"],
        [CROSSED, f"{CROSSED}.x@example.org"],
    ),
    "address-password": (
        f'password: "{CROSSED}" ref x@example.org.{CROSSED} ok',
        ["Zq7v", "Px3L"],
        [CROSSED, f"x@example.org.{CROSSED}"],
    ),
}
# Cut by a term or a secret where only the ML layer finds the whole value.
ML_VALUES = {
    "name": ("The contract was signed by Marta Quintanova Ruiz.", ["Marta", "Ruiz"]),
    "address": ("master_key: 4B Calle Mayor, Madrid", ["Calle", "Mayor"]),
}


def _config(directory: Path, *, ml: bool = False) -> Settings:
    """Default settings plus a dictionary of four synthetic terms."""
    (directory / "dictionary.yaml").write_text(
        yaml.safe_dump({"terms": TERMS}, allow_unicode=True), encoding="utf-8"
    )
    detection = {"dictionary": {"files": ["dictionary.yaml"]}, "ml": {"enabled": ml}}
    path = directory / "aliasgate.yaml"
    path.write_text(yaml.safe_dump({"detection": detection}), encoding="utf-8")
    return load_settings(path, env={})


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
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
async def test_no_part_of_a_value_that_another_cuts_reaches_the_upstream(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    name: str,
    route: str,
    result: bool,
) -> None:
    text, parts, restored = VALUES[name]
    path, payload = ROUTES[route](text, result=result)
    async with make_client() as client:
        response = await client.post(path, json=payload)
    assert response.status_code == 200
    (call,) = upstream.calls
    sent = json.dumps(json.loads(call.request.content), ensure_ascii=False)
    assert [part for part in parts if part in sent] == []
    assert _answer(route, response) == f"Seen: {' | '.join(restored)}"


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("value", ["Lote 4111", "4111 1111 1111 1111", "Lote 4111 1111 1111 1111"])
async def test_a_value_joined_into_another_in_a_field_sent_as_it_is_rejects_the_request(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str, value: str
) -> None:
    path, payload = ROUTES[route]("Ref: Lote 4111 1111 1111 1111.", result=False)
    payload["x_note"] = value
    async with make_client() as client:
        response = await client.post(path, json=payload)
    assert response.status_code == 500
    assert "leak_audit_failed" in response.text
    assert not upstream.calls


@pytest.mark.ml
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("name", ML_VALUES)
async def test_with_the_ml_layer_no_part_of_a_name_or_an_address_that_another_value_cuts_is_sent(
    make_client: ClientFactory, upstream: respx.MockRouter, tmp_path: Path, name: str, route: str
) -> None:
    pytest.importorskip("gliner")
    text, parts = ML_VALUES[name]
    path, payload = ROUTES[route](text, result=False)
    async with make_client(_config(tmp_path, ml=True)) as client:
        response = await client.post(path, json=payload)
    assert response.status_code == 200
    (call,) = upstream.calls
    sent = json.dumps(json.loads(call.request.content), ensure_ascii=False)
    assert [part for part in parts if part in sent] == []
