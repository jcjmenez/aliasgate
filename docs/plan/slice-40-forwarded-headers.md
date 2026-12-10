# Slice 40: only provider headers reach the provider

## Goal

The gateway forwards to the provider only the request headers that the providers and their SDKs
use, plus the names the configuration adds. Every other request header is left out, including
the ones an authenticating reverse proxy adds: the session cookie, the user's email address and
name, their IP address and their access token.

Before this slice, `filter_request_headers` (architecture §7) dropped only hop-by-hop headers,
the headers named in `connection`, `host`, `content-length` and `accept-encoding`, and forwarded
the rest "as received". [deployment.md](../deployment.md) requires an authenticating proxy, an
ingress or a mesh in front of the gateway. Those add identity headers to every request
(oauth2-proxy's `X-Forwarded-Email` and `X-Forwarded-Access-Token`, Cloudflare Access's
`Cf-Access-Authenticated-User-Email`, Google IAP's `X-Goog-Authenticated-User-Email`, Azure App
Service's `X-Ms-Client-Principal-Name`, Envoy's `X-Forwarded-Client-Cert`, `Cookie`,
`X-Forwarded-For`, `Referer`), so in the deployment the documentation asks for, the provider
received the identity of every employee who used the gateway. Found by the audit of 2026-12-10
(`reports/`, local).

## Depends on

Slice 39 (merged). No open pull request touches `proxy/` or `config.py`.

## Decisions taken with the maintainer before implementation (2026-12-10)

1. **An allow list, not a list of headers to block.** A header is forwarded only when its name is
   on the list. Unknown names are left out, so a proxy whose headers nobody listed leaks nothing
   (fail closed). One list serves both upstreams and the passthrough routes: no header of one
   provider identifies anybody at the other.
2. **The list covers the providers' headers and their SDKs' headers**: `authorization`,
   `x-api-key`, `api-key`, `content-type`, `accept`, `user-agent`, `idempotency-key`,
   `x-client-request-id`, and every name starting with `anthropic-`, `openai-` or
   `x-stainless-`. An SDK then talks to the provider through the gateway as it would directly.
   The rejected stricter list left out `user-agent` and `x-stainless-*`, the SDK's telemetry
   (operating system, runtime and package versions, retry count).
3. **`upstreams.forward_headers`** adds exact header names to the list (letter case ignored).
   It covers `ANTHROPIC_CUSTOM_HEADERS`, Azure's optional headers and tracing headers. Its
   default is empty.
4. **The request log line counts the headers left out**, as `dropped_headers`. Only the number:
   header names are chosen by the client, and values hold identities (AGENTS.md rule 2).

## Decisions taken with the maintainer after the security review (2026-12-10)

5. **A proxy writing into a forwarded name is documented, not detected.** The filter reads
   names only, so a value an authenticating proxy writes into `Authorization` (oauth2-proxy's
   `--pass-authorization-header`, Traefik's `authResponseHeaders`) reaches the provider next to
   an Anthropic client's `x-api-key`. A provider key and a user's token cannot be told apart by
   name. The docs now promise only the headers the proxy adds under its own names, deployment.md
   asks not to configure the proxy that way, and the threat model lists it as residual risk 10.
   Detecting such tokens would be a slice of its own.
6. **The upstream client keeps no cookies, in this slice.** The reviewer found, and a script
   confirmed, that the one httpx client every request shares stored a provider's `Set-Cookie`
   and sent it with every later request to that provider. A cookie set on user A's answer went
   with user B's request. Invariant 7 would be false without the fix: the client the gateway
   builds now has a cookie jar whose policy refuses every cookie.

## Decisions made while writing this spec

- **Transport headers stay out, even when configured.** The hop-by-hop headers, the headers
  named in `connection`, `host`, `content-length` and `accept-encoding` are dropped before the
  allow list is read. httpx sets those itself. `forward_headers` refuses those names at
  start-up, because a name that can never be forwarded is a configuration mistake, and the
  gateway reports such mistakes when it starts.
- **`dropped_headers` counts only headers the allow list left out.** The transport headers are
  not counted. They are in every request (`host`, `content-length`), so counting them would
  hide the number that matters.
- **Prefixes match from the start of the name, dash included.** `openai-beta` is forwarded;
  `x-openai-user` and `openaiorg` are not.
- **`forward_headers` entries are header names**: RFC 9110 tokens, stored in lower case. No
  wildcards: `*` is a valid token, so it can only match a header literally named `*`.
- **Configured names that the list already holds are accepted.** Listing `authorization` again
  changes nothing.
- **Response headers do not change.** They go from the provider to the client, inside the trust
  boundary.
- **The leak probe does not cover headers.** It sends request bodies only. The reproduction is
  the script below, and the proxy tests keep it.
- `aliasgate check` does not print `forward_headers` (see "Out of scope").

## Found while specifying (2026-12-10, synthetic data)

Recipe: a scratchpad script builds the gateway with `create_app(load_settings(<empty yaml>))`
and mocks both upstreams with respx. It sends one chat request to each route with the client's
credential and 18 headers that authenticating proxies add, all with synthetic values:
- `cookie: _oauth2_proxy=ccc…`;
- the client address `198.51.100.23` in `x-forwarded-for`, `x-real-ip`, `forwarded` and
  `cf-connecting-ip`;
- the user `jdoe` or `jane.doe@example.com` in `x-forwarded-user`, `x-forwarded-email`,
  `x-auth-request-email`, `x-auth-request-user`, `remote-user`,
  `x-goog-authenticated-user-email`, `x-amzn-oidc-identity`,
  `cf-access-authenticated-user-email` and `x-ms-client-principal-name`;
- `x-forwarded-access-token: at-aaa…`;
- `x-forwarded-client-cert` with `CN=jane.doe`;
- an intranet `referer` and `origin` under `example.com`.

Then it reads the headers respx received.

- `main` (`4343fa0`): **18 of 18** reach the upstream on `POST /v1/chat/completions`, and 18 of 18
  on `POST /v1/messages`. Both answer 200.
- Provider headers, checked on 2026-12-10 against the OpenAI API reference ("Authentication",
  "Debugging requests") and the Anthropic Python SDK sources (through Context7):
  - OpenAI reads `Authorization`, `OpenAI-Organization`, `OpenAI-Project` and
    `X-Client-Request-Id` (ASCII, at most 512 characters).
  - Anthropic reads `x-api-key` or `Authorization: Bearer`, `anthropic-version` and
    `anthropic-beta`. The current Python SDK sends its API key as `Authorization: Bearer`.
  - Azure OpenAI reads `api-key` (usage §4.1).
  - The SDKs also send `User-Agent` and `x-stainless-*` telemetry.
  - The Anthropic SDK adds the user's own headers from `ANTHROPIC_CUSTOM_HEADERS`.

## Found after implementing (2026-12-10, synthetic data)

- The cookie jar: a script sent two chat requests through the gateway's own upstream client,
  the first answered with `set-cookie: __cf_bm=user-a-session; Domain=api.openai.com`. On
  `32e0ee2` the second request carried `Cookie: __cf_bm=user-a-session`; with the fix, no
  `Cookie` header.

## Decisions made while implementing

- `config.py` imports `TRANSPORT_HEADERS` from `proxy/headers.py`, so the configuration and the
  filter refuse the same names. Both are in the proxy layer (architecture §1).
- `filter_response_headers` and `filter_request_headers` share the helper that reads the
  `connection` header. The response side behaves as before.
- The 18 headers of the reproduction are `PROXY_HEADERS` in `tests/proxy/payloads.py`. The
  filter tests and the gateway tests share them.
- `_RequestLog.dropped_headers` is set in `_forward`, the only place where request headers are
  read. A request rejected before forwarding keeps 0.
- The cookie jar is `CookieJar(DefaultCookiePolicy(allowed_domains=[]))`, built fresh for each
  client by `_cookieless_jar()`. httpx's `cookies=` accepts a standard-library jar and stores
  cookies through its policy (httpx `Cookies.extract_cookies`, checked through Context7 on
  2026-12-10). A client a caller passes to `create_app` (the tests) is left as it is.

## Dependencies to add

None.

## Files

- `src/aliasgate/proxy/headers.py`: the allow list, `RequestHeaders`, the new signature of
  `filter_request_headers`, `TRANSPORT_HEADERS`.
- `src/aliasgate/config.py`: `UpstreamsSettings.forward_headers`.
- `src/aliasgate/proxy/app.py`: `_forward` passes the configured names and records the count;
  `_RequestLog.dropped_headers` in the request log line; the upstream client keeps no cookies.
- `tests/proxy/test_invariants.py`: invariant 7.
- `tests/proxy/test_headers.py`, `tests/proxy/test_app_headers.py` (new), `tests/test_config.py`,
  `tests/proxy/test_logging_hygiene.py`, `tests/proxy/test_app_anthropic.py`.
- `docs/architecture.md` (§7, decisions table), `docs/threat-model.md` (invariant 7),
  `docs/usage.md` (§4, new §4.4, §10), `docs/deployment.md`,
  `examples/aliasgate.example.yaml`, `docs/plan/README.md`, `README.md`, `CHANGELOG.md`.

## Specification

### Headers (`proxy/headers.py`)

```python
TRANSPORT_HEADERS: Final[frozenset[str]]  # hop-by-hop + host, content-length, accept-encoding

@dataclass(frozen=True, slots=True)
class RequestHeaders:
    """The client headers to forward upstream, in order, and how many the allow list left out."""

    forwarded: tuple[tuple[str, str], ...]
    not_allowed: int


def filter_request_headers(
    headers: Iterable[tuple[str, str]], *, extra: Collection[str] = ()
) -> RequestHeaders:
    ...
```

The function reads the headers in order. Letter case is ignored everywhere: `extra` holds lower
case names, and each header name is compared in lower case.
- A header in `TRANSPORT_HEADERS`, or named in a `connection` header, is dropped and not counted.
- Every other header is forwarded, with its name and value unchanged, if its lower-case name is:
  - on the fixed list;
  - starts with `anthropic-`, `openai-` or `x-stainless-`;
  - or is in `extra`.
- Any other header is left out and counted in `not_allowed`.

`filter_response_headers` does not change.

### Configuration (`config.py`)

`UpstreamsSettings.forward_headers: tuple[str, ...] = ()`. Each entry must be an RFC 9110 token
(`[!#$%&'*+.^_`|~0-9A-Za-z-]+`) and is stored in lower case. An entry in `TRANSPORT_HEADERS` is
refused. The error names the field and the entry's position, never the name.

### Proxy (`proxy/app.py`)

`_forward` calls `filter_request_headers(..., extra=settings.upstreams.forward_headers)`, sets
`log.dropped_headers` to `not_allowed`, and adds `content-type` when it is missing, as today. The
request log line gets `dropped_headers` after `unrestored_tool_calls`. It is 0 for a request that
was never forwarded. The upstream client that `create_app` builds keeps no cookies (decision 6).

### Architecture (`docs/architecture.md`)

- §7: the gateway forwards `Authorization`, `x-api-key`, `api-key` and the other names on the
  allow list, plus `upstreams.forward_headers`; every other request header is left out and
  counted (`dropped_headers`).
- A row in the decisions table: allow list, rejected: a list of headers to block; forwarding as
  received.

### Threat model (`docs/threat-model.md`)

Security invariant 7: of the client's request headers, only those on the allow list or named in
`upstreams.forward_headers` are forwarded upstream, and the gateway sends no cookie of its own.
Residual risk 9 gains the values of forwarded headers; residual risk 10 is a proxy writing into a
forwarded name (decision 5).

### Documentation

- `usage.md`:
  - §4: the gateway forwards the client's key and the provider headers.
  - New §4.4 "Headers": the list, `forward_headers` with an example (`x-trace-id`), and a
    warning that a name added there reaches the provider.
  - §10: `dropped_headers` in the log line.
- `deployment.md`: a bullet saying that the headers the authenticating proxy adds are not
  forwarded.
- `examples/aliasgate.example.yaml`: `forward_headers: []` with a comment.
- CHANGELOG:
  - `### Fixed`: the identity headers of an authenticating proxy were sent to the provider.
  - `### Added`: `upstreams.forward_headers` and `dropped_headers`.
  - `### Changed`: a header outside the list is no longer forwarded.

## Tests

Synthetic values only: documentation addresses (198.51.100.0/24), `example.com`, and tokens built
at run time (`"at-" + "a" * 24`).

### Changed by this slice

The allow list leaves out the `x-…` names that these tests use as the headers that stay. Each
one keeps what it checks, now with headers on the list or passed in `extra`:

- `tests/proxy/test_headers.py`:
  - `test_request_drops_each_listed_header_in_any_letter_case`: the headers kept around the
    dropped one become `accept` and `user-agent`, and the dropped name is also passed in
    `extra`, so the test shows that transport wins over the configuration.
  - `test_request_keeps_credentials_and_provider_headers_in_order`: `x-custom` is no longer
    forwarded. The test keeps the credentials and provider headers, and the repeated header
    becomes `anthropic-beta`.
  - `test_headers_named_in_connection_are_dropped`, `test_empty_tokens_in_connection_are_ignored`
    and `test_filters_accept_any_iterable`, request side: the kept header goes into `extra`.
  - Every request-side assertion reads `.forwarded`, because the return type changes.
- `tests/proxy/test_logging_hygiene.py`: `INFO_KEYS` gains `dropped_headers`.
- `tests/proxy/test_app_anthropic.py`: the exact request log line gains `"dropped_headers": 0`.
- `tests/test_config.py`: `DEFAULTS` gains `"forward_headers": ()`. Four tests compare
  against it: `test_defaults_without_file_or_environment`,
  `test_constructing_settings_directly_gives_defaults_and_ignores_the_process_environment`,
  `test_empty_config_file_gives_defaults` and
  `test_unrelated_environment_variables_are_ignored`.
- `tests/proxy/test_app.py`: in `test_unexpected_errors_get_a_fixed_500_message`, the stand-in
  for `filter_request_headers` now accepts `extra`. Without it, the stand-in fails on its
  signature instead of on its own error. The test passed either way.

### New tests

`tests/proxy/test_headers.py`

- `test_request_forwards_every_name_on_the_allow_list_in_any_letter_case` (parametrised over the
  eight names and one name per prefix, in three letter cases).
- `test_request_leaves_out_and_counts_headers_an_authenticating_proxy_adds` (parametrised over
  the 18 names of the reproduction).
- `test_prefixes_match_only_at_the_start_with_their_dash`: `x-openai-user`, `openaiorg`,
  `anthropic`, `x-stainless` are left out; `openai-beta`, `anthropic-beta`, `x-stainless-os`
  are forwarded.
- `test_extra_names_are_forwarded_in_any_letter_case`.
- `test_not_allowed_counts_neither_transport_headers_nor_forwarded_ones`.
- Property, 300 examples: for any list of headers whose names come from a set mixing allowed,
  transport, proxy and random token names in any letter case:
  - every forwarded header is allowed and is not a transport header;
  - the forwarded headers keep their input order;
  - forwarded, transport and `not_allowed` add up to the input length.

`tests/proxy/test_app_headers.py` (new)

- `test_headers_an_authenticating_proxy_adds_reach_neither_upstream` (both routes): the
  reproduction's 18 headers, none in the upstream request. The credential, `anthropic-version`
  and `user-agent` are still in it.
- `test_a_passthrough_request_forwards_only_allowed_headers`.
- `test_a_configured_header_reaches_the_upstream`: `forward_headers: [X-Trace-Id]` forwards
  `x-trace-id`, and `cookie` is still left out.
- `test_the_request_log_line_counts_the_headers_left_out`: 18 for the reproduction, 0 for a
  request with only provider headers. No header name or value appears in any log record, at
  DEBUG.
- `test_a_request_that_is_not_forwarded_logs_no_dropped_headers`: a 400 has `dropped_headers` 0.
- `test_a_cookie_a_provider_sets_is_never_sent_with_a_later_request`: through the client the
  gateway builds itself, the provider's `Set-Cookie` still reaches the client, and neither
  upstream request carries a `Cookie`.
- The first test also covers `POST /v1/messages/count_tokens` and a streamed chat request
  (security review).

`tests/proxy/test_invariants.py`

- `test_only_allowed_client_headers_reach_the_upstream` (both dialects): two requests through
  the client the gateway builds, with the reproduction's 18 headers and a provider `Set-Cookie`
  on each answer. Neither upstream request carries a proxy header or a `Cookie`.

`tests/test_config.py`

- `test_forward_headers_are_stored_in_lower_case`.
- `test_forward_headers_refuse_a_name_that_is_not_a_token` (`x trace`, empty, `x:y`).
- `test_forward_headers_refuse_a_transport_header` (parametrised over `TRANSPORT_HEADERS`). The
  error does not contain the name.
- `test_forward_headers_default_to_none`.

Mutation:
- drop the prefix check;
- ignore `extra`;
- compare without lower-casing;
- count transport headers in `not_allowed`;
- read the allow list before the transport check;
- match prefixes without their dash;
- skip the transport refusal in the configuration;
- log `not_allowed` as 0;
- build the upstream client without the cookie jar.

Timing: none. The filter is linear in the number of headers, and the request size limit bounds
it.

## Acceptance checklist

- [ ] The reproduction gives 0 of 18 on both routes (recorded in the pull request).
- [ ] Every existing test passes, apart from the expectations listed in "Changed by this slice".
- [ ] The six evaluation reports and the leak probe's counts are identical to `main`'s (no
      detection change).
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, threat model, usage, deployment, example configuration, plan README, README
      and CHANGELOG are updated in the same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- Response headers.
- Removing headers inside the request body (`metadata`, `user`: slice 20 and policy
  `strip_user_identifiers`).
- `aliasgate check` printing `forward_headers`.
- A separate list per upstream.
- Telling a provider key from a user's token written into a forwarded name (threat model,
  residual risk 10).
- Client authentication in the gateway (deployment.md: it belongs in front of it).
