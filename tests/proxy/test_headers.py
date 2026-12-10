from collections.abc import Callable, Iterable

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from payloads import PROXY_HEADERS

from aliasgate.proxy.headers import (
    TRANSPORT_HEADERS,
    filter_request_headers,
    filter_response_headers,
)

_HOP_BY_HOP = [
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
]
_REQUEST_ONLY = ["host", "content-length", "accept-encoding"]
_RESPONSE_ONLY = ["content-length", "content-encoding"]
_ALLOWED = [
    "authorization",
    "x-api-key",
    "api-key",
    "content-type",
    "accept",
    "user-agent",
    "idempotency-key",
    "x-client-request-id",
    "anthropic-version",
    "openai-organization",
    "x-stainless-os",
]

type _Filter = Callable[[Iterable[tuple[str, str]]], list[tuple[str, str]]]


def _cases(names: list[str]) -> list[str]:
    return [variant for name in names for variant in (name, name.upper(), name.title())]


def _forwarded(
    headers: Iterable[tuple[str, str]], extra: tuple[str, ...] = ()
) -> list[tuple[str, str]]:
    return list(filter_request_headers(headers, extra=extra).forwarded)


def _forward_request(headers: Iterable[tuple[str, str]]) -> list[tuple[str, str]]:
    return list(filter_request_headers(headers, extra=("x-hop", "x-other", "x-kept")).forwarded)


@pytest.mark.parametrize("name", _cases(_HOP_BY_HOP + _REQUEST_ONLY))
def test_request_drops_each_listed_header_in_any_letter_case(name: str) -> None:
    headers = [("accept", "1"), (name, "value"), ("user-agent", "2")]
    assert _forwarded(headers, extra=(name.lower(),)) == [("accept", "1"), ("user-agent", "2")]


@pytest.mark.parametrize("name", _cases(_HOP_BY_HOP + _RESPONSE_ONLY))
def test_response_drops_each_listed_header_in_any_letter_case(name: str) -> None:
    headers = [("x-before", "1"), (name, "value"), ("x-after", "2")]
    assert filter_response_headers(headers) == [("x-before", "1"), ("x-after", "2")]


def test_request_keeps_credentials_and_provider_headers_in_order() -> None:
    token = "Bearer " + "t" * 24
    headers = [
        ("authorization", token),
        ("content-type", "application/json"),
        ("x-api-key", "k" * 16),
        ("OpenAI-Organization", "org-example"),
        ("anthropic-version", "2023-06-01"),
        ("user-agent", "example-client/1.0"),
        ("anthropic-beta", "a"),
        ("anthropic-beta", "b"),
    ]
    assert _forwarded(headers) == headers


def test_response_keeps_other_headers_including_repeated_ones_in_order() -> None:
    headers = [
        ("content-type", "application/json"),
        ("retry-after", "7"),
        ("set-cookie", "a=1"),
        ("set-cookie", "b=2"),
        ("x-request-id", "req_example"),
    ]
    assert filter_response_headers(headers) == headers


def test_response_keeps_host_and_accept_encoding_which_are_request_only() -> None:
    headers = [("host", "example.com"), ("accept-encoding", "gzip")]
    assert filter_response_headers(headers) == headers


@pytest.mark.parametrize("filter_headers", [_forward_request, filter_response_headers])
def test_headers_named_in_connection_are_dropped(filter_headers: _Filter) -> None:
    headers = [
        ("Connection", "keep-alive, X-Hop , x-other"),
        ("x-hop", "1"),
        ("X-Other", "2"),
        ("x-kept", "3"),
    ]
    assert filter_headers(headers) == [("x-kept", "3")]


def test_empty_tokens_in_connection_are_ignored() -> None:
    headers = [("connection", " , ,"), ("x-kept", "1")]
    assert _forwarded(headers, extra=("x-kept",)) == [("x-kept", "1")]


def test_filters_accept_any_iterable() -> None:
    assert _forwarded(iter([("x-a", "1"), ("host", "h")]), extra=("x-a",)) == [("x-a", "1")]


# The allow list (slice 40) --------------------------------------------------------------------


@pytest.mark.parametrize("name", _cases(_ALLOWED))
def test_request_forwards_every_name_on_the_allow_list_in_any_letter_case(name: str) -> None:
    result = filter_request_headers([(name, "value")])
    assert list(result.forwarded) == [(name, "value")]
    assert result.not_allowed == 0


@pytest.mark.parametrize(("name", "value"), PROXY_HEADERS.items())
def test_request_leaves_out_and_counts_headers_an_authenticating_proxy_adds(
    name: str, value: str
) -> None:
    for variant in _cases([name]):
        result = filter_request_headers([("authorization", "Bearer x"), (variant, value)])
        assert list(result.forwarded) == [("authorization", "Bearer x")]
        assert result.not_allowed == 1


def test_prefixes_match_only_at_the_start_with_their_dash() -> None:
    names = [
        "x-openai-user",
        "openaiorg",
        "anthropic",
        "x-stainless",
        "openai-beta",
        "anthropic-beta",
        "x-stainless-os",
    ]
    result = filter_request_headers([(name, "1") for name in names])
    assert [name for name, _ in result.forwarded] == [
        "openai-beta",
        "anthropic-beta",
        "x-stainless-os",
    ]
    assert result.not_allowed == 4


def test_extra_names_are_forwarded_in_any_letter_case() -> None:
    headers = [("X-Trace-Id", "t1"), ("x-trace-id", "t2"), ("X-TRACE-ID", "t3"), ("cookie", "c")]
    result = filter_request_headers(headers, extra=("x-trace-id",))
    assert list(result.forwarded) == headers[:3]
    assert result.not_allowed == 1


def test_not_allowed_counts_neither_transport_headers_nor_forwarded_ones() -> None:
    headers = [
        ("host", "gateway.test"),
        ("content-length", "12"),
        ("connection", "x-gone"),
        ("x-gone", "1"),
        ("authorization", "Bearer x"),
        ("cookie", "c"),
        ("referer", "https://intranet.example.com"),
    ]
    result = filter_request_headers(headers, extra=("x-gone",))
    assert list(result.forwarded) == [("authorization", "Bearer x")]
    assert result.not_allowed == 2


def test_transport_headers_are_the_hop_by_hop_ones_and_those_httpx_sets() -> None:
    assert frozenset(_HOP_BY_HOP + _REQUEST_ONLY) == TRANSPORT_HEADERS


_NAMES = st.sampled_from(
    _ALLOWED
    + list(PROXY_HEADERS)
    + _HOP_BY_HOP
    + _REQUEST_ONLY
    + ["anthropic-beta", "openai-project", "x-stainless-retry-count", "x-trace-id", "x-custom"]
) | st.text(alphabet="abcdefghijklmnopqrstuvwxyz-", min_size=1, max_size=12)
_CASED = st.tuples(_NAMES, st.sampled_from([str.lower, str.upper, str.title])).map(
    lambda pair: pair[1](pair[0])
)


@settings(max_examples=300)
@given(
    st.lists(st.tuples(_CASED, st.sampled_from(["", "1", "x-trace-id", "a, b"])), max_size=12),
    st.sets(st.sampled_from(["x-trace-id", "x-custom", "cookie"]), max_size=2),
)
def test_property_only_allowed_headers_are_forwarded_in_order_and_the_rest_is_counted(
    headers: list[tuple[str, str]], extra: set[str]
) -> None:
    result = filter_request_headers(headers, extra=tuple(extra))
    named = {
        token.strip().lower()
        for name, value in headers
        if name.lower() == "connection"
        for token in value.split(",")
    }
    transport = [pair for pair in headers if pair[0].lower() in TRANSPORT_HEADERS | named]
    for name, _ in result.forwarded:
        lower = name.lower()
        assert lower not in TRANSPORT_HEADERS
        assert lower not in named
        assert (
            lower in _ALLOWED[:8]
            or lower.startswith(("anthropic-", "openai-", "x-stainless-"))
            or lower in extra
        )
    others = [pair for pair in headers if pair not in transport]
    remaining = iter(others)
    assert all(pair in remaining for pair in result.forwarded)  # a subsequence, in order
    assert len(result.forwarded) + len(transport) + result.not_allowed == len(headers)
