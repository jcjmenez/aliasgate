"""A US SSN without hyphens as the value of a key that names it, through the gateway, on both
routes (slice 35).

Each form of the SSN is the value of each key of the reproduction in the slice file, in each
shape and place. The upstream answer echoes every placeholder it received.
"""

import json
import unicodedata
from collections.abc import Callable, Iterator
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

SSN_KEYS = [
    "ssn", "SSN", "Ssn", "customer_ssn", "customerSSN", "ssn_number", "ssnNumber",
    "social_security_number", "socialSecurityNumber", "SocialSecurityNumber",
    "social-security-number", "Social Security Number", "social_security", "SSN#",
]  # fmt: skip
OTHER_KEYS = ["order_id", "account", "zip", "id", "tax_id", "tin", "ss_number", "session"]
# (id, the JSON value, its digits)
FORMS: list[tuple[str, Any, str]] = [
    ("bare", "078051120", "078051120"),
    ("spaced", "078 05 1120", "078051120"),
    ("number", 219099999, "219099999"),
]


def _shapes(key: str, value: Any) -> list[tuple[str, dict[str, Any]]]:
    return [
        ("flat", {key: value}),
        ("nested", {"customer": {"name": "x", key: value}}),
        ("list", {key: [value, "x"]}),
        ("object-in-a-list", {"people": [{key: value}]}),
    ]


type Request = tuple[str, str, dict[str, Any]]


def _openai_arguments(arguments: dict[str, Any]) -> Request:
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
    return "openai", CHAT, {"model": "gpt-example", "messages": messages}


def _openai_metadata(metadata: dict[str, Any]) -> Request | None:
    """Metadata holds string values only, as the API takes them."""
    if not all(isinstance(value, str) for value in metadata.values()):
        return None
    body = {
        "model": "gpt-example",
        "messages": [{"role": "user", "content": "Hi"}],
        "metadata": metadata,
    }
    return "openai", CHAT, body


def _anthropic_input(tool_input: dict[str, Any]) -> Request:
    use = {"type": "tool_use", "id": "toolu_1", "name": "lookup", "input": tool_input}
    result = {"type": "tool_result", "tool_use_id": "toolu_1", "content": "done"}
    messages = [
        {"role": "user", "content": "Look it up."},
        {"role": "assistant", "content": [use]},
        {"role": "user", "content": [result]},
    ]
    return (
        "anthropic",
        MESSAGES,
        {"model": "claude-example", "max_tokens": 64, "messages": messages},
    )


def _anthropic_examples(example: dict[str, Any]) -> Request:
    tool = {
        "name": "lookup",
        "description": "Look up a customer.",
        "input_schema": {"type": "object"},
        "input_examples": [example],
    }
    body = {
        "model": "claude-example",
        "max_tokens": 64,
        "tools": [tool],
        "messages": [{"role": "user", "content": "Hi"}],
    }
    return "anthropic", MESSAGES, body


PLACES: dict[str, Callable[[dict[str, Any]], Request | None]] = {
    "openai-arguments": _openai_arguments,
    "openai-metadata": _openai_metadata,
    "anthropic-input": _anthropic_input,
    "anthropic-input-examples": _anthropic_examples,
}


def _config(tmp_path: Path, *, ml: bool = False) -> Settings:
    path = tmp_path / "aliasgate.yaml"
    path.write_text(yaml.safe_dump({"detection": {"ml": {"enabled": ml}}}), encoding="utf-8")
    return load_settings(path, env={})


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Default settings: the rules with their defaults, no dictionary."""
    return _config(tmp_path)


@pytest.fixture
def upstream() -> Iterator[respx.MockRouter]:
    """Both mocked APIs, answering with every placeholder they received."""
    with respx.mock(assert_all_called=False) as mock:
        mock.post(f"{OPENAI}{CHAT}", name="openai").mock(side_effect=_echo_openai)
        mock.post(f"{ANTHROPIC}{MESSAGES}", name="anthropic").mock(side_effect=_echo_anthropic)
        yield mock


def _placeholders(request: httpx.Request) -> list[str]:
    found = (match.group() for match in TOLERANT.finditer(request.content.decode()))
    return list(dict.fromkeys(found))


def _echo_openai(request: httpx.Request) -> httpx.Response:
    message = {"role": "assistant", "content": f"Seen: {' | '.join(_placeholders(request))}"}
    choice = {"index": 0, "message": message, "finish_reason": "stop"}
    return httpx.Response(200, json={"id": "x", "object": "chat.completion", "choices": [choice]})


def _echo_anthropic(request: httpx.Request) -> httpx.Response:
    body = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "content": [{"type": "text", "text": f"Seen: {' | '.join(_placeholders(request))}"}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
    return httpx.Response(200, json=body)


# An independent reading of the body: every string, key and number, NFKC, with every whitespace
# and every hyphen or dash removed.
def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, bool) or value is None:
        return
    elif isinstance(value, int | float):
        yield str(value)
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _reaches(digits: str, sent: bytes) -> bool:
    for text in _strings(json.loads(sent)):
        view = unicodedata.normalize("NFKC", text)
        view = "".join(c for c in view if not c.isspace() and unicodedata.category(c) != "Pd")
        if digits in view:
            return True
    return False


async def _send(
    client: httpx.AsyncClient, upstream: respx.MockRouter, request: Request
) -> tuple[httpx.Response, bytes]:
    route, path, body = request
    response = await client.post(path, json=body)
    return response, upstream[route].calls.last.request.content


@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("key", SSN_KEYS)
async def test_a_bare_ssn_under_a_key_that_names_it_does_not_reach_the_upstream(
    make_client: ClientFactory, upstream: respx.MockRouter, place: str, key: str
) -> None:
    async with make_client() as client:
        for form, value, digits in FORMS:
            for shape, container in _shapes(key, value):
                request = PLACES[place](container)
                if request is None:
                    continue
                response, sent = await _send(client, upstream, request)
                assert response.status_code == 200, (form, shape)
                assert not _reaches(digits, sent), (form, shape)


def _answer_openai(request: httpx.Request) -> httpx.Response:
    arguments = json.dumps({"ssn": _placeholders(request)[0]})
    call = {
        "id": "call_2",
        "type": "function",
        "function": {"name": "lookup", "arguments": arguments},
    }
    message = {"role": "assistant", "content": None, "tool_calls": [call]}
    choice = {"index": 0, "message": message, "finish_reason": "tool_calls"}
    return httpx.Response(200, json={"id": "x", "object": "chat.completion", "choices": [choice]})


def _answer_anthropic(request: httpx.Request) -> httpx.Response:
    use = {"type": "tool_use", "id": "toolu_2", "name": "lookup"}
    body = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "content": [{**use, "input": {"ssn": _placeholders(request)[0]}}],
        "stop_reason": "tool_use",
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
    return httpx.Response(200, json=body)


async def test_an_answer_calling_the_tool_with_the_placeholder_gets_the_ssn_back(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    upstream["openai"].mock(side_effect=_answer_openai)
    upstream["anthropic"].mock(side_effect=_answer_anthropic)
    _, path, body = _openai_arguments({"ssn": "078051120"})
    message = (await client.post(path, json=body)).json()["choices"][0]["message"]
    assert json.loads(message["tool_calls"][0]["function"]["arguments"]) == {"ssn": "078051120"}
    _, path, body = _anthropic_input({"ssn": "078051120"})
    content = (await client.post(path, json=body)).json()["content"]
    assert content[0]["input"] == {"ssn": "078051120"}


async def test_the_same_ssn_in_the_user_message_gets_the_same_placeholder(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    _, path, body = _openai_arguments({"ssn": "078051120"})
    body["messages"][0]["content"] = "Is 078051120 still valid?"
    await client.post(path, json=body)
    sent = json.loads(upstream["openai"].calls.last.request.content)
    assert sent["messages"][0]["content"] == "Is [NATIONAL_ID_1] still valid?"
    arguments = json.loads(sent["messages"][1]["tool_calls"][0]["function"]["arguments"])
    assert arguments == {"ssn": "[NATIONAL_ID_1]"}


@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("key", OTHER_KEYS)
async def test_a_bare_ssn_under_a_key_that_names_no_ssn_is_sent(
    make_client: ClientFactory, upstream: respx.MockRouter, place: str, key: str
) -> None:
    request = PLACES[place]({key: "078051120"})
    assert request is not None
    async with make_client() as client:
        response, sent = await _send(client, upstream, request)
    assert response.status_code == 200
    assert _reaches("078051120", sent)


@pytest.mark.parametrize(
    "place", ["openai-arguments", "anthropic-input", "anthropic-input-examples"]
)
async def test_a_bare_ssn_under_an_object_named_like_an_ssn_is_sent(
    make_client: ClientFactory, upstream: respx.MockRouter, place: str
) -> None:
    request = PLACES[place]({"ssn": {"value": "078051120"}})
    assert request is not None
    async with make_client() as client:
        response, sent = await _send(client, upstream, request)
    assert response.status_code == 200
    assert _reaches("078051120", sent)


def _openai_schema(property_schema: dict[str, Any]) -> Request:
    parameters = {"type": "object", "properties": {"ssn": property_schema}}
    tool = {"type": "function", "function": {"name": "lookup", "parameters": parameters}}
    body = {
        "model": "gpt-example",
        "messages": [{"role": "user", "content": "Hi"}],
        "tools": [tool],
    }
    return "openai", CHAT, body


def _anthropic_schema(property_schema: dict[str, Any]) -> Request:
    schema = {"type": "object", "properties": {"ssn": property_schema}}
    body = {
        "model": "claude-example",
        "max_tokens": 64,
        "tools": [{"name": "lookup", "input_schema": schema}],
        "messages": [{"role": "user", "content": "Hi"}],
    }
    return "anthropic", MESSAGES, body


@pytest.mark.parametrize("build", [_openai_schema, _anthropic_schema], ids=["openai", "anthropic"])
@pytest.mark.parametrize(
    "property_schema",
    [
        {"type": "string", "examples": ["078051120"]},
        {"type": "string", "default": "078051120"},
        {"type": "string", "enum": ["078051120"]},
        {"type": "string", "const": "078051120"},
    ],
    ids=["examples", "default", "enum", "const"],
)
async def test_a_bare_ssn_in_a_tool_schema_property_named_like_an_ssn_is_sent(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    build: Callable[[dict[str, Any]], Request],
    property_schema: dict[str, Any],
) -> None:
    async with make_client() as client:
        response, sent = await _send(client, upstream, build(property_schema))
    assert response.status_code == 200
    assert _reaches("078051120", sent)


@pytest.mark.ml
@pytest.mark.parametrize("place", PLACES)
async def test_with_the_ml_layer_a_bare_ssn_under_a_key_that_names_it_does_not_reach_the_upstream(
    make_client: ClientFactory, upstream: respx.MockRouter, tmp_path: Path, place: str
) -> None:
    pytest.importorskip("gliner")
    async with make_client(_config(tmp_path, ml=True)) as client:
        for key in ("ssn", "socialSecurityNumber", "Social Security Number"):
            for form, value, digits in FORMS:
                for shape, container in _shapes(key, value)[:2]:
                    request = PLACES[place](container)
                    if request is None:
                        continue
                    response, sent = await _send(client, upstream, request)
                    assert response.status_code == 200, (key, form, shape)
                    assert not _reaches(digits, sent), (key, form, shape)
