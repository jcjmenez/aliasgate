"""Request headers through the gateway: only the allow list reaches the provider (slice 40)."""

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
import yaml
from hygiene import capture_everything, gateway_records
from payloads import CHAT, OPENAI, PROXY_HEADERS, ClientFactory, chat_request, chat_response

from aliasgate.config import Settings, load_settings
from aliasgate.proxy.app import JsonFormatter, create_app

ANTHROPIC = "https://api.anthropic.com"
MESSAGES = "/v1/messages"
MESSAGE = {
    "id": "msg_example",
    "type": "message",
    "role": "assistant",
    "model": "claude-example",
    "content": [{"type": "text", "text": "ok"}],
    "stop_reason": "end_turn",
    "usage": {"input_tokens": 1, "output_tokens": 1},
}
ROUTES: dict[str, tuple[str, str, dict[str, Any], dict[str, str]]] = {
    "openai": (
        OPENAI + CHAT,
        CHAT,
        chat_request("Hello"),
        {"authorization": "Bearer " + "k" * 24},
    ),
    "anthropic": (
        ANTHROPIC + MESSAGES,
        MESSAGES,
        {
            "model": "claude-example",
            "max_tokens": 16,
            "messages": [{"role": "user", "content": "Hello"}],
        },
        {"x-api-key": "k" * 24, "anthropic-version": "2023-06-01"},
    ),
    "anthropic-count-tokens": (
        ANTHROPIC + MESSAGES + "/count_tokens",
        MESSAGES + "/count_tokens",
        {"model": "claude-example", "messages": [{"role": "user", "content": "Hello"}]},
        {"x-api-key": "k" * 24, "anthropic-version": "2023-06-01"},
    ),
    "openai-streamed": (
        OPENAI + CHAT,
        CHAT,
        chat_request("Hello", stream=True),
        {"authorization": "Bearer " + "k" * 24},
    ),
}
CLIENT = {"user-agent": "example-client/1.0"}


def _config(tmp_path: Path, **upstreams: Any) -> Settings:
    path = tmp_path / "aliasgate.yaml"
    path.write_text(yaml.safe_dump({"upstreams": upstreams}), encoding="utf-8")
    return load_settings(path, env={})


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Default settings, with the OpenAI model list passed through."""
    return _config(tmp_path, passthrough_paths=["openai GET /v1/models"])


@pytest.fixture
def upstream() -> Iterator[respx.MockRouter]:
    """Both mocked APIs, answering a minimal message."""
    with respx.mock(assert_all_called=False) as mock:
        mock.post(OPENAI + CHAT).respond(json=chat_response("ok"))
        mock.post(ANTHROPIC + MESSAGES).respond(json=MESSAGE)
        mock.post(ANTHROPIC + MESSAGES + "/count_tokens").respond(json={"input_tokens": 3})
        mock.get(OPENAI + "/v1/models").respond(json={"object": "list", "data": []})
        yield mock


def _sent(upstream: respx.MockRouter) -> httpx.Headers:
    return upstream.calls.last.request.headers


def _request_lines(caplog: pytest.LogCaptureFixture) -> list[dict[str, Any]]:
    return [
        record.fields  # type: ignore[attr-defined]
        for record in caplog.records
        if record.name == "aliasgate.proxy" and record.getMessage() == "request"
    ]


@pytest.mark.parametrize("route", ROUTES)
async def test_headers_an_authenticating_proxy_adds_reach_neither_upstream(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str
) -> None:
    _, path, body, credentials = ROUTES[route]
    async with make_client() as client:
        response = await client.post(
            path, json=body, headers={**credentials, **CLIENT, **PROXY_HEADERS}
        )
    assert response.status_code == 200
    sent = _sent(upstream)
    assert [name for name in PROXY_HEADERS if name in sent] == []
    for name, value in {**credentials, **CLIENT}.items():
        assert sent[name] == value


async def test_a_passthrough_request_forwards_only_allowed_headers(
    make_client: ClientFactory, upstream: respx.MockRouter
) -> None:
    token = "Bearer " + "y" * 32
    async with make_client() as client:
        response = await client.get("/v1/models", headers={"authorization": token, **PROXY_HEADERS})
    assert response.status_code == 200
    sent = _sent(upstream)
    assert sent["authorization"] == token
    assert [name for name in PROXY_HEADERS if name in sent] == []


async def test_a_configured_header_reaches_the_upstream(
    make_client: ClientFactory, upstream: respx.MockRouter, tmp_path: Path
) -> None:
    custom = _config(tmp_path, forward_headers=["X-Trace-Id"])
    _, path, body, credentials = ROUTES["openai"]
    headers = {**credentials, "x-trace-id": "trace-example", "cookie": "a=1"}
    async with make_client(custom) as client:
        response = await client.post(path, json=body, headers=headers)
    assert response.status_code == 200
    sent = _sent(upstream)
    assert sent["x-trace-id"] == "trace-example"
    assert "cookie" not in sent


async def test_the_request_log_line_counts_the_headers_left_out(
    make_client: ClientFactory, upstream: respx.MockRouter, caplog: pytest.LogCaptureFixture
) -> None:
    capture = capture_everything(caplog)
    _, path, body, credentials = ROUTES["openai"]
    async with make_client() as client:
        await client.post(path, json=body, headers={**credentials, **CLIENT, **PROXY_HEADERS})
        await client.post(path, json=body, headers={**credentials, **CLIENT})
    assert [line["dropped_headers"] for line in _request_lines(capture)] == [18, 0]
    formatter = JsonFormatter()
    records = gateway_records(capture)
    assert records
    for record in records:
        for text in (repr(vars(record)), record.getMessage(), formatter.format(record)):
            for name, value in PROXY_HEADERS.items():
                assert name not in text.lower(), f"{record.name} logged a header name"
                assert value not in text, f"{record.name} logged a header value"


async def test_a_request_that_is_not_forwarded_logs_no_dropped_headers(
    make_client: ClientFactory, upstream: respx.MockRouter, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="aliasgate")
    _, path, _, credentials = ROUTES["openai"]
    async with make_client() as client:
        response = await client.post(
            path,
            content=b"{not json",
            headers={**credentials, "content-type": "application/json", **PROXY_HEADERS},
        )
    assert response.status_code == 400
    assert not upstream.calls
    assert [line["dropped_headers"] for line in _request_lines(caplog)] == [0]


async def test_a_cookie_a_provider_sets_is_never_sent_with_a_later_request(
    settings: Settings, upstream: respx.MockRouter
) -> None:
    route = upstream.post(OPENAI + CHAT).respond(
        json=chat_response("ok"),
        headers={"set-cookie": "__cdn=" + "s" * 16 + "; Path=/; Domain=api.openai.com"},
    )
    _, path, body, credentials = ROUTES["openai"]
    app = create_app(settings)  # with the upstream client it builds itself
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://gateway.test") as client:
            first = await client.post(path, json=body, headers=credentials)
            second = await client.post(path, json=body, headers=credentials)
    assert first.headers["set-cookie"].startswith("__cdn=")  # returned to the client
    assert second.status_code == 200
    assert [call.request.headers.get("cookie") for call in route.calls] == [None, None]
