"""An IBAN at its country's length, and an email or a secret glued to a card, an IBAN or a phone
number, through the gateway, on both routes (slice 38).

Each text is sent once as a tool result and once pasted into the user message. The upstream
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


IBAN = "ES91 2100 0418 4502 0005 1332"
CARD = "4111 1111 1111 1111"
TOKEN = "sk-" + "Ab1x" * 6
IBAN_DIGITS, CARD_TAIL = "210004184502", "111111111111"

# (id, the text, a fragment that alone identifies a value, a placeholder sent, a surface the
# answer restores)
VALUES = [
    (
        "email-after",
        f"Datos: {IBAN} gracias@brightwater.example.org",
        "@brightwater",
        "[EMAIL_1]",
        "gracias@brightwater.example.org",
    ),
    (
        "long-email-after",
        f"Datos: {IBAN} gracias.equipo.soporte.clientes@example.org",
        IBAN_DIGITS,
        "[IBAN_1]",
        IBAN,
    ),
    ("glued-word", f"Datos: {IBAN}hola", IBAN_DIGITS, "[IBAN_1]", IBAN),
    ("glued-label", f"{IBAN}Beneficiario: Leire", IBAN_DIGITS, "[IBAN_1]", IBAN),
    ("glued-compact", IBAN.replace(" ", "") + "Ref", IBAN_DIGITS, "[IBAN_1]", "ES91210004"),
    ("glued-hyphens", IBAN.replace(" ", "-") + "Ref", IBAN_DIGITS, "[IBAN_1]", "ES91-2100"),
    (
        "email-then-iban",
        f"Write to ana.vidal@example.org.{IBAN} now.",
        "ana.vidal",
        "[EMAIL_1]",
        f"ana.vidal@example.org.{IBAN}",
    ),
    (
        "email-then-iban-plus",
        "Write to ana.vidal@example.org." + IBAN.replace(" ", "+") + " now.",
        "ana.vidal",
        "[EMAIL_1]",
        "ana.vidal@example.org." + IBAN.replace(" ", "+"),
    ),
    (
        "iban-then-email",
        f"{IBAN}.ana.vidal@example.org",
        "ana.vidal",
        "[EMAIL_1]",
        f"{IBAN}.ana.vidal@example.org",
    ),
    (
        "iban-then-long-email",
        f"{IBAN}.ana.vidal.ortiz.garcia@example.org",
        IBAN_DIGITS,
        "[EMAIL_1]",
        f"{IBAN}.ana.vidal.ortiz.garcia@example.org",
    ),
    ("token-then-iban", f"Use {TOKEN}_{IBAN} now.", IBAN_DIGITS, "[SECRET_1]", f"{TOKEN}_{IBAN}"),
    (
        "email-then-card",
        f"Write to ana.vidal@example.org.{CARD} now.",
        CARD_TAIL,
        "[EMAIL_1]",
        f"ana.vidal@example.org.{CARD}",
    ),
    (
        "card-then-email",
        f"{CARD}.ana.vidal@example.org",
        "41111111",
        "[EMAIL_1]",
        f"{CARD}.ana.vidal@example.org",
    ),
    ("token-then-card", f"Use {TOKEN}_{CARD} now.", CARD_TAIL, "[SECRET_1]", f"{TOKEN}_{CARD}"),
    (
        "phone-then-email",
        "+34 612 345 678.ana.vidal@example.org",
        "34612345",
        "[EMAIL_1]",
        "+34 612 345 678.ana.vidal@example.org",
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
    for user, tool in (("Summarise the page.", text), (f"Summarise this: {text}", None)):
        path, body = ROUTES[route](user, tool)
        response = await client.post(path, json=body)
        assert response.status_code == 200
        results.append((upstream.calls.last.request.content, _answer(route, response)))
    return results


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(("name", "text", "fragment", "placeholder", "restored"), VALUES, ids=IDS)
async def test_an_iban_or_a_value_glued_to_a_number_does_not_reach_the_upstream_and_restores(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    route: str,
    name: str,
    text: str,
    fragment: str,
    placeholder: str,
    restored: str,
) -> None:
    async with make_client() as client:
        for sent, answer in await _sent_and_answers(client, upstream, route, text):
            assert not _reaches(fragment, sent), name
            assert placeholder.encode() in sent
            assert restored in answer


@pytest.mark.parametrize("route", ROUTES)
async def test_an_iban_an_address_absorbed_in_an_unread_field_fails_the_leak_audit(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str
) -> None:
    path, body = ROUTES[route](f"Write to ana.vidal@example.org.{IBAN} now.", None)
    async with make_client() as client:
        response = await client.post(path, json={**body, "x_note": f"IBAN {IBAN}"})
    assert response.status_code == 500
    assert "leak_audit_failed" in response.text  # the code, or Anthropic's message
    assert not upstream.calls


@pytest.mark.ml
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(("name", "text", "fragment", "placeholder", "restored"), VALUES, ids=IDS)
async def test_with_the_ml_layer_an_iban_or_a_value_glued_to_a_number_is_not_sent(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    tmp_path: Path,
    route: str,
    name: str,
    text: str,
    fragment: str,
    placeholder: str,
    restored: str,
) -> None:
    pytest.importorskip("gliner")
    async with make_client(_config(tmp_path, ml=True)) as client:
        for sent, _ in await _sent_and_answers(client, upstream, route, text):
            assert not _reaches(fragment, sent), name


@pytest.mark.ml
@pytest.mark.parametrize("route", ROUTES)
async def test_with_the_ml_layer_a_name_inside_an_absorbed_address_still_fails_the_leak_audit(
    make_client: ClientFactory, upstream: respx.MockRouter, tmp_path: Path, route: str
) -> None:
    # Without the email group the IBAN beat the address, and the model's name inside it was an
    # entity: the audit still finds it alone in a field the gateway does not read.
    pytest.importorskip("gliner")
    path, body = ROUTES[route](f"Write to ana.vidal@example.org.{IBAN} now.", None)
    async with make_client(_config(tmp_path, ml=True)) as client:
        response = await client.post(path, json={**body, "x_note": "ana.vidal"})
    assert response.status_code == 500
    assert "leak_audit_failed" in response.text
    assert not upstream.calls
