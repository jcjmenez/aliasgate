"""Which headers cross the gateway in each direction (architecture §7)."""

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from typing import Final

_HOP_BY_HOP: Final = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
# httpx sets host and content-length itself and negotiates its own encoding.
TRANSPORT_HEADERS: Final = _HOP_BY_HOP | {"host", "content-length", "accept-encoding"}
# httpx has already decoded the body, and the gateway re-serialises it.
_RESPONSE_DROPPED: Final = _HOP_BY_HOP | {"content-length", "content-encoding"}
# The request headers the providers and their SDKs use (slice 40).
_ALLOWED: Final = frozenset(
    {
        "authorization",
        "x-api-key",
        "api-key",
        "content-type",
        "accept",
        "user-agent",
        "idempotency-key",
        "x-client-request-id",
    }
)
_ALLOWED_PREFIXES: Final = ("anthropic-", "openai-", "x-stainless-")


@dataclass(frozen=True, slots=True)
class RequestHeaders:
    """The client headers to forward upstream, in order, and how many the allow list left out."""

    forwarded: tuple[tuple[str, str], ...]
    not_allowed: int


def _named_in_connection(pairs: list[tuple[str, str]]) -> set[str]:
    return {
        token.strip().lower()
        for name, value in pairs
        if name.lower() == "connection"
        for token in value.split(",")
    }


def filter_request_headers(
    headers: Iterable[tuple[str, str]], *, extra: Collection[str] = ()
) -> RequestHeaders:
    """Client headers to forward upstream, in order and unchanged, case-insensitively.

    Transport headers (`TRANSPORT_HEADERS` and any header named in `connection`) are dropped
    and not counted. Of the rest, a header is forwarded when its name is on the allow list,
    starts with `anthropic-`, `openai-` or `x-stainless-`, or is in `extra` (lower-case names);
    any other is left out and counted in `not_allowed`.
    """
    pairs = list(headers)
    named = _named_in_connection(pairs)
    forwarded: list[tuple[str, str]] = []
    not_allowed = 0
    for name, value in pairs:
        lower = name.lower()
        if lower in TRANSPORT_HEADERS or lower in named:
            continue
        if lower in _ALLOWED or lower.startswith(_ALLOWED_PREFIXES) or lower in extra:
            forwarded.append((name, value))
        else:
            not_allowed += 1
    return RequestHeaders(tuple(forwarded), not_allowed)


def filter_response_headers(headers: Iterable[tuple[str, str]]) -> list[tuple[str, str]]:
    """Upstream headers to return: hop-by-hop headers, any header named in `connection`,
    `content-length` and `content-encoding` removed, case-insensitively; the rest kept in
    order."""
    pairs = list(headers)
    named = _named_in_connection(pairs)
    return [
        (name, value)
        for name, value in pairs
        if name.lower() not in _RESPONSE_DROPPED and name.lower() not in named
    ]
