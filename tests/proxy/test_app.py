import asyncio
import gzip
import json
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from payloads import CHAT, OPENAI, ClientFactory, chat_request, chat_response

from aliasgate.config import ListenSettings, PolicySettings, Settings, load_settings
from aliasgate.dialects.base import PreparedRequest
from aliasgate.dialects.openai_chat import OpenAIChatDialect
from aliasgate.engine import Pseudonymizer
from aliasgate.proxy import app as app_module
from aliasgate.proxy.app import create_app
from fakes import FailingDetector, WordListDetector

VALUES = ("Juan Pérez", "juan.perez@example.com", "ACME Corporation")
HAPPY_TEXT = "Write to Juan Pérez (juan.perez@example.com) at ACME Corporation."


def _error(response: httpx.Response) -> dict[str, Any]:
    error: dict[str, Any] = response.json()["error"]
    return error


def _sent(route: respx.Route) -> dict[str, Any]:
    body: dict[str, Any] = json.loads(route.calls.last.request.content)
    return body


def _content(response: httpx.Response) -> Any:
    return response.json()["choices"][0]["message"]["content"]


async def test_health_endpoint_answers_without_calling_the_upstream(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert upstream.calls.call_count == 0


async def test_happy_path_sends_placeholders_and_returns_real_values(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("Dear [PERSON_1] of [ORG_1]"))
    response = await client.post(CHAT, json=chat_request(HAPPY_TEXT))

    assert response.status_code == 200
    assert _content(response) == "Dear Juan Pérez of ACME Corporation"
    raw = route.calls.last.request.content.decode()
    for value in (*VALUES, "Pérez", "juan.perez"):
        assert value not in raw
    assert _sent(route)["messages"][0]["content"] == "Write to [PERSON_1] ([EMAIL_1]) at [ORG_1]."
    assert response.json()["usage"] == chat_response(None)["usage"]


async def test_tool_call_arguments_are_restored_into_valid_json(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    call = {
        "id": "call_1",
        "type": "function",
        "function": {"name": "send_email", "arguments": '{"email":"[EMAIL_1]"}'},
    }
    upstream.post(CHAT).respond(json=chat_response(None, tool_calls=[call]))
    response = await client.post(CHAT, json=chat_request("Email juan.perez@example.com"))
    arguments = response.json()["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"]
    assert json.loads(arguments) == {"email": "juan.perez@example.com"}


async def test_authorization_reaches_the_upstream_and_host_is_the_upstreams(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    token = "Bearer " + "x" * 32
    route = upstream.post(CHAT).respond(json=chat_response("ok"))
    await client.post(
        CHAT,
        json=chat_request("hello"),
        headers={"authorization": token, "connection": "x-secret", "x-secret": "1"},
    )
    sent = route.calls.last.request
    assert sent.headers["authorization"] == token
    assert sent.headers["host"] == "api.openai.com"
    assert "x-secret" not in sent.headers


async def test_a_listed_query_parameter_is_forwarded(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("ok"))
    await client.post(f"{CHAT}?api-version=2026-01-01&beta=true", json=chat_request("hello"))
    assert route.calls.last.request.url.query == b"api-version=2026-01-01&beta=true"
    assert str(route.calls.last.request.url).startswith(f"{OPENAI}{CHAT}?")


async def test_a_request_without_query_string_is_forwarded_without_one(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("ok"))
    await client.post(CHAT, json=chat_request("hello"))
    assert str(route.calls.last.request.url) == f"{OPENAI}{CHAT}"


async def test_end_user_identifiers_are_absent_from_the_upstream_body(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("ok"))
    body = chat_request("hello", user="end-user-0001", safety_identifier="hash-0001")
    await client.post(CHAT, json=body)
    assert "user" not in _sent(route)
    assert "safety_identifier" not in _sent(route)


async def test_request_fields_are_pseudonymised_and_the_location_removed(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("ok"))
    location = {"type": "approximate", "approximate": {"city": "Springfield"}}
    body = chat_request(
        HAPPY_TEXT,
        stop=["Juan P\u00e9rez:"],
        metadata={"customer": "Juan P\u00e9rez", "mail": "maria.lopez@example.org"},
        prompt_cache_key="maria.lopez@example.org",
        web_search_options={"search_context_size": "low", "user_location": location},
    )
    body["messages"][0]["name"] = "Juan P\u00e9rez"
    response = await client.post(CHAT, json=body)

    assert response.status_code == 200
    sent = _sent(route)
    assert sent["messages"][0]["name"] == "[PERSON_1]"
    assert sent["stop"] == ["[PERSON_1]:"]
    assert sent["metadata"] == {"customer": "[PERSON_1]", "mail": "[EMAIL_2]"}
    assert sent["prompt_cache_key"] == "[EMAIL_2]"
    assert sent["web_search_options"] == {"search_context_size": "low"}
    raw = route.calls.last.request.content.decode()
    for value in (*VALUES, "maria.lopez", "Springfield"):
        assert value not in raw


async def test_the_location_is_forwarded_when_its_stripping_is_turned_off(
    make_client: ClientFactory, settings: Settings, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("ok"))
    custom = settings.model_copy(update={"policy": PolicySettings(strip_user_location=False)})
    location = {"type": "approximate", "approximate": {"city": "Springfield"}}
    body = chat_request("hello", web_search_options={"user_location": location})
    async with make_client(custom) as client:
        assert (await client.post(CHAT, json=body)).status_code == 200
    assert _sent(route)["web_search_options"] == {"user_location": location}


async def test_the_forwarded_body_is_json_even_without_a_client_content_type(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("ok"))
    await client.post(CHAT, content=json.dumps(chat_request("hello")).encode())
    assert route.calls.last.request.headers["content-type"] == "application/json"


def _image_request() -> dict[str, Any]:
    parts = [
        {"type": "text", "text": "Describe this photo of Juan Pérez"},
        {"type": "image_url", "image_url": {"url": "https://example.com/photo.png"}},
    ]
    return {"model": "gpt-example", "messages": [{"role": "user", "content": parts}]}


async def test_image_content_is_rejected_without_calling_the_upstream(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    response = await client.post(CHAT, json=_image_request())
    assert response.status_code == 422
    assert _error(response) == {
        "message": "Unsupported content: image_url",
        "type": "aliasgate_error",
        "param": None,
        "code": "unsupported_content",
    }
    assert upstream.calls.call_count == 0


async def test_image_content_is_forwarded_unchanged_with_policy_pass(
    make_client: ClientFactory, settings: Settings, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("ok"))
    custom = settings.model_copy(update={"policy": PolicySettings(unsupported_content="pass")})
    async with make_client(custom) as client:
        response = await client.post(CHAT, json=_image_request())
    assert response.status_code == 200
    parts = _sent(route)["messages"][0]["content"]
    assert parts[0]["text"] == "Describe this photo of [PERSON_1]"
    assert parts[1] == _image_request()["messages"][0]["content"][1]


@pytest.mark.parametrize(
    ("content", "code"),
    [
        (b'{"model": "gpt-example", "messages": [', "invalid_json"),
        (b"", "invalid_json"),
        (b'[{"role": "user", "content": "Juan P\xc3\xa9rez"}]', "invalid_json"),
        (b'"Juan P\xc3\xa9rez"', "invalid_json"),
        (b'{"messages": "Juan"}\xff', "invalid_json"),
        (b'{"model": "gpt-example"}', "malformed_request"),
        (b'{"messages": [{"role": "user", "content": 7}]}', "malformed_request"),
        (
            b'{"messages": [{"role": "user", "content": "Juan \\ud800 P\\u00e9rez"}]}',
            "invalid_json",
        ),
        (b"[" * 100_000 + b"]" * 100_000, "invalid_json"),
    ],
)
async def test_bad_request_bodies_get_400_without_calling_the_upstream(
    client: httpx.AsyncClient, upstream: respx.MockRouter, content: bytes, code: str
) -> None:
    upstream.post(CHAT).respond(json=chat_response("ok"))
    response = await client.post(
        CHAT, content=content, headers={"content-type": "application/json"}
    )
    assert response.status_code == 400
    assert _error(response)["code"] == code
    assert "Juan" not in response.text
    assert upstream.calls.call_count == 0


async def test_malformed_request_message_names_the_position_only(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    body = {"messages": [{"role": "user", "content": [{"type": "text", "text": ["Juan Pérez"]}]}]}
    response = await client.post(CHAT, json=body)
    assert response.status_code == 400
    assert _error(response)["message"] == (
        "Malformed request: messages[0].content[0].text: expected a string"
    )


async def _chunks(data: bytes, size: int) -> AsyncIterator[bytes]:
    for start in range(0, len(data), size):
        yield data[start : start + size]


async def test_a_body_over_the_limit_gets_413_without_calling_the_upstream(
    make_client: ClientFactory, settings: Settings, upstream: respx.MockRouter
) -> None:
    upstream.post(CHAT).respond(json=chat_response("ok"))
    custom = settings.model_copy(update={"listen": ListenSettings(max_request_bytes=1000)})
    big = json.dumps(chat_request("Juan Pérez " * 200)).encode()
    small = json.dumps(chat_request("hello")).encode()
    async with make_client(custom) as client:
        declared = await client.post(CHAT, content=big)
        streamed = await client.post(CHAT, content=_chunks(big, 100))
        streamed_small = await client.post(CHAT, content=_chunks(small, 10))
    for response in (declared, streamed):
        assert response.status_code == 413
        assert _error(response)["code"] == "request_too_large"
    assert streamed_small.status_code == 200
    assert upstream.calls.call_count == 1


async def test_a_failing_detector_gets_500_without_calling_the_upstream(
    make_client: ClientFactory, upstream: respx.MockRouter
) -> None:
    upstream.post(CHAT).respond(json=chat_response("ok"))
    async with make_client(pseudonymizer=Pseudonymizer([FailingDetector()])) as client:
        response = await client.post(CHAT, json=chat_request(HAPPY_TEXT))
    assert response.status_code == 500
    assert _error(response)["code"] == "pseudonymization_failed"
    for value in (*VALUES, "cannot process", "failing"):
        assert value not in response.text
    assert upstream.calls.call_count == 0


async def test_a_failure_while_writing_the_slots_gets_500_without_calling_the_upstream(
    client: httpx.AsyncClient, upstream: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_apply(self: object, new_texts: object) -> None:
        raise RuntimeError("Juan Pérez")

    monkeypatch.setattr(PreparedRequest, "apply", broken_apply)
    upstream.post(CHAT).respond(json=chat_response("ok"))
    response = await client.post(CHAT, json=chat_request(HAPPY_TEXT))
    assert response.status_code == 500
    assert _error(response)["code"] == "pseudonymization_failed"
    assert "Juan" not in response.text
    assert upstream.calls.call_count == 0


async def test_upstream_error_bodies_are_restored_and_headers_kept(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    upstream.post(CHAT).respond(
        429,
        json={"error": {"message": "Too many requests about [PERSON_1]", "code": "rate_limit"}},
        headers={"retry-after": "7"},
    )
    response = await client.post(CHAT, json=chat_request("Ask about Juan Pérez"))
    assert response.status_code == 429
    assert response.headers["retry-after"] == "7"
    assert _error(response) == {
        "message": "Too many requests about Juan Pérez",
        "code": "rate_limit",
    }


async def test_an_upstream_json_array_is_restored_string_by_string(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    upstream.post(CHAT).respond(400, json=["[PERSON_1]", {"detail": "[PERSON_1]"}, 3])
    response = await client.post(CHAT, json=chat_request("Ask about Juan Pérez"))
    assert response.json() == ["Juan Pérez", {"detail": "Juan Pérez"}, 3]


async def test_a_json_media_type_with_suffix_is_restored(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    upstream.post(CHAT).respond(
        400,
        content=json.dumps({"detail": "bad [PERSON_1]"}).encode(),
        headers={"content-type": "application/problem+json; charset=utf-8"},
    )
    response = await client.post(CHAT, json=chat_request("Ask about Juan Pérez"))
    assert response.json() == {"detail": "bad Juan Pérez"}
    assert response.headers["content-type"] == "application/problem+json; charset=utf-8"


@pytest.mark.parametrize(
    ("side_effect", "status", "code"),
    [
        (httpx.ReadTimeout("timed out"), 504, "upstream_timeout"),
        (httpx.ConnectTimeout("timed out"), 504, "upstream_timeout"),
        (httpx.ConnectError("refused"), 502, "upstream_unreachable"),
        (httpx.RemoteProtocolError("bad"), 502, "upstream_unreachable"),
    ],
)
async def test_upstream_failures_map_to_gateway_errors(
    client: httpx.AsyncClient,
    upstream: respx.MockRouter,
    side_effect: Exception,
    status: int,
    code: str,
) -> None:
    upstream.post(CHAT).mock(side_effect=side_effect)
    response = await client.post(CHAT, json=chat_request(HAPPY_TEXT))
    assert response.status_code == status
    assert _error(response)["code"] == code
    assert "Juan" not in response.text


@pytest.mark.parametrize(
    "headers",
    [{"content-type": "text/plain; charset=utf-8"}, {"content-type": "application/json"}, {}],
)
async def test_non_json_upstream_bodies_are_passed_through_unchanged(
    client: httpx.AsyncClient, upstream: respx.MockRouter, headers: dict[str, str]
) -> None:
    upstream.post(CHAT).respond(200, content=b"plain [PERSON_1] text", headers=headers)
    response = await client.post(CHAT, json=chat_request("Ask about Juan Pérez"))
    assert response.status_code == 200
    assert response.content == b"plain [PERSON_1] text"
    assert response.headers.get("content-type") == headers.get("content-type")


async def test_compressed_upstream_bodies_are_decoded_and_sent_uncompressed(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    payload = json.dumps(chat_response("Hi [PERSON_1]")).encode()
    upstream.post(CHAT).respond(
        200,
        content=gzip.compress(payload),
        headers={"content-type": "application/json", "content-encoding": "gzip"},
    )
    response = await client.post(CHAT, json=chat_request("Ask about Juan Pérez"))
    assert "content-encoding" not in response.headers
    assert int(response.headers["content-length"]) == len(response.content)
    assert _content(response) == "Hi Juan Pérez"


async def test_upstream_redirects_are_returned_not_followed(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    upstream.post(CHAT).respond(307, headers={"location": "https://example.com/elsewhere"})
    response = await client.post(CHAT, json=chat_request("hello"))
    assert response.status_code == 307
    assert response.headers["location"] == "https://example.com/elsewhere"
    assert upstream.calls.call_count == 1


async def test_a_failure_while_restoring_gets_502_and_never_the_unrestored_body(
    client: httpx.AsyncClient, upstream: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_restore(self: object, body: object, mapping: object) -> None:
        raise RuntimeError("Juan Pérez")

    monkeypatch.setattr(OpenAIChatDialect, "restore_response", broken_restore)
    upstream.post(CHAT).respond(json=chat_response("Dear [PERSON_1]"))
    response = await client.post(CHAT, json=chat_request(HAPPY_TEXT))
    assert response.status_code == 502
    assert _error(response)["code"] == "restoration_failed"
    assert "[PERSON_1]" not in response.text
    assert "Juan" not in response.text


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/v1/embeddings"),
        ("POST", "/v1/responses"),
        ("GET", CHAT),
        ("POST", "/v1/chat/completions/"),
        ("POST", "/v1/chat/%63ompletions/extra"),
        ("DELETE", "/v1/models"),
        ("POST", "/healthz"),
        ("PROPFIND", "/"),
    ],
)
async def test_unknown_endpoints_get_404_without_calling_the_upstream(
    client: httpx.AsyncClient, upstream: respx.MockRouter, method: str, path: str
) -> None:
    response = await client.request(method, path, json=chat_request(HAPPY_TEXT))
    assert response.status_code == 404
    assert _error(response)["code"] == "unknown_endpoint"
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["x-aliasgate-request-id"])
    assert upstream.calls.call_count == 0


async def test_a_passthrough_path_is_forwarded_unchanged(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    listing = {"object": "list", "data": [{"id": "gpt-example", "owned_by": "[PERSON_1]"}]}
    route = upstream.get("/v1/models").respond(json=listing, headers={"x-request-id": "req_1"})
    token = "Bearer " + "y" * 32
    response = await client.get("/v1/models?limit=2", headers={"authorization": token})
    assert response.status_code == 200
    assert response.json() == listing
    assert response.headers["x-request-id"] == "req_1"
    sent = route.calls.last.request
    assert sent.url.query == b"limit=2"
    assert sent.headers["authorization"] == token
    assert sent.content == b""


async def test_a_passthrough_failure_maps_to_a_gateway_error(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    upstream.get("/v1/models").mock(side_effect=httpx.ReadTimeout("timed out"))
    response = await client.get("/v1/models")
    assert response.status_code == 504
    assert _error(response)["code"] == "upstream_timeout"


async def test_unresolved_placeholders_are_returned_as_they_are(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    upstream.post(CHAT).respond(json=chat_response("[PERSON_1] and [PERSON_7]"))
    response = await client.post(CHAT, json=chat_request("Ask about Juan Pérez"))
    assert _content(response) == "Juan Pérez and [PERSON_7]"


async def test_every_response_carries_a_fresh_request_id(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    upstream.post(CHAT).respond(json=chat_response("ok"))
    responses = [
        await client.post(CHAT, json=chat_request("hello")),
        await client.post(CHAT, json=chat_request("hello", stream=True)),
        await client.get("/healthz"),
    ]
    ids = [response.headers["x-aliasgate-request-id"] for response in responses]
    assert all(re.fullmatch(r"[0-9a-f]{32}", request_id) for request_id in ids)
    assert len(set(ids)) == 3


async def test_concurrent_requests_do_not_share_mappings(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    arrived = 0
    both_in_flight = asyncio.Event()

    async def echo(request: httpx.Request) -> httpx.Response:
        nonlocal arrived
        arrived += 1
        if arrived == 2:
            both_in_flight.set()
        await asyncio.wait_for(both_in_flight.wait(), timeout=10)
        text = json.loads(request.content)["messages"][0]["content"]
        return httpx.Response(200, json=chat_response(f"You said: {text}"))

    upstream.post(CHAT).mock(side_effect=echo)
    first, second = await asyncio.gather(
        client.post(CHAT, json=chat_request("Contact juan.perez@example.com")),
        client.post(CHAT, json=chat_request("Contact a.b+tag@mail.example.org")),
    )
    assert _content(first) == "You said: Contact juan.perez@example.com"
    assert _content(second) == "You said: Contact a.b+tag@mail.example.org"
    sent = [json.loads(call.request.content) for call in upstream.calls]
    assert all(body["messages"][0]["content"] == "Contact [EMAIL_1]" for body in sent)


async def test_unexpected_errors_get_a_fixed_500_message(
    client: httpx.AsyncClient, upstream: respx.MockRouter, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_filter(headers: object, *, extra: object = ()) -> list[tuple[str, str]]:
        raise RuntimeError("Juan Pérez juan.perez@example.com")

    monkeypatch.setattr(app_module, "filter_request_headers", broken_filter)
    upstream.post(CHAT).respond(json=chat_response("ok"))
    response = await client.post(CHAT, json=chat_request(HAPPY_TEXT))
    assert response.status_code == 500
    assert _error(response) == {
        "message": "Internal gateway error.",
        "type": "aliasgate_error",
        "param": None,
        "code": "internal_error",
    }
    assert upstream.calls.call_count == 0


async def test_without_lifespan_or_injected_client_requests_fail_closed(
    settings: Settings, upstream: respx.MockRouter
) -> None:
    upstream.post(CHAT).respond(json=chat_response("ok"))
    transport = httpx.ASGITransport(app=create_app(settings))
    async with httpx.AsyncClient(transport=transport, base_url="http://gateway.test") as client:
        response = await client.post(CHAT, json=chat_request(HAPPY_TEXT))
    assert response.status_code == 500
    assert _error(response)["code"] == "internal_error"
    assert upstream.calls.call_count == 0


async def test_the_lifespan_creates_and_closes_the_upstream_client(
    settings: Settings, upstream: respx.MockRouter
) -> None:
    upstream.post(CHAT).respond(json=chat_response("Dear [PERSON_1]"))
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://gateway.test") as client:
        async with app.router.lifespan_context(app):
            response = await client.post(CHAT, json=chat_request("Write to Juan Pérez"))
        after_shutdown = await client.post(CHAT, json=chat_request("Write to Juan Pérez"))
    assert response.status_code == 200
    assert _content(response) == "Dear Juan Pérez"
    assert after_shutdown.status_code == 500
    assert upstream.calls.call_count == 1


async def test_the_lifespan_leaves_an_injected_client_open(
    settings: Settings, upstream: respx.MockRouter
) -> None:
    upstream.post(CHAT).respond(json=chat_response("ok"))
    async with httpx.AsyncClient() as http_client:
        app = create_app(settings, http_client=http_client)
        async with app.router.lifespan_context(app):
            pass
        assert not http_client.is_closed
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://gateway.test") as client:
            response = await client.post(CHAT, json=chat_request("hello"))
    assert response.status_code == 200


@pytest.mark.parametrize(
    ("upstream_body", "expected"),
    [('"Hi [PERSON_1]"', "Hi Juan Pérez"), ("42", 42), ("null", None)],
)
async def test_upstream_json_scalars_are_restored_or_returned(
    client: httpx.AsyncClient, upstream: respx.MockRouter, upstream_body: str, expected: object
) -> None:
    upstream.post(CHAT).respond(
        200, content=upstream_body.encode(), headers={"content-type": "application/json"}
    )
    response = await client.post(CHAT, json=chat_request("Ask about Juan Pérez"))
    assert response.json() == expected


async def test_a_term_and_its_alias_reach_the_upstream_as_variants_and_come_back_as_written(
    make_client: ClientFactory, upstream: respx.MockRouter, tmp_path: Path
) -> None:
    (tmp_path / "aliases.yaml").write_text(
        "terms:\n  - term: ACME Corporation\n    type: ORG\n    aliases: [ACME]\n",
        encoding="utf-8",
    )
    config = tmp_path / "aliases-config.yaml"
    config.write_text("detection:\n  dictionary:\n    files: [aliases.yaml]\n", encoding="utf-8")
    route = upstream.post(CHAT).respond(json=chat_response("[ORG_1_B] and [ORG_1]"))
    async with make_client(load_settings(config, env={})) as client:
        response = await client.post(
            CHAT, json=chat_request("ACME Corporation signed.", "ACME paid.")
        )
    assert response.status_code == 200
    assert [message["content"] for message in _sent(route)["messages"]] == [
        "[ORG_1] signed.",
        "[ORG_1_B] paid.",
    ]
    assert "ACME" not in route.calls.last.request.content.decode()
    assert _content(response) == "ACME and ACME Corporation"
    assert response.headers["x-aliasgate-entities"] == "2"


async def test_shorter_forms_of_a_name_reach_the_upstream_as_variants_and_come_back_as_written(
    make_client: ClientFactory, upstream: respx.MockRouter, tmp_path: Path
) -> None:
    (tmp_path / "persons.yaml").write_text(
        "terms:\n  - term: Alice Johnson\n    type: PERSON\n", encoding="utf-8"
    )
    config = tmp_path / "persons-config.yaml"
    config.write_text("detection:\n  dictionary:\n    files: [persons.yaml]\n", encoding="utf-8")
    route = upstream.post(CHAT).respond(json=chat_response("[PERSON_1_B] and [PERSON_1]"))
    async with make_client(load_settings(config, env={})) as client:
        response = await client.post(
            CHAT, json=chat_request("Alice Johnson wrote. Alice will call.")
        )
    assert response.status_code == 200
    assert [message["content"] for message in _sent(route)["messages"]] == [
        "[PERSON_1] wrote. [PERSON_1_B] will call.",
    ]
    assert "Alice" not in route.calls.last.request.content.decode()
    assert _content(response) == "Alice and Alice Johnson"
    assert response.headers["x-aliasgate-entities"] == "2"


async def test_shorter_forms_of_an_organisation_reach_the_upstream_as_variants_and_come_back(
    make_client: ClientFactory, upstream: respx.MockRouter, tmp_path: Path
) -> None:
    (tmp_path / "orgs.yaml").write_text(
        "terms:\n  - term: Brightwater Logistics Ltd\n    type: ORG\n", encoding="utf-8"
    )
    config = tmp_path / "orgs-config.yaml"
    config.write_text("detection:\n  dictionary:\n    files: [orgs.yaml]\n", encoding="utf-8")
    route = upstream.post(CHAT).respond(json=chat_response("[ORG_1_B] and [ORG_1]"))
    async with make_client(load_settings(config, env={})) as client:
        response = await client.post(
            CHAT, json=chat_request("Brightwater Logistics Ltd wrote. Brightwater will call.")
        )
    assert response.status_code == 200
    assert [message["content"] for message in _sent(route)["messages"]] == [
        "[ORG_1] wrote. [ORG_1_B] will call.",
    ]
    assert "Brightwater" not in route.calls.last.request.content.decode()
    assert _content(response) == "Brightwater and Brightwater Logistics Ltd"
    assert response.headers["x-aliasgate-entities"] == "2"


async def test_a_lower_case_shorter_form_reaches_the_upstream_as_a_variant_and_comes_back(
    make_client: ClientFactory, upstream: respx.MockRouter, tmp_path: Path
) -> None:
    (tmp_path / "persons.yaml").write_text(
        "terms:\n  - term: Larry Thompson\n    type: PERSON\n", encoding="utf-8"
    )
    config = tmp_path / "persons-config.yaml"
    config.write_text("detection:\n  dictionary:\n    files: [persons.yaml]\n", encoding="utf-8")
    route = upstream.post(CHAT).respond(json=chat_response("[PERSON_1_B]"))
    async with make_client(load_settings(config, env={})) as client:
        response = await client.post(CHAT, json=chat_request("Larry Thompson wrote. thanks larry"))
    assert response.status_code == 200
    assert [message["content"] for message in _sent(route)["messages"]] == [
        "[PERSON_1] wrote. thanks [PERSON_1_B]",
    ]
    assert "larry" not in route.calls.last.request.content.decode().casefold()
    assert _content(response) == "larry"


# Keys of data objects (slice 21)


def _keyed_request() -> dict[str, Any]:
    call = {
        "id": "call_1",
        "type": "function",
        "function": {"name": "f", "arguments": '{"attendees": {"Juan Pérez": "accepted"}}'},
    }
    body = chat_request(
        "Escribe a Juan Pérez sobre el pedido.",
        metadata={"Juan Pérez": "vip", "maria.lopez@example.org": "x"},
    )
    body["messages"].append({"role": "assistant", "content": None, "tool_calls": [call]})
    return body


async def test_detected_values_in_argument_and_metadata_keys_are_pseudonymised(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("ok"))
    response = await client.post(CHAT, json=_keyed_request())

    assert response.status_code == 200
    sent = _sent(route)
    assert sent["messages"][0]["content"] == "Escribe a [PERSON_1] sobre el pedido."
    assert sent["metadata"] == {"[PERSON_1]": "vip", "[EMAIL_1]": "x"}
    arguments = sent["messages"][1]["tool_calls"][0]["function"]["arguments"]
    assert arguments == '{"attendees":{"[PERSON_1]":"accepted"}}'
    raw = route.calls.last.request.content.decode()
    for value in (*VALUES, "Pérez", "maria.lopez"):
        assert value not in raw


async def test_a_request_whose_keys_hold_no_detected_value_is_forwarded_as_before(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("ok"))
    call = {"id": "c", "type": "function", "function": {"name": "f", "arguments": '{"to": "x"}'}}
    body = chat_request("hello", metadata={"ticket": "T-0001"})
    body["messages"].append({"role": "assistant", "content": None, "tool_calls": [call]})
    assert (await client.post(CHAT, json=body)).status_code == 200
    sent = _sent(route)
    assert sent["metadata"] == {"ticket": "T-0001"}
    assert sent["messages"][1]["tool_calls"][0]["function"]["arguments"] == '{"to":"x"}'


async def test_a_detected_value_in_a_schema_property_name_gets_leak_audit_failed(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    upstream.post(CHAT).respond(json=chat_response("ok"))
    parameters = {
        "type": "object",
        "properties": {"Juan Pérez": {"type": "string"}, "note": {"type": "string"}},
        "required": ["note"],
    }
    tool = {"type": "function", "function": {"name": "f", "parameters": parameters}}
    body = chat_request("Escribe a Juan Pérez.", tools=[tool])
    response = await client.post(CHAT, json=body)
    assert response.status_code == 500
    assert _error(response)["code"] == "leak_audit_failed"
    assert "Juan" not in response.text
    assert upstream.calls.call_count == 0


async def test_two_metadata_keys_that_become_the_same_get_400_and_nothing_is_forwarded(
    make_client: ClientFactory, upstream: respx.MockRouter, tmp_path: Path
) -> None:
    (tmp_path / "orgs.yaml").write_text(
        "terms:\n  - term: ACME\n    type: ORG\n  - term: Juan Pérez\n    type: PERSON\n",
        encoding="utf-8",
    )
    config = tmp_path / "orgs-config.yaml"
    config.write_text("detection:\n  dictionary:\n    files: [orgs.yaml]\n", encoding="utf-8")
    upstream.post(CHAT).respond(json=chat_response("ok"))
    async with make_client(load_settings(config, env={})) as client:
        response = await client.post(
            CHAT, json=chat_request("hello", metadata={"ACME": "a", "Acme": "b"})
        )
    assert response.status_code == 400
    error = _error(response)
    assert error["code"] == "malformed_request"
    assert error["message"] == (
        "Malformed request: metadata: two keys of one object would become the same"
    )
    assert "ACME" not in response.text
    assert "Acme" not in response.text
    assert upstream.calls.call_count == 0


async def test_the_engine_receives_the_labels_of_the_request(
    make_client: ClientFactory, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("ok"))
    owner = WordListDetector({"owner": "PERSON"}, name="context")
    engine = Pseudonymizer([], contextual=[owner])
    call = {"id": "c", "type": "function", "function": {"name": "f", "arguments": '{"owner": "x"}'}}
    body = chat_request("hello", metadata={"owner": "y"})
    body["messages"].append({"role": "assistant", "content": None, "tool_calls": [call]})
    async with make_client(pseudonymizer=engine) as client:
        assert (await client.post(CHAT, json=body)).status_code == 200
        sent = _sent(route)
        assert sent["messages"][1]["tool_calls"][0]["function"]["arguments"] == '{"owner":"x"}'
        assert sent["metadata"] == {"owner": "y"}
        assert (await client.post(CHAT, json=chat_request("the owner"))).status_code == 200
        assert _sent(route)["messages"][0]["content"] == "the [PERSON_1]"


# Schema values (slice 22)


def _owner_tool(**owner: Any) -> dict[str, Any]:
    parameters = {
        "type": "object",
        "properties": {"owner": {"type": "string", **owner}},
        "required": ["owner"],
        "additionalProperties": False,
    }
    return {
        "type": "function",
        "function": {"name": "assign", "strict": True, "parameters": parameters},
    }


def _sent_owner(route: respx.Route) -> dict[str, Any]:
    owner: dict[str, Any] = _sent(route)["tools"][0]["function"]["parameters"]["properties"][
        "owner"
    ]
    return owner


async def test_schema_values_reach_the_upstream_pseudonymised_and_the_tool_call_comes_back_real(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    call = {
        "id": "call_1",
        "type": "function",
        "function": {"name": "assign", "arguments": '{"owner": "[PERSON_1]"}'},
    }
    route = upstream.post(CHAT).respond(json=chat_response(None, tool_calls=[call]))
    tool = _owner_tool(enum=["Juan P\u00e9rez", "Ana Ruiz"], default="maria.lopez@example.org")
    body = chat_request("Asigna el ticket a Juan P\u00e9rez.", tools=[tool])
    response = await client.post(CHAT, json=body)

    assert response.status_code == 200
    assert _sent_owner(route) == {
        "type": "string",
        "enum": ["[PERSON_1]", "Ana Ruiz"],
        "default": "[EMAIL_1]",
    }
    raw = route.calls.last.request.content.decode()
    for value in ("Juan", "P\u00e9rez", "maria.lopez"):
        assert value not in raw
    arguments = response.json()["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"]
    assert json.loads(arguments) == {"owner": "Juan P\u00e9rez"}


@pytest.mark.parametrize("text", ["Crea el usuario.", "Asigna el ticket a Juan P\u00e9rez."])
async def test_a_detected_enum_value_reaches_the_upstream_as_a_placeholder(
    text: str, client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("ok"))
    tool = _owner_tool(enum=["Juan P\u00e9rez", "Ana Ruiz"])
    response = await client.post(CHAT, json=chat_request(text, tools=[tool]))
    assert response.status_code == 200
    assert _sent_owner(route)["enum"] == ["[PERSON_1]", "Ana Ruiz"]


@pytest.mark.parametrize(
    ("keyword", "value", "expected"),
    [
        ("const", "maria.lopez@example.org", "[EMAIL_1]"),
        ("default", "maria.lopez@example.org", "[EMAIL_1]"),
        ("examples", ["maria.lopez@example.org"], ["[EMAIL_1]"]),
        ("title", "Mail maria.lopez@example.org", "Mail [EMAIL_1]"),
        ("$comment", "Mail maria.lopez@example.org", "Mail [EMAIL_1]"),
    ],
)
async def test_a_detected_value_in_a_schema_keyword_reaches_the_upstream_as_a_placeholder(
    keyword: str, value: Any, expected: Any, client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("ok"))
    response = await client.post(
        CHAT, json=chat_request("hello", tools=[_owner_tool(**{keyword: value})])
    )
    assert response.status_code == 200
    assert _sent_owner(route)[keyword] == expected


async def test_a_detected_enum_value_in_the_response_format_reaches_the_upstream_as_a_placeholder(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response('{"owner": "[PERSON_1]"}'))
    schema = {
        "type": "object",
        "properties": {"owner": {"type": "string", "enum": ["Juan P\u00e9rez"]}},
        "required": ["owner"],
        "additionalProperties": False,
    }
    response_format = {
        "type": "json_schema",
        "json_schema": {"name": "assignment", "strict": True, "schema": schema},
    }
    body = chat_request("Asigna el ticket a Juan P\u00e9rez.", response_format=response_format)
    response = await client.post(CHAT, json=body)
    assert response.status_code == 200
    sent = _sent(route)["response_format"]["json_schema"]
    assert sent["schema"]["properties"]["owner"]["enum"] == ["[PERSON_1]"]
    assert sent["name"] == "assignment"
    assert json.loads(_content(response)) == {"owner": "Juan P\u00e9rez"}


async def test_a_request_whose_schemas_hold_no_detected_value_is_forwarded_as_before(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("ok"))
    tool = _owner_tool(enum=["admin", "viewer"], default="viewer", title="Role", examples=["admin"])
    schema = {"type": "object", "title": "Answer", "$comment": "plain", "properties": {}}
    response_format = {"type": "json_schema", "json_schema": {"name": "a", "schema": schema}}
    body = chat_request("hello", tools=[tool], response_format=response_format)
    response = await client.post(CHAT, json=body)
    assert response.status_code == 200
    sent = _sent(route)
    assert sent["tools"] == body["tools"]
    assert sent["response_format"] == body["response_format"]


async def test_an_enum_value_only_a_contextual_detector_finds_is_forwarded_unless_text_has_it(
    make_client: ClientFactory, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("ok"))
    engine = Pseudonymizer([], contextual=[WordListDetector({"admin": "PERSON"}, name="context")])
    tool = _owner_tool(enum=["admin", "viewer"])
    async with make_client(pseudonymizer=engine) as client:
        response = await client.post(CHAT, json=chat_request("Crea el usuario.", tools=[tool]))
        assert response.status_code == 200
        assert _sent_owner(route)["enum"] == ["admin", "viewer"]
        body = chat_request("Crea el usuario admin.", tools=[tool])
        assert (await client.post(CHAT, json=body)).status_code == 200
        assert _sent(route)["messages"][0]["content"] == "Crea el usuario [PERSON_1]."
        assert _sent_owner(route)["enum"] == ["[PERSON_1]", "viewer"]


# Role words (slice 23)


def _described_tool(description: str) -> dict[str, Any]:
    parameters = {"type": "object", "properties": {}}
    function = {"name": "create_record", "description": description, "parameters": parameters}
    return {"type": "function", "function": function}


def _with_terms(settings: Settings, path: Path, terms: str) -> Settings:
    path.write_text(terms, encoding="utf-8")
    data = settings.model_dump()
    data["detection"]["dictionary"]["files"] = [*data["detection"]["dictionary"]["files"], path]
    return Settings.model_validate(data)


async def test_a_role_word_only_a_contextual_detector_finds_is_forwarded_unchanged(
    make_client: ClientFactory, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("ok"))
    user = WordListDetector({"user": "PERSON"}, name="context")
    body = chat_request("hello", tools=[_described_tool("Creates a user.")])
    async with make_client(pseudonymizer=Pseudonymizer([], contextual=[user])) as client:
        assert (await client.post(CHAT, json=body)).status_code == 200
    assert _sent(route)["tools"][0]["function"]["description"] == "Creates a user."
    async with make_client(pseudonymizer=Pseudonymizer([user])) as client:
        response = await client.post(CHAT, json=body)
    assert response.status_code == 500
    assert _error(response)["code"] == "leak_audit_failed"
    assert route.call_count == 1


async def test_an_organisation_whose_name_holds_a_role_word_leaves_the_word_alone(
    make_client: ClientFactory, upstream: respx.MockRouter, settings: Settings, tmp_path: Path
) -> None:
    terms = "terms:\n  - term: User Group Ltd\n    type: ORG\n"
    custom = _with_terms(settings, tmp_path / "roles.yaml", terms)
    route = upstream.post(CHAT).respond(json=chat_response("ok"))
    body = chat_request("Escalate to User Group Ltd, then tell the user.")
    async with make_client(custom) as client:
        assert (await client.post(CHAT, json=body)).status_code == 200
    assert _sent(route)["messages"][0]["content"] == "Escalate to [ORG_1], then tell the user."


# Identifiers (slice 24)


def _customer_request() -> dict[str, Any]:
    customer = {"type": "string", "description": "Customer name."}
    parameters = {"type": "object", "properties": {"customer": customer}, "required": ["customer"]}
    function = {
        "name": "lookup_order",
        "description": "Looks up an order.",
        "parameters": parameters,
    }
    arguments = json.dumps({"customer": "A-1001"})
    call = {
        "id": "call_1",
        "type": "function",
        "function": {"name": "lookup_order", "arguments": arguments},
    }
    messages = [
        {"role": "user", "content": "Find order A-1001."},
        {"role": "assistant", "content": None, "tool_calls": [call]},
        {"role": "tool", "tool_call_id": "call_1", "content": "Found."},
    ]
    tools = [{"type": "function", "function": function}]
    return {"model": "gpt-example", "messages": messages, "tools": tools}


async def test_a_parameter_name_linked_to_a_detected_name_is_kept_in_lower_case(
    make_client: ClientFactory, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("ok"))
    context = WordListDetector({"Customer name": "PERSON"}, name="context")
    engine = Pseudonymizer([], contextual=[context], person_tokens=True)
    async with make_client(pseudonymizer=engine) as client:
        assert (await client.post(CHAT, json=_customer_request())).status_code == 200
    sent = _sent(route)
    parameters = sent["tools"][0]["function"]["parameters"]
    assert parameters["properties"]["customer"]["description"] == "[PERSON_1]."
    assert parameters["required"] == ["customer"]
    arguments = sent["messages"][1]["tool_calls"][0]["function"]["arguments"]
    assert json.loads(arguments) == {"customer": "A-1001"}


async def test_the_model_named_in_the_text_does_not_reject_the_request(
    make_client: ClientFactory, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("ok"))
    engine = Pseudonymizer([], contextual=[WordListDetector({"GPT": "PERSON"}, name="context")])
    async with make_client(pseudonymizer=engine) as client:
        assert (await client.post(CHAT, json=chat_request("You are GPT."))).status_code == 200
    assert _sent(route)["messages"][0]["content"] == "You are [PERSON_1]."
    assert _sent(route)["model"] == "gpt-example"


async def test_a_model_equal_to_a_detected_value_is_rejected(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("ok"))
    body = chat_request("Write to Juan Pérez.", model="Juan Pérez")
    response = await client.post(CHAT, json=body)
    assert response.status_code == 500
    assert _error(response)["code"] == "leak_audit_failed"
    assert route.call_count == 0


def _tool_request(name: str) -> dict[str, Any]:
    parameters = {"type": "object", "properties": {}}
    function = {"name": name, "description": "Looks up an order.", "parameters": parameters}
    call = {"id": "call_1", "type": "function", "function": {"name": name, "arguments": "{}"}}
    messages = [
        {"role": "system", "content": f"Call {name} first."},
        {"role": "assistant", "content": None, "tool_calls": [call]},
        {"role": "tool", "tool_call_id": "call_1", "content": "Found."},
    ]
    tools = [{"type": "function", "function": function}]
    return {"model": "gpt-example", "messages": messages, "tools": tools}


async def test_a_tool_name_with_an_underscore_in_the_text_is_forwarded_unchanged(
    make_client: ClientFactory, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("ok"))
    for name, status in (("create_user", 200), ("CreateUser", 500)):
        context = WordListDetector({name: "PERSON"}, name="context")
        async with make_client(pseudonymizer=Pseudonymizer([], contextual=[context])) as client:
            response = await client.post(CHAT, json=_tool_request(name))
        assert response.status_code == status
    assert route.call_count == 1
    assert _sent(route)["messages"][0]["content"] == "Call create_user first."
    assert _error(response)["code"] == "leak_audit_failed"


# Rule leftovers (slice 25) --------------------------------------------------------------------

GLOBEX_TERMS = "terms:\n  - term: Globex S.L.\n    type: ORG\n    aliases: [Globex]\n"
URL_WITH_ALIAS = "https://crm.example.com/Globex/contacts?email=ana.lopez@example.org"
URL_THEN_PHONE = "https://example.com/call/+34 612 345 678"
CHUNKS_64 = ["QUJD" * 16] * 6 + ["QUJDREVGR0g="]
JOINED_KEY = "-----BEGIN " + "PRIVATE KEY----- " + " ".join(CHUNKS_64)


def _with_url_and_globex(settings: Settings, path: Path) -> Settings:
    data = _with_terms(settings, path, GLOBEX_TERMS).model_dump()
    data["detection"]["rules"]["enabled_types"] = [
        *data["detection"]["rules"]["enabled_types"],
        "URL",
    ]
    return Settings.model_validate(data)


@pytest.mark.parametrize("url", [URL_WITH_ALIAS, URL_THEN_PHONE])
async def test_a_url_that_another_value_overlaps_is_sent_as_one_placeholder(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    settings: Settings,
    tmp_path: Path,
    url: str,
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("Open [URL_1] now"))
    async with make_client(_with_url_and_globex(settings, tmp_path / "globex.yaml")) as client:
        response = await client.post(CHAT, json=chat_request(f"See {url} today"))
    assert response.status_code == 200
    assert _sent(route)["messages"][0]["content"] == "See [URL_1] today"
    raw = route.calls.last.request.content.decode()
    for value in ("crm.example.com", "ana.lopez", "Globex", "612 345 678", "example.com/call"):
        assert value not in raw
    assert _content(response) == f"Open {url} now"


async def test_a_joined_pem_key_and_a_bare_ssn_in_a_table_are_replaced(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("ok"))
    table = "name,ssn\nAna,078051120\n"
    response = await client.post(CHAT, json=chat_request(f"Key: {JOINED_KEY} Thanks", table))
    assert response.status_code == 200
    sent = [message["content"] for message in _sent(route)["messages"]]
    assert sent == ["Key: [SECRET_1] Thanks", "name,ssn\nAna,[NATIONAL_ID_1]\n"]
    raw = route.calls.last.request.content.decode()
    assert "078051120" not in raw
    assert all(chunk[:16] not in raw for chunk in CHUNKS_64)


# JSON numbers (slice 26)

_NUMBERS = {
    "card": 4111111111111111,
    "phone": 34612345678,
    "customer": 612345678,
    "ssn": 219099999,
    "qty": 2,
}
_REPLACED_DIGITS = ("4111111111111111", "34612345678", "612345678", "219099999")


def _number_history(arguments: dict[str, Any]) -> dict[str, Any]:
    call = {
        "id": "call_1",
        "type": "function",
        "function": {"name": "update_customer", "arguments": json.dumps(arguments)},
    }
    return {
        "model": "gpt-example",
        "messages": [
            {"role": "user", "content": "Update it."},
            {"role": "assistant", "content": None, "tool_calls": [call]},
            {"role": "tool", "tool_call_id": "call_1", "content": "ok"},
        ],
    }


async def test_numbers_holding_detected_values_in_tool_call_arguments_are_sent_as_placeholders(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("Done."))
    response = await client.post(CHAT, json=_number_history(_NUMBERS))
    assert response.status_code == 200
    raw = route.calls.last.request.content.decode()
    for digits in _REPLACED_DIGITS:
        assert digits not in raw
    arguments = json.loads(_sent(route)["messages"][1]["tool_calls"][0]["function"]["arguments"])
    assert arguments == {
        "card": "[CREDIT_CARD_1]",
        "phone": "[PHONE_1]",
        "customer": "[PHONE_2]",
        "ssn": "[NATIONAL_ID_1]",
        "qty": 2,
    }


async def test_a_number_holding_a_card_in_a_tool_schema_default_is_sent_as_a_placeholder(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("Done."))
    parameters = {
        "type": "object",
        "properties": {"card": {"type": "integer", "default": 4111111111111111}},
    }
    tool = {"type": "function", "function": {"name": "pay", "parameters": parameters}}
    response = await client.post(CHAT, json=chat_request("Pay it.", tools=[tool]))
    assert response.status_code == 200
    sent = _sent(route)["tools"][0]["function"]["parameters"]["properties"]["card"]
    assert sent == {"type": "integer", "default": "[CREDIT_CARD_1]"}


async def test_a_number_equal_to_a_detected_value_in_an_unread_field_gets_leak_audit_failed(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    route = upstream.post(CHAT).respond(json=chat_response("Done."))
    response = await client.post(CHAT, json=chat_request("Call 612345678 now.", x_note=612345678))
    assert response.status_code == 500
    assert _error(response)["code"] == "leak_audit_failed"
    assert not route.called


async def test_a_tool_call_of_the_answer_gives_a_number_placeholder_back_as_a_string(
    client: httpx.AsyncClient, upstream: respx.MockRouter
) -> None:
    call = {
        "id": "call_2",
        "type": "function",
        "function": {"name": "update_customer", "arguments": '{"customer":"[PHONE_2]"}'},
    }
    upstream.post(CHAT).respond(json=chat_response(None, tool_calls=[call]))
    response = await client.post(CHAT, json=_number_history(_NUMBERS))
    assert response.status_code == 200
    restored = response.json()["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"]
    assert json.loads(restored) == {"customer": "612345678"}
