"""Citations of earlier answers never reach the provider (slice 41). Synthetic values only."""

import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import respx
from payloads import CHAT, OPENAI, chat_response

from aliasgate.dialects.sse import SSEParser

ANTHROPIC = "https://api.anthropic.com"
MESSAGES = "/v1/messages"
COUNT_TOKENS = "/v1/messages/count_tokens"
EMAIL = "juan.perez@example.com"
HEADERS = {"x-api-key": "sk-" + "x" * 24, "anthropic-version": "2023-06-01"}
SSE = {"content-type": "text/event-stream; charset=utf-8"}
ANNOTATION = {
    "type": "url_citation",
    "url_citation": {
        "title": f"Profile of {EMAIL}",
        "url": f"https://example.com/people/{EMAIL}",
        "start_index": 0,
        "end_index": 9,
    },
}
CITATION = {
    "type": "web_search_result_location",
    "cited_text": f"Mail {EMAIL}",
    "encrypted_index": "ZW5jcnlwdGVkLWV4YW1wbGU=",
    "title": f"Profile of {EMAIL}",
    "url": f"https://example.com/people/{EMAIL}",
}
MESSAGE = {
    "id": "msg_example01",
    "type": "message",
    "role": "assistant",
    "model": "claude-example",
    "content": [{"type": "text", "text": "ok"}],
    "stop_reason": "end_turn",
    "stop_sequence": None,
    "usage": {"input_tokens": 20, "output_tokens": 10},
}


@pytest.fixture
def upstream() -> Iterator[respx.MockRouter]:
    """A mocked upstream with no base URL: routes name full URLs, anything else fails."""
    with respx.mock(assert_all_called=False) as mock:
        yield mock


def _openai(first: str) -> dict[str, Any]:
    return {
        "model": "gpt-example",
        "messages": [
            {"role": "user", "content": first},
            {"role": "assistant", "content": "Found it.", "annotations": [ANNOTATION]},
            {"role": "user", "content": "More, please."},
        ],
    }


def _spoken(first: str) -> dict[str, Any]:
    audio = {"id": "audio_example", "transcript": f"It is {EMAIL}."}
    return {
        "model": "gpt-example",
        "messages": [
            {"role": "user", "content": first},
            {"role": "assistant", "content": None, "audio": audio},
            {"role": "user", "content": "More, please."},
        ],
    }


def _anthropic(first: str, **fields: Any) -> dict[str, Any]:
    cited = {"type": "text", "text": "Found it.", "citations": [CITATION]}
    return {
        "model": "claude-example",
        "max_tokens": 64,
        "messages": [
            {"role": "user", "content": first},
            {"role": "assistant", "content": [cited]},
            {"role": "user", "content": "More, please."},
        ],
        **fields,
    }


def _sent(route: respx.Route) -> dict[str, Any]:
    body: dict[str, Any] = json.loads(route.calls.last.request.content)
    return body


def _sse(*events: dict[str, Any]) -> bytes:
    return b"".join(
        f"event: {data['type']}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()
        for data in events
    )


def _client_events(body: bytes) -> list[dict[str, Any]]:
    parser = SSEParser()
    return [json.loads(event.data) for event in parser.feed(body) + parser.end()]


async def test_annotations_never_reach_the_openai_upstream(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    route = upstream.post(OPENAI + CHAT).respond(json=chat_response("ok"))
    response = await client.post(CHAT, json=_openai("Who is it?"))
    assert response.status_code == 200
    assert _sent(route)["messages"][1] == {"role": "assistant", "content": "Found it."}
    assert b"juan.perez" not in route.calls.last.request.content


async def test_an_audio_transcript_never_reaches_the_openai_upstream(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    route = upstream.post(OPENAI + CHAT).respond(json=chat_response("ok"))
    response = await client.post(CHAT, json=_spoken("Who is it?"))
    assert response.status_code == 200
    assert _sent(route)["messages"][1] == {
        "role": "assistant",
        "content": None,
        "audio": {"id": "audio_example"},
    }
    assert b"juan.perez" not in route.calls.last.request.content


async def test_an_audio_that_is_not_an_object_is_rejected_without_calling_the_upstream(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    route = upstream.post(OPENAI + CHAT).respond(json=chat_response("ok"))
    request = _spoken("Who is it?")
    request["messages"][1]["audio"] = f"It is {EMAIL}."
    response = await client.post(CHAT, json=request)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "malformed_request"
    assert "juan.perez" not in response.text
    assert not route.called


@pytest.mark.parametrize("path", [MESSAGES, COUNT_TOKENS])
async def test_citations_never_reach_the_anthropic_upstream(
    client: httpx.AsyncClient, upstream: respx.MockRouter, path: str
) -> None:
    answer = MESSAGE if path == MESSAGES else {"input_tokens": 12}
    route = upstream.post(ANTHROPIC + path).respond(json=answer)
    request = _anthropic("Who is it?")
    if path == COUNT_TOKENS:
        del request["max_tokens"]
    response = await client.post(path, json=request, headers=HEADERS)
    assert response.status_code == 200
    assert _sent(route)["messages"][1]["content"] == [{"type": "text", "text": "Found it."}]
    assert b"juan.perez" not in route.calls.last.request.content


@pytest.mark.parametrize("route_name", ["openai", "openai-audio", "anthropic"])
async def test_a_value_also_in_the_text_is_replaced_instead_of_rejected(
    client: httpx.AsyncClient, upstream: respx.MockRouter, route_name: str
) -> None:
    first = f"Write to {EMAIL}."
    if route_name.startswith("openai"):
        route = upstream.post(OPENAI + CHAT).respond(json=chat_response("ok"))
        request = _openai(first) if route_name == "openai" else _spoken(first)
        response = await client.post(CHAT, json=request)
    else:
        route = upstream.post(ANTHROPIC + MESSAGES).respond(json=MESSAGE)
        response = await client.post(MESSAGES, json=_anthropic(first), headers=HEADERS)
    assert response.status_code == 200
    assert _sent(route)["messages"][0]["content"] == "Write to [EMAIL_1]."
    assert b"juan.perez" not in route.calls.last.request.content


def _stream_start() -> list[dict[str, Any]]:
    return [
        {"type": "message_start", "message": {**MESSAGE, "content": []}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    ]


async def test_a_streamed_answer_with_citations_is_restored_and_keeps_them(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    citation = {
        "type": "web_search_result_location",
        "cited_text": "A page about [EMAIL_1]",
        "encrypted_index": "ZW5jcnlwdGVkLWV4YW1wbGU=",
        "title": "A page",
        "url": "https://example.com/page",
    }
    body = _sse(
        *_stream_start(),
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "citations_delta", "citation": citation},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": "Write to [EMAIL_1]."},
        },
        {"type": "content_block_stop", "index": 0},
        {"type": "message_stop"},
    )
    upstream.post(ANTHROPIC + MESSAGES).respond(headers=SSE, content=body)
    request = _anthropic(f"Write to {EMAIL}.", stream=True)
    response = await client.post(MESSAGES, json=request, headers=HEADERS)
    deltas = [data["delta"] for data in _client_events(response.content) if "delta" in data]
    assert deltas[0] == {"type": "citations_delta", "citation": citation}
    assert "".join(delta.get("text", "") for delta in deltas) == f"Write to {EMAIL}."


async def test_a_streamed_error_event_reaches_the_client_restored(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    error = {"type": "error", "error": {"type": "overloaded_error", "message": "[EMAIL_1]?"}}
    body = _sse(
        *_stream_start(),
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": "Hello"},
        },
        error,
    )
    upstream.post(ANTHROPIC + MESSAGES).respond(headers=SSE, content=body)
    request = _anthropic(f"Write to {EMAIL}.", stream=True)
    response = await client.post(MESSAGES, json=request, headers=HEADERS)
    errors = [data for data in _client_events(response.content) if data["type"] == "error"]
    assert errors == [
        {"type": "error", "error": {"type": "overloaded_error", "message": f"{EMAIL}?"}}
    ]
