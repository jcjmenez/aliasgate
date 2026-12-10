"""Synthetic OpenAI payloads and constants shared by the proxy tests."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any

import httpx

OPENAI = "https://api.openai.com"
CHAT = "/v1/chat/completions"

# Headers that authenticating proxies, ingresses and meshes add (slice 40), synthetic values.
PROXY_HEADERS = {
    "cookie": "_oauth2_proxy=" + "c" * 32,
    "x-forwarded-for": "198.51.100.23",
    "x-real-ip": "198.51.100.23",
    "forwarded": "for=198.51.100.23;proto=https",
    "x-forwarded-user": "jdoe",
    "x-forwarded-email": "jane.doe@example.com",
    "x-forwarded-access-token": "at-" + "a" * 24,
    "x-auth-request-email": "jane.doe@example.com",
    "x-auth-request-user": "jdoe",
    "remote-user": "jdoe",
    "x-goog-authenticated-user-email": "accounts.google.com:jane.doe@example.com",
    "x-amzn-oidc-identity": "jdoe",
    "cf-access-authenticated-user-email": "jane.doe@example.com",
    "cf-connecting-ip": "198.51.100.23",
    "x-ms-client-principal-name": "jane.doe@example.com",
    "x-forwarded-client-cert": 'By=spiffe://example.org/gw;Subject="CN=jane.doe"',
    "referer": "https://intranet.example.com/hr/case/123",
    "origin": "https://intranet.example.com",
}

# make_client(settings=None, *, pseudonymizer=None): a gateway client as an async context manager.
type ClientFactory = Callable[..., AbstractAsyncContextManager[httpx.AsyncClient]]


def chat_response(content: str | None, **message: Any) -> dict[str, Any]:
    """A minimal non-streamed chat completion with one choice."""
    return {
        "id": "chatcmpl-example",
        "object": "chat.completion",
        "created": 1763380800,
        "model": "gpt-example",
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": content, **message},
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


def chat_request(*contents: str, **fields: Any) -> dict[str, Any]:
    """A chat request with one user message per content."""
    messages = [{"role": "user", "content": content} for content in contents]
    return {"model": "gpt-example", "messages": messages, **fields}
