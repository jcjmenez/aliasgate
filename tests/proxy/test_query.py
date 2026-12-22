"""Which query strings the gateway forwards (slice 47, architecture 7)."""

import string

import pytest
from hypothesis import given
from hypothesis import strategies as st

from aliasgate.proxy.query import is_forwardable


@pytest.mark.parametrize(
    "query",
    [
        b"",
        b"api-version=2026-01-01",
        b"api-version=preview",
        b"beta=true",
        b"api-version=2026-01-01-preview&beta=true",
        b"beta=true&beta=false",
        b"api-version=v1.2_3",
        b"beta=" + b"a" * 64,
    ],
)
def test_a_query_of_listed_parameters_is_forwardable(query: bytes) -> None:
    assert is_forwardable(query)


@pytest.mark.parametrize(
    "query",
    [
        b"user=x",
        b"beta=true&user=x",
        b"user=x&beta=true",
        b"Beta=true",
        b"API-VERSION=preview",
        b"xbeta=true",
        b"beta2=true",
        b"beta",
        b"beta=",
        b"=true",
        b"&",
        b"beta=true&",
        b"&beta=true",
        b"beta=true&&beta=true",
        b"beta=true;user=x",
        b"beta=true=x",
        b"beta=ana.vidal@example.org",
        b"beta=ana%2Evidal",
        b"b%65ta=true",
        b"beta=a+b",
        b"beta=a b",
        b"beta=true\n",
        b"beta=" + "\u00e9".encode(),
        b"beta=" + b"a" * 65,
        b"?beta=true",
    ],
)
def test_any_other_query_is_not(query: bytes) -> None:
    assert not is_forwardable(query)


_VALID = st.sampled_from([b"beta=true", b"api-version=preview", b"api-version=2026-01-01"])
_NOISE = st.sampled_from([b"", b"beta", b"=", b"&", b"user=x", b"%40", b"@", b";", b"\n", b"1"])
_PARTS = _VALID | st.tuples(_VALID | _NOISE, _NOISE).map(b"".join)


@given(st.lists(_PARTS, max_size=4).map(b"&".join))
def test_property_a_forwardable_query_holds_listed_names_and_plain_values_only(
    query: bytes,
) -> None:
    pairs = [part.split(b"=") for part in query.split(b"&")] if query else []
    plain = all(
        len(pair) == 2
        and pair[0] in (b"beta", b"api-version")
        and 1 <= len(pair[1]) <= 64
        and set(pair[1]) <= set(string.ascii_letters.encode() + b"0123456789._-")
        for pair in pairs
    )
    assert is_forwardable(query) == plain
