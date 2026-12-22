"""Fields the gateway forwarded without reading them, through the gateway (slice 47): the keys of
an object inside a schema value, the grammar of a custom tool, Anthropic metadata and the query
string.

Each value appears only in the field under test. Secret-shaped values are assembled at run time
(docs/plan/README.md, "Secrets").
"""

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import respx
import yaml
from hygiene import assert_clean, capture_everything, gateway_records
from payloads import CHAT, OPENAI, ClientFactory, chat_request, chat_response

from aliasgate.config import Settings

ANTHROPIC = "https://api.anthropic.com"
MESSAGES = "/v1/messages"
COUNT_TOKENS = "/v1/messages/count_tokens"

EMAIL = "juan.perez@example.com"
PERSON = "Juan P\u00e9rez"
SSN = "078051120"
PASSWORD = "Zq7v" + "Px3L" + "m9Kd"
KEYWORDS = ("enum", "const", "default", "examples")


@pytest.fixture
def upstream() -> Iterator[respx.MockRouter]:
    """Both mocked APIs, with no base URL: routes name full URLs."""
    with respx.mock(assert_all_called=False) as mock:
        mock.post(url__startswith=OPENAI + CHAT).respond(json=chat_response("ok"))
        mock.post(url__startswith=ANTHROPIC + MESSAGES).respond(json=_message([]))
        yield mock


def _message(content: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "content": content,
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }


def _anthropic_request(**fields: Any) -> dict[str, Any]:
    messages = [{"role": "user", "content": "Hello"}]
    return {"model": "claude-example", "max_tokens": 64, "messages": messages, **fields}


def _with_schema(route: str, schema: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    if route == "openai":
        function = {"name": "save", "parameters": schema}
        return CHAT, chat_request("Hello", tools=[{"type": "function", "function": function}])
    return MESSAGES, _anthropic_request(tools=[{"name": "save", "input_schema": schema}])


def _sent_schema(route: str, upstream: respx.MockRouter) -> dict[str, Any]:
    tool = json.loads(upstream.calls.last.request.content)["tools"][0]
    schema: dict[str, Any] = (
        tool["function"]["parameters"] if route == "openai" else tool["input_schema"]
    )
    return schema


def _schema(keyword: str, value: dict[str, Any]) -> dict[str, Any]:
    held = [value] if keyword in ("enum", "examples") else value
    return {"type": "object", "properties": {"status": {"type": "object", keyword: held}}}


# Schema values


@pytest.mark.parametrize("route", ["openai", "anthropic"])
@pytest.mark.parametrize("keyword", KEYWORDS)
async def test_a_key_of_an_object_inside_a_schema_value_does_not_reach_the_upstream(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str, keyword: str
) -> None:
    value = {EMAIL: "approved", "owners": {PERSON: 1}}
    path, body = _with_schema(route, _schema(keyword, value))
    async with make_client() as client:
        response = await client.post(path, json=body)
    assert response.status_code == 200
    renamed = {"[EMAIL_1]": "approved", "owners": {"[PERSON_1]": 1}}
    assert _sent_schema(route, upstream) == _schema(keyword, renamed)


async def test_a_key_the_model_copies_from_an_example_is_restored(
    make_client: ClientFactory, upstream: respx.MockRouter
) -> None:
    function = {"name": "save", "arguments": '{"[EMAIL_1]":"approved"}'}
    call = {"id": "call_1", "type": "function", "function": function}
    upstream.post(url__startswith=OPENAI + CHAT).respond(
        json=chat_response(None, tool_calls=[call])
    )
    use = {"type": "tool_use", "id": "t", "name": "save", "input": {"[EMAIL_1]": "approved"}}
    upstream.post(url__startswith=ANTHROPIC + MESSAGES).respond(json=_message([use]))
    async with make_client() as client:
        answers = []
        for route in ("openai", "anthropic"):
            path, body = _with_schema(route, _schema("examples", {EMAIL: "approved"}))
            answers.append((await client.post(path, json=body)).json())
    restored = answers[0]["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"]
    assert json.loads(restored) == {EMAIL: "approved"}
    assert answers[1]["content"][0]["input"] == {EMAIL: "approved"}


@pytest.mark.parametrize("route", ["openai", "anthropic"])
@pytest.mark.parametrize("keyword", KEYWORDS)
async def test_a_value_under_a_key_that_names_it_inside_a_schema_value_does_not_reach_the_upstream(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str, keyword: str
) -> None:
    value = {"ssn": SSN, "login": {"password": PASSWORD}, "order": SSN[::-1]}
    path, body = _with_schema(route, _schema(keyword, value))
    async with make_client() as client:
        response = await client.post(path, json=body)
    assert response.status_code == 200
    replaced = {
        "ssn": "[NATIONAL_ID_1]",
        "login": {"password": "[SECRET_1]"},
        "order": SSN[::-1],
    }
    assert _sent_schema(route, upstream) == _schema(keyword, replaced)


@pytest.mark.parametrize("route", ["openai", "anthropic"])
async def test_two_keys_of_a_schema_value_that_become_equal_are_refused(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str
) -> None:
    value = {"ACME Corporation": 1, "acme corporation": 2}
    path, body = _with_schema(route, _schema("default", value))
    async with make_client() as client:
        response = await client.post(path, json=body)
    assert response.status_code == 400
    assert "two keys of one object would become the same" in response.text
    assert "acme" not in response.text.lower()
    assert upstream.calls.call_count == 0


@pytest.mark.parametrize("route", ["openai", "anthropic"])
async def test_a_property_name_that_an_example_repeats_as_a_key_fails_the_audit(
    make_client: ClientFactory, upstream: respx.MockRouter, route: str
) -> None:
    schema = {"properties": {EMAIL: {"type": "string"}}, "examples": [{EMAIL: "approved"}]}
    path, body = _with_schema(route, schema)
    async with make_client() as client:
        response = await client.post(path, json=body)
    assert response.status_code == 500
    assert "leak_audit_failed" in response.text
    assert upstream.calls.call_count == 0


# The grammar of a custom tool


def _with_grammar(definition: str, syntax: str, *contents: str) -> dict[str, Any]:
    grammar = {"syntax": syntax, "definition": definition}
    custom = {"name": "run", "format": {"type": "grammar", "grammar": grammar}}
    return chat_request(*(contents or ("Hello",)), tools=[{"type": "custom", "custom": custom}])


@pytest.mark.parametrize(
    ("definition", "syntax"),
    [
        (f'start: "{EMAIL}"', "lark"),
        (f"start: /{re.escape(EMAIL)}/", "lark"),
        (f"^{re.escape(EMAIL)}$", "regex"),
        (f"^{re.escape(PERSON)}$", "regex"),
        ("^" + PERSON.replace(" ", chr(92) + "s") + "$", "regex"),
    ],
    ids=["lark-string", "lark-regex", "regex", "regex-term", "regex-space-class"],
)
async def test_a_grammar_that_holds_a_value_is_refused(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    caplog: pytest.LogCaptureFixture,
    definition: str,
    syntax: str,
) -> None:
    capture = capture_everything(caplog)
    async with make_client() as client:
        response = await client.post(CHAT, json=_with_grammar(definition, syntax))
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "malformed_request"
    assert response.json()["error"]["message"] == (
        "Malformed request: tools[0].custom.format.grammar.definition: "
        "a detected value cannot be replaced in a grammar"
    )
    assert upstream.calls.call_count == 0
    assert_clean(gateway_records(capture))


async def test_a_grammar_that_holds_a_value_detected_in_the_text_is_refused(
    make_client: ClientFactory, upstream: respx.MockRouter
) -> None:
    body = _with_grammar(f'start: "{PERSON}"', "lark", f"Ask {PERSON}.")
    async with make_client() as client:
        response = await client.post(CHAT, json=body)
    assert response.json()["error"]["code"] == "malformed_request"
    assert upstream.calls.call_count == 0


@pytest.fixture
def sharp_s(settings: Settings) -> Settings:
    """The test settings with a term of the dictionary that holds a sharp s."""
    term = {"term": "Strau" + chr(0xDF) + "-Werke", "type": "ORG"}
    path = Path(settings.detection.dictionary.files[0])
    path.write_text(yaml.safe_dump({"terms": [term]}), encoding="utf-8")
    return settings


@pytest.mark.parametrize("tool_definitions", [True, False])
@pytest.mark.parametrize("written", ["STRAUSS-WERKE", re.escape("STRAUSS-WERKE")])
async def test_a_grammar_that_holds_a_value_only_the_audit_reads_is_refused(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    sharp_s: Settings,
    written: str,
    tool_definitions: bool,
) -> None:
    body = _with_grammar(f"^{written}$", "regex", "Ask Strau" + chr(0xDF) + "-Werke.")
    policy = sharp_s.policy.model_copy(update={"tool_definitions": tool_definitions})
    async with make_client(sharp_s.model_copy(update={"policy": policy})) as client:
        response = await client.post(CHAT, json=body)
    assert response.json()["error"]["code"] == "leak_audit_failed"
    assert upstream.calls.call_count == 0


@pytest.mark.parametrize(("name", "status"), [("TOKEN", 400), ("WORDS", 200)])
async def test_a_terminal_named_like_a_secret_is_refused_and_under_another_name_is_not(
    make_client: ClientFactory, upstream: respx.MockRouter, name: str, status: int
) -> None:
    body = _with_grammar(f"start: {name}" + chr(10) + f"{name}: /" + chr(92) + "w+/", "lark")
    async with make_client() as client:
        response = await client.post(CHAT, json=body)
    assert response.status_code == status


async def test_a_grammar_without_a_value_is_forwarded_as_written(
    make_client: ClientFactory, upstream: respx.MockRouter
) -> None:
    definition = "start: ITEM" + chr(10) + "ITEM: /[A-Z]{3}" + chr(92) + ".[0-9]+/"
    body = _with_grammar(definition, "lark", f"Mail {EMAIL}")
    async with make_client() as client:
        response = await client.post(CHAT, json=body)
    assert response.status_code == 200
    sent = json.loads(upstream.calls.last.request.content)
    assert sent["tools"] == body["tools"]
    assert sent["messages"][0]["content"] == "Mail [EMAIL_1]"


# Anthropic metadata


@pytest.mark.parametrize("path", [MESSAGES, COUNT_TOKENS])
async def test_anthropic_metadata_leaves_with_placeholders(
    make_client: ClientFactory, upstream: respx.MockRouter, path: str
) -> None:
    metadata = {"user_id": "user-0001", "customer": PERSON, EMAIL: "x", "ssn": 78051120}
    async with make_client() as client:
        response = await client.post(path, json=_anthropic_request(metadata=metadata))
    assert response.status_code == 200
    sent = json.loads(upstream.calls.last.request.content)
    assert sent["metadata"] == {"customer": "[PERSON_1]", "[EMAIL_1]": "x", "ssn": 78051120}


async def test_an_anthropic_metadata_that_is_a_text_is_refused(
    make_client: ClientFactory, upstream: respx.MockRouter
) -> None:
    async with make_client() as client:
        response = await client.post(MESSAGES, json=_anthropic_request(metadata=EMAIL))
    assert response.status_code == 400
    assert "metadata: expected an object" in response.text
    assert EMAIL not in response.text
    assert upstream.calls.call_count == 0


# The query string


@pytest.mark.parametrize(
    ("path", "stream"),
    [(CHAT, False), (CHAT, True), (MESSAGES, False), (MESSAGES, True), (COUNT_TOKENS, False)],
)
async def test_a_query_with_an_unlisted_parameter_is_refused(
    make_client: ClientFactory,
    upstream: respx.MockRouter,
    caplog: pytest.LogCaptureFixture,
    path: str,
    stream: bool,
) -> None:
    capture = capture_everything(caplog)
    build = chat_request if path == CHAT else _anthropic_request
    body = build(stream=True) if stream else build()
    async with make_client() as client:
        response = await client.post(f"{path}?beta=true&juan.perez={EMAIL}", json=body)
    assert response.status_code == 400
    error = response.json()["error"]
    message = "The query string holds a parameter the gateway does not forward."
    if path == CHAT:
        assert (error["code"], error["message"]) == ("unsupported_query", message)
    else:
        assert error == {
            "type": "invalid_request_error",
            "message": f"{message} (unsupported_query)",
        }
    assert upstream.calls.call_count == 0
    assert_clean(gateway_records(capture))


async def test_the_query_is_checked_before_the_body_is_read(
    make_client: ClientFactory, upstream: respx.MockRouter
) -> None:
    async with make_client() as client:
        response = await client.post(f"{CHAT}?user=x", content=b"not JSON")
    assert response.json()["error"]["code"] == "unsupported_query"


@pytest.mark.parametrize("path", [CHAT, MESSAGES, COUNT_TOKENS])
async def test_a_query_of_listed_parameters_reaches_the_upstream_as_written(
    make_client: ClientFactory, upstream: respx.MockRouter, path: str
) -> None:
    body = chat_request("Hello") if path == CHAT else _anthropic_request()
    async with make_client() as client:
        response = await client.post(f"{path}?beta=true&api-version=preview", json=body)
    assert response.status_code == 200
    assert upstream.calls.last.request.url.query == b"beta=true&api-version=preview"
