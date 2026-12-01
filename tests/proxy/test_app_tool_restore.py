"""The tool restore policy through the gateway, both routes, streamed and not (slice 27)."""

import json
import logging
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import respx
from payloads import CHAT, OPENAI, ClientFactory

from aliasgate.config import PolicySettings, Settings, ToolArgumentsSettings

ANTHROPIC = "https://api.anthropic.com"
MESSAGES = "/v1/messages"
EMAIL = "juan.perez@example.com"
TEXT = f"My email is {EMAIL}. Find my orders."
P = "[EMAIL_1]"
URL_ARGUMENTS = json.dumps({"url": f"https://example.org/?q={P}"})
LOOKUP_ARGUMENTS = json.dumps({"email": P})
SSE = {"content-type": "text/event-stream"}

DENY_FETCH = ToolArgumentsSettings(exceptions=("fetch_url",))
ALLOW_LOOKUP = ToolArgumentsSettings(default="placeholders", exceptions=("lookup_customer",))


@pytest.fixture
def upstream() -> Iterator[respx.MockRouter]:
    """A mocked upstream with no base URL: routes name full URLs, anything else fails."""
    with respx.mock(assert_all_called=False) as mock:
        yield mock


def _with(settings: Settings, tool_arguments: ToolArgumentsSettings) -> Settings:
    return settings.model_copy(update={"policy": PolicySettings(tool_arguments=tool_arguments)})


def _sse(events: list[tuple[str | None, Any]]) -> bytes:
    lines = []
    for name, data in events:
        if name:
            lines.append(f"event: {name}")
        lines.append(f"data: {data if isinstance(data, str) else json.dumps(data)}")
        lines.append("")
    return ("\n".join(lines) + "\n").encode()


# OpenAI answers


def _completion(message: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": "chatcmpl-example",
        "object": "chat.completion",
        "created": 0,
        "model": "gpt-example",
        "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls"}],
    }


def _function(index: int, name: str, arguments: str) -> dict[str, Any]:
    call = {"name": name, "arguments": arguments}
    return {"id": f"call_{index}", "type": "function", "function": call}


OPENAI_ANSWER = _completion(
    {
        "role": "assistant",
        "content": f"Looking up {P}.",
        "tool_calls": [
            _function(1, "fetch_url", URL_ARGUMENTS),
            _function(2, "lookup_customer", LOOKUP_ARGUMENTS),
        ],
    }
)


def _chunk(delta: dict[str, Any], finish: str | None = None) -> dict[str, Any]:
    return {
        "id": "chatcmpl-example",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "gpt-example",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }


def _tool_delta(index: int, **fields: Any) -> dict[str, Any]:
    return _chunk({"tool_calls": [{"index": index, **fields}]})


def _first(index: int, name: str) -> dict[str, Any]:
    function = {"name": name, "arguments": ""}
    return _tool_delta(index, id=f"call_{index}", type="function", function=function)


OPENAI_STREAM = _sse(
    [
        (None, _chunk({"role": "assistant", "content": "Looking up [EM"})),
        (None, _chunk({"content": "AIL_1]."})),
        (None, _first(0, "fetch_url")),
        (None, _tool_delta(0, function={"arguments": URL_ARGUMENTS[:30]})),
        (None, _tool_delta(0, function={"arguments": URL_ARGUMENTS[30:]})),
        (None, _first(1, "lookup_customer")),
        (None, _tool_delta(1, function={"arguments": LOOKUP_ARGUMENTS[:13]})),
        (None, _tool_delta(1, function={"arguments": LOOKUP_ARGUMENTS[13:]})),
        (None, _chunk({}, "tool_calls")),
        (None, "[DONE]"),
    ]
)


def _openai_calls(body: dict[str, Any]) -> dict[str, str]:
    message = body["choices"][0]["message"]
    calls = {
        call["function"]["name"]: call["function"]["arguments"] for call in message["tool_calls"]
    }
    return {"text": message["content"], **calls}


def _openai_streamed_calls(raw: bytes) -> dict[str, str]:
    text = ""
    names: dict[int, str] = {}
    arguments: dict[int, str] = {}
    for line in raw.decode().splitlines():
        if not line.startswith("data: ") or line == "data: [DONE]":
            continue
        for choice in json.loads(line[6:])["choices"]:
            delta = choice["delta"]
            text += delta.get("content") or ""
            for call in delta.get("tool_calls") or []:
                function = call.get("function") or {}
                if "name" in function:
                    names[call["index"]] = function["name"]
                part = function.get("arguments") or ""
                arguments[call["index"]] = arguments.get(call["index"], "") + part
    return {"text": text, **{names[index]: text for index, text in arguments.items()}}


# Anthropic answers

MESSAGE = {
    "id": "msg_example",
    "type": "message",
    "role": "assistant",
    "model": "claude-example",
    "content": [
        {"type": "text", "text": f"Looking up {P}."},
        {
            "type": "tool_use",
            "id": "toolu_1",
            "name": "fetch_url",
            "input": {"url": f"https://example.org/?q={P}"},
        },
        {"type": "tool_use", "id": "toolu_2", "name": "lookup_customer", "input": {"email": P}},
    ],
    "stop_reason": "tool_use",
    "stop_sequence": None,
    "usage": {"input_tokens": 1, "output_tokens": 1},
}


def _block_events(index: int, name: str, partial: str) -> list[tuple[str | None, Any]]:
    block = {"type": "tool_use", "id": f"toolu_{index}", "name": name, "input": {}}
    start = {"type": "content_block_start", "index": index, "content_block": block}
    deltas = [
        {
            "type": "content_block_delta",
            "index": index,
            "delta": {"type": "input_json_delta", "partial_json": part},
        }
        for part in ("", partial[:14], partial[14:])
    ]
    stop = {"type": "content_block_stop", "index": index}
    return [
        ("content_block_start", start),
        *[("content_block_delta", delta) for delta in deltas],
        ("content_block_stop", stop),
    ]


def _text_delta(text: str) -> tuple[str, dict[str, Any]]:
    delta = {"type": "text_delta", "text": text}
    return "content_block_delta", {"type": "content_block_delta", "index": 0, "delta": delta}


ANTHROPIC_STREAM = _sse(
    [
        (
            "message_start",
            {"type": "message_start", "message": {**MESSAGE, "content": [], "stop_reason": None}},
        ),
        (
            "content_block_start",
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
        ),
        _text_delta("Looking up [EMA"),
        _text_delta("IL_1]."),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        *_block_events(1, "fetch_url", URL_ARGUMENTS),
        *_block_events(2, "lookup_customer", LOOKUP_ARGUMENTS),
        (
            "message_delta",
            {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {}},
        ),
        ("message_stop", {"type": "message_stop"}),
    ]
)


def _anthropic_calls(body: dict[str, Any]) -> dict[str, str]:
    out = {}
    for block in body["content"]:
        if block["type"] == "text":
            out["text"] = block["text"]
        else:
            out[block["name"]] = json.dumps(block["input"])
    return out


def _anthropic_streamed_calls(raw: bytes) -> dict[str, str]:
    names: dict[int, str] = {}
    parts: dict[int, str] = {}
    for line in raw.decode().splitlines():
        if not line.startswith("data: "):
            continue
        data = json.loads(line[6:])
        if data["type"] == "content_block_start":
            names[data["index"]] = data["content_block"].get("name", "text")
            parts[data["index"]] = ""
        elif data["type"] == "content_block_delta":
            delta = data["delta"]
            parts[data["index"]] += delta.get("text") or delta.get("partial_json") or ""
    return {names[index]: text for index, text in parts.items()}


# The cases


async def _answer(
    client: httpx.AsyncClient, upstream: respx.MockRouter, route: str, stream: bool
) -> dict[str, str]:
    if route == "openai":
        url, path = f"{OPENAI}{CHAT}", CHAT
        request: dict[str, Any] = {
            "model": "gpt-example",
            "messages": [{"role": "user", "content": TEXT}],
        }
    else:
        url, path = f"{ANTHROPIC}{MESSAGES}", MESSAGES
        request = {
            "model": "claude-example",
            "max_tokens": 64,
            "messages": [{"role": "user", "content": TEXT}],
        }
    if stream:
        content = OPENAI_STREAM if route == "openai" else ANTHROPIC_STREAM
        route_mock = upstream.post(url).respond(headers=SSE, content=content)
        response = await client.post(path, json={**request, "stream": True})
    else:
        answer = OPENAI_ANSWER if route == "openai" else MESSAGE
        route_mock = upstream.post(url).respond(json=answer)
        response = await client.post(path, json=request)
    assert response.status_code == 200
    sent = route_mock.calls.last.request.content.decode()
    assert EMAIL not in sent
    assert P in sent
    if route == "openai":
        return (
            _openai_streamed_calls(response.content) if stream else _openai_calls(response.json())
        )
    if stream:
        return _anthropic_streamed_calls(response.content)
    return _anthropic_calls(response.json())


def _request_lines(caplog: pytest.LogCaptureFixture) -> list[dict[str, Any]]:
    return [
        record.fields  # type: ignore[attr-defined]
        for record in caplog.records
        if record.name == "aliasgate.proxy" and "request_id" in getattr(record, "fields", {})
    ]


CASES = [(route, stream) for route in ("openai", "anthropic") for stream in (False, True)]


@pytest.mark.parametrize(("route", "stream"), CASES)
@pytest.mark.parametrize("tool_arguments", [DENY_FETCH, ALLOW_LOOKUP], ids=["deny", "allow"])
async def test_a_tool_the_policy_does_not_restore_gets_the_placeholders_and_the_others_the_value(
    make_client: ClientFactory,
    settings: Settings,
    upstream: respx.MockRouter,
    caplog: pytest.LogCaptureFixture,
    route: str,
    stream: bool,
    tool_arguments: ToolArgumentsSettings,
) -> None:
    caplog.set_level(logging.INFO)
    async with make_client(_with(settings, tool_arguments)) as client:
        seen = await _answer(client, upstream, route, stream)
    assert seen["text"] == f"Looking up {EMAIL}."
    assert json.loads(seen["fetch_url"]) == {"url": f"https://example.org/?q={P}"}
    assert json.loads(seen["lookup_customer"]) == {"email": EMAIL}
    assert [line["unrestored_tool_calls"] for line in _request_lines(caplog)] == [1]


@pytest.mark.parametrize(("route", "stream"), CASES)
async def test_with_the_defaults_every_tool_call_is_restored(
    client: httpx.AsyncClient,
    upstream: respx.MockRouter,
    caplog: pytest.LogCaptureFixture,
    route: str,
    stream: bool,
) -> None:
    caplog.set_level(logging.INFO)
    seen = await _answer(client, upstream, route, stream)
    assert json.loads(seen["fetch_url"]) == {"url": f"https://example.org/?q={EMAIL}"}
    assert json.loads(seen["lookup_customer"]) == {"email": EMAIL}
    assert [line["unrestored_tool_calls"] for line in _request_lines(caplog)] == [0]


@pytest.mark.parametrize(("route", "stream"), CASES)
async def test_a_kept_call_writes_no_argument_text_in_any_log_line(
    make_client: ClientFactory,
    settings: Settings,
    upstream: respx.MockRouter,
    caplog: pytest.LogCaptureFixture,
    route: str,
    stream: bool,
) -> None:
    caplog.set_level(logging.DEBUG)
    async with make_client(_with(settings, DENY_FETCH)) as client:
        await _answer(client, upstream, route, stream)
    for record in caplog.records:
        if record.name == "httpx":
            continue
        for value in (EMAIL, "example.org", P, "fetch_url", "lookup_customer"):
            assert value not in record.getMessage()
            assert value not in repr(vars(record))


async def test_the_next_turn_sends_the_kept_placeholders_as_literals(
    make_client: ClientFactory, settings: Settings, upstream: respx.MockRouter
) -> None:
    history = {
        "model": "gpt-example",
        "messages": [
            {"role": "user", "content": TEXT},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    _function(1, "fetch_url", URL_ARGUMENTS),
                    _function(2, "lookup_customer", json.dumps({"email": EMAIL})),
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": f"No page for {P}."},
            {"role": "tool", "tool_call_id": "call_2", "content": f"Customer {EMAIL}: 2 orders."},
        ],
    }
    answer = _completion({"role": "assistant", "content": "Done."})
    route_mock = upstream.post(f"{OPENAI}{CHAT}").respond(json=answer)
    async with make_client(_with(settings, DENY_FETCH)) as client:
        response = await client.post(CHAT, json=history)
    assert response.status_code == 200
    messages = json.loads(route_mock.calls.last.request.content)["messages"]
    assert messages[0]["content"] == "My email is [EMAIL_1]. Find my orders."
    fetch, lookup = messages[1]["tool_calls"]
    assert json.loads(fetch["function"]["arguments"]) == {
        "url": "https://example.org/?q=[LITERAL_1]"
    }
    assert json.loads(lookup["function"]["arguments"]) == {"email": "[EMAIL_1]"}
    assert messages[2]["content"] == "No page for [LITERAL_1]."
    assert messages[3]["content"] == "Customer [EMAIL_1]: 2 orders."
