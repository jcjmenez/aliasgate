"""Values written with other forms of digits and letters, through the gateway, on both routes
(slice 33).

Each value is written in each way of the reproduction in the slice file that changes it, once as
a tool result and once pasted into the user message. The upstream answer echoes every
placeholder it received.
"""

import html
import json
import re
import unicodedata
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import httpx
import pytest
import respx
import yaml
from payloads import CHAT, OPENAI, ClientFactory

from aliasgate.config import Settings, load_settings
from aliasgate.placeholders import TOLERANT
from test_forms import DIGIT_FORMS, FORM_VALUES, FORM_WAYS, digits_in, form_context

ANTHROPIC = "https://api.anthropic.com"
MESSAGES = "/v1/messages"

TERMS = [
    {"term": "Ana María López", "type": "PERSON"},
    {"term": "Oficina Norte-Sur S.L.", "type": "ORG"},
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
    return " | ".join(dict.fromkeys(p for p in found if "LITERAL" not in p))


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


# An independent reading of what the provider's model could read: JSON escapes, character
# references and percent escapes decoded, then NFKC with every decimal digit as ASCII, every
# whitespace, hyphen, dash and format character removed, and the text case-folded.
_JSON_ESCAPE = re.compile(re.escape(chr(92)) + "u([0-9a-fA-F]{4})")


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


def _fold(text: str) -> str:
    out = []
    for char in unicodedata.normalize("NFKC", text):
        if unicodedata.category(char) == "Nd":
            out.append(str(unicodedata.decimal(char)))
        elif not (char.isspace() or unicodedata.category(char) in ("Pd", "Cf", "Sm")):
            out.append(char)
    return "".join(out).casefold()


def _readable(body: bytes) -> list[str]:
    views = []
    for text in _strings(json.loads(body)):
        for _ in range(3):
            views.append(_fold(text))
            text = unquote(html.unescape(_JSON_ESCAPE.sub(lambda m: chr(int(m[1], 16)), text)))
    return views


def _reaches(fragments: tuple[str, ...], sent: bytes) -> bool:
    return any(fragment in view for view in _readable(sent) for fragment in fragments)


# Fragments that alone identify each value of the reproduction, read as _readable reads.
FRAGMENTS = {
    "ssn": ("078051120",),
    "card": ("41111111",),
    "iban": ("210004184502",),
    "dni": ("12345678z",),
    "phone": ("612345678",),
    "email": ("fiona.fl", "flores@ex"),
    "person": ("lópez", "anamaría"),
    "organisation": ("nortesur",),
}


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

# (way, value id, the text that writes the value, the value as the answer restores it)
PLACEMENTS = [
    pytest.param(
        route, hold(form_context(name, change(value, at))), change(value, at), name,
        id=f"{way}-{name}-{route}",
    )
    for way, change, hold in FORM_WAYS
    for name, value, at in FORM_VALUES
    if change(value, at) != value
    for route in ROUTES
]  # fmt: skip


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


@pytest.mark.parametrize(("route", "text", "restored", "name"), PLACEMENTS)
async def test_a_value_written_in_another_form_does_not_reach_the_upstream(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    route: str,
    text: str,
    restored: str,
    name: str,
) -> None:
    async with make_client() as client:
        for user, tool in (("Summarise the page.", text), (f"Summarise this: {text}", None)):
            response, sent = await _send(client, upstream, route, user, tool)
            assert response.status_code == 200
            assert not _reaches(FRAGMENTS[name], sent)
            assert restored in _answer(route, response)


@pytest.mark.parametrize("route", ROUTES)
async def test_a_card_in_another_form_in_an_unread_field_fails_the_leak_audit(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str
) -> None:
    path, body = ROUTES[route]("Pay with 4111 1111 1111 1111.", None)
    note = digits_in(DIGIT_FORMS["arabic-indic"], "4111 1111 1111 1111")
    async with make_client() as client:
        response = await client.post(path, json={**body, "x_note": note})
    assert response.status_code == 500
    assert "leak_audit_failed" in response.text  # the code, or Anthropic's message
    assert not upstream.calls


ML_VALUES = [
    ("ssn", "078-05-1120", 5, ("078051120",)),
    ("ml-person", "Lucía Fernández Gil", None, ("fernández", "lucía")),
]


def _changes(change: Callable[[str, int | None], str]) -> list[tuple[str, str, tuple[str, ...]]]:
    """The ML values that a way changes, with the text that holds each and its fragments."""
    return [
        (name, form_context(name, change(value, at)), fragments)
        for name, value, at, fragments in ML_VALUES
        if change(value, at) != value
    ]


@pytest.mark.ml
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(("way", "change", "hold"), FORM_WAYS, ids=[w for w, _, _ in FORM_WAYS])
async def test_with_the_ml_layer_a_person_or_an_ssn_in_another_form_is_not_sent(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    tmp_path: Path,
    route: str,
    way: str,
    change: Callable[[str, int | None], str],
    hold: Callable[[str], str],
) -> None:
    pytest.importorskip("gliner")
    async with make_client(_config(tmp_path, ml=True)) as client:
        for name, written, fragments in _changes(change):
            text = hold(written)
            for user, tool in (("Summarise the page.", text), (f"Summarise this: {text}", None)):
                response, sent = await _send(client, upstream, route, user, tool)
                assert response.status_code == 200, (way, name)
                assert not _reaches(fragments, sent), (way, name)
