"""Phone numbers next to other numbers, through the gateway, on both routes (slice 32).

Each phone number is written next to each other number in each way of the reproduction in the
slice file, once as a tool result and once pasted into the user message. The upstream answer
echoes every placeholder it received.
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
def settings(tmp_path: Path) -> Settings:
    """Default settings, no dictionary."""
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


def _reaches(digits: str, sent: bytes) -> bool:
    """Whether a string of the body, case-folded and without anything but letters and digits,
    holds `digits`."""
    return any(
        digits in "".join(char for char in text.casefold() if char.isalnum())
        for text in _strings(json.loads(sent))
    )


# (phone number, its digits)
PHONES = [
    ("+34 612 345 678", "612345678"),
    ("612 345 678", "612345678"),
    ("0034 612 345 678", "612345678"),
    ("612 34 56 78", "612345678"),
    ("+1 415 555 0123", "4155550123"),
    ("(415) 555-0123", "4155550123"),
    ("415-555-0123", "4155550123"),
    ("+44 20 7946 0123", "2079460123"),
]
# (other number, its digits when it identifies someone)
NEIGHBOURS = [
    ("4111 1111 1111 1111", "4111111111111111"),
    ("12345678Z", "12345678z"),
    ("078-05-1120", "078051120"),
    ("3", None),
    ("2026", None),
    ("28013", None),
    ("100234", None),
]
# {p} is the phone number, {n} the other number.
WAYS = [
    "{p} {n}",
    "{p}   {n}",
    "{p}\u00a0{n}",
    "({p}) {n}",
    "{p} ({n})",
    "{p} / {n}",
    "{p} - {n}",
    "{p}\u2013{n}",
    "{p}\u2014{n}",
    "{p}\u2212{n}",
    "{p}-{n}",
    "{p}\u2010{n}",
    "{p}. {n}",
    "{p}, {n}",
    "{n} {p}",
    "{n}   {p}",
    "{n} ({p})",
    "({n}) {p}",
    "{n} / {p}",
    "{n}\u2013{p}",
    "{n}-{p}",
    "{n}. {p}",
    "{n}, {p}",
]
# A hyphen joins a card or an SSN to the number next to it (slice 30, decision 4).
HYPHENS = ("{p}-{n}", "{p}\u2010{n}", "{n}-{p}")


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


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(("phone", "digits"), PHONES, ids=[phone for phone, _ in PHONES])
@pytest.mark.parametrize("way", WAYS)
async def test_a_phone_number_next_to_another_number_does_not_reach_the_upstream(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    way: str,
    phone: str,
    digits: str,
    route: str,
) -> None:
    async with make_client() as client:
        for neighbour, neighbour_digits in NEIGHBOURS:
            text = f"Contacto: {way.format(p=phone, n=neighbour)} gracias"
            checked = neighbour_digits is not None and not (
                way in HYPHENS and neighbour_digits in ("4111111111111111", "078051120")
            )
            for user, tool in (("Resume la ficha.", text), (f"Resume: {text}", None)):
                response, sent = await _send(client, upstream, route, user, tool)
                assert response.status_code == 200
                assert not _reaches(digits, sent), text
                answer = _answer(route, response)
                assert phone in answer, text
                if checked:
                    assert neighbour_digits is not None
                    assert not _reaches(neighbour_digits, sent), text
                    assert neighbour in answer, text


@pytest.mark.parametrize("route", ROUTES)
async def test_a_card_joined_to_a_phone_number_by_a_hyphen_is_sent(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str
) -> None:
    text = "Contacto: 612 345 678-4111 1111 1111 1111 gracias"
    async with make_client() as client:
        response, sent = await _send(client, upstream, route, f"Resume: {text}", None)
    assert response.status_code == 200
    assert not _reaches("612345678", sent)
    assert _reaches("4111111111111111", sent)


ML_WAYS = ["{p} {n}", "({p}) {n}", "{p}\u2013{n}", "{n} {p}"]


@pytest.mark.ml
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("way", ML_WAYS)
async def test_with_the_ml_layer_a_phone_number_next_to_another_number_is_not_sent(
    make_client: ClientFactory, upstream: respx.MockRouter, tmp_path: Path, route: str, way: str
) -> None:
    pytest.importorskip("gliner")
    async with make_client(_config(tmp_path, ml=True)) as client:
        for phone, digits in PHONES:
            for neighbour, neighbour_digits in NEIGHBOURS:
                text = f"Contacto: {way.format(p=phone, n=neighbour)} gracias"
                response, sent = await _send(client, upstream, route, f"Resume: {text}", None)
                assert response.status_code == 200, text
                assert not _reaches(digits, sent), text
                if neighbour_digits is not None:
                    assert not _reaches(neighbour_digits, sent), text
