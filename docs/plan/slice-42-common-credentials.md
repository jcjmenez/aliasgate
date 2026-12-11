# Slice 42: keys of common providers, passwords in URLs and Authorization credentials

## Goal

The rules find the credentials people paste most often when they ask a model for help, and
which reached the provider unchanged:
- the secret keys of Stripe, Google, Hugging Face and GitLab;
- the password of a URL that holds credentials (`postgres://app:<password>@localhost:5432/app`);
- the credentials of a `Bearer` or `Basic` authorization scheme
  (`Authorization: Bearer <token>`).

Each is replaced as a `SECRET`. Only the password of a URL and only the credentials after
`Bearer` or `Basic` are replaced, so the model still sees the scheme, the user, the host and
the word `Bearer`. A password that is a word is replaced wherever the word appears, as any
detected value (decision 5).

Before this slice the `SECRET` rules knew `sk-` keys, GitHub, AWS and Slack tokens, JSON Web
Tokens and PEM keys. A URL's password was replaced only by accident, when it and the host after
it had the shape of an email address (`<password>@db.example.com`). In that case the host went
with it. A host without a dot (`localhost`, a container's name such as `db`) left the password
in the clear. So did a password holding `#`, `&` or `!`, which cut the address. Found by the
audit of 2026-12-10 (`reports/`, local).

## Depends on

Slice 41 (merged). No pull request is open.

## Decisions taken with the maintainer before implementation (2026-12-11)

1. **Prefixes.** Stripe secret and restricted keys, live and test (`sk_live_`, `sk_test_`,
   `rk_live_`, `rk_test_`), organisation keys (`sk_org_live_`, `sk_org_test_`) and webhook
   signing secrets (`whsec_`); Google API keys (`AIza` and 35 characters); Hugging Face tokens
   (`hf_`, `hf_oauth_`); every prefix of GitLab's token table. Not now: npm, PyPI, SendGrid and
   other providers.
2. **A URL's password, not its user.** In any scheme, `scheme://user:password@host` gives
   `password` as a `SECRET`, up to the last `@` before a space, a quote or an angle bracket.
   So a `#`, `&`, `/` or `@` written unescaped stays inside it. The user and the host stay
   visible to the model. Rejected: replacing `user:password` whole, and only database schemes.
3. **`Bearer` and `Basic` anywhere.** `Bearer` (any case) followed by RFC 6750 credentials of
   at least 16 characters. `Basic` followed by a token68 that decodes from base64 to
   `user:password`. Both are found whatever comes before the word, so
   `"Authorization": "Bearer …"` in a JSON text and the bare value `Bearer …` under any key
   are found. Only the credentials are replaced. Rejected: requiring `Authorization:` before
   the scheme.
4. **Passwords under a key are a later slice.** `Password=…;` in a connection string,
   `DB_PASSWORD=…`, `password: …` and `"password": "…"` need detection by key, as slice 35 does
   for SSNs, and their own measure of false positives. They are noted in the backlog with the
   numbers below.

## Decisions made while writing this spec

- **Prefix and minimum length, no exact length.** The vendors' pages state the prefixes and
  nothing about length or alphabet (checked on 2026-12-11, see "External facts"). Each rule
  takes a prefix and at least as many characters as the shortest known key, as the `sk-` rule
  does. The minimum is 20 for Stripe, Hugging Face and GitLab, and 35 after `AIza` for Google.
  A longer run is taken whole: a key glued to more letters is replaced with them rather than
  cut.
- **Google: `AIza` and 35 or more of `[A-Za-z0-9_-]`.** Google's pages do not state the shape.
  The example key on the API keys page has 39 characters, starts with `AIza` and uses letters,
  digits, `-` and `_`.
- **GitLab: all 14 prefixes of the table** (`glpat-`, `gloas-`, `gldt-`, `glrt-`, `glrtr-`,
  `glcbt-`, `gljsrt-`, `glptt-`, `glft-`, `glimt-`, `glagent-`, `glwt-`, `glsoat-`, `glffct-`),
  20 or more of `[A-Za-z0-9_-]`, then any number of dot-separated pieces of the same characters,
  for routable tokens. A dot that ends a sentence stays outside. The session cookie
  `_gitlab_session=` gives its value (16 or more letters and digits), not the name.
  A personal access token's prefix can be configured, and a custom prefix is not found.
- **Publishable keys are not secrets.** `pk_live_` and `pk_test_` keys are meant for browsers.
- **Bearer: RFC 6750 `b64token`, at least 16 characters, no final dot.** The grammar is
  `1*( ALPHA / DIGIT / "-" / "." / "_" / "~" / "+" / "/" ) *"="`. A final `.` is read as the
  end of a sentence. Below 16 characters, English words after "bearer" would be taken (`bearer
  bonds`, `Bearer authentication` has 14 letters). RFC 6750's own example token has 15
  characters and is not found. Real tokens are longer, and the JWT and provider rules find
  most of them anyway.
- **Basic: the token must decode.** Standard base64 (`A-Z a-z 0-9 + /`, up to two `=`, padding
  optional), decoding to printable UTF-8 that holds a colon (RFC 7617: user-id, `:`, password).
  That check, not a length, keeps `Basic usage` and `Basic internationalization` out.
- **The value is a group of the pattern.** `_Rule` gains `group: int = 0`. The validator reads
  that group, and the span is that group's. The rules that need it are `Bearer` and `Basic`.
  `_gitlab_session=` uses a fixed-width lookbehind instead.
- **A URL password is scanned, not matched by one pattern.** A greedy pattern that backtracks to
  the last `@` is quadratic on `a://b:a://b:…`. `_scan_url_passwords` finds each `scheme://user:`
  with a pattern. Then it finds the end of the run once per run, and the run's last `@` once
  per run. It is linear.
- **A port is not a password.** After the colon, digits followed by `/`, `?` or `#` are a port
  and a path, so `http://localhost:3000/@alice` has no password. Digits followed by `@` are a
  password (`https://user:1234@host`).
- **The last `@` of the run.** A URL that also holds an `@` after its host
  (`https://u:pw@host/?to=ana@example.org`) has everything up to that `@` replaced as its
  password. The model loses the host and the query, and nothing leaks. Rejected: ending the
  password at the first `/`, `?` or `#` after the user, as a URL parser does. A password
  written unescaped with one of them (`Gu3st#Pass`) would be cut, and pasting such a URL is
  how people ask why their connection fails.
- **The email the password forms with the host is dropped** (narrowed after the security
  review, see below). When `SECRET` is enabled, an `EMAIL` span whose `@` is the `@` that ends
  a URL password holding none of `@`, `/`, `?` and `#` is not reported. That `@` separates
  the credentials from the host, not a mailbox from a domain, and the email span would take the
  host with the password. With `SECRET` disabled the email is still reported, so the password
  is still replaced as before. This happens inside the rule detector, between two of its own
  types. The resolution and the absorption of the engine are unchanged.
- **The ML layer is unchanged.** It does not read keys or tokens.

## Decision taken with the maintainer after the security review (2026-12-11)

5. **A URL password is a secret even when it is a word or a default.**
   `postgres://postgres:postgres@localhost:5432/postgres` sends
   `[SECRET_1]://[SECRET_1]:[SECRET_1]@localhost:5432/[SECRET_1]`, and the word is replaced in
   the prose too, because propagation replaces a detected value wherever it appears. With
   `app:password` and a tool whose schema has a property `password`, the leak audit finds the
   password in the property name, which is forwarded as written, and the request fails with
   `500 leak_audit_failed`. A weak or default password is still the credential of something.
  The CHANGELOG says so under "Changed".
   Rejected: a password equal to the user is not a secret (the provider would see it), and a
   fixed list of default passwords (arbitrary, and they can be real). Two gateway tests pin
   both effects.

## Found while specifying (2026-12-11, synthetic data)

**Leak probe.** Candidate `common-credentials` (new, see "Specification"): 19 forms and 3
controls. Each goes into the 4 text places once, and into the 4 object places under the keys
`note` and `Authorization`:

| Tree | Leaked | Controls leaked |
|---|---|---|
| `main`, rules | 228 of 228 | 0 of 36 |
| `main`, `--ml` | 216 of 228 | 0 of 36 |
| prototype (`proto-42`), rules | 0 of 228 | 0 of 36 |

A password with `%40` (an escaped `@`) was already replaced on `main`. The decoded text
holds an email address that spans the whole password, so that form is a control.

**Passwords under a key** (out of scope, decision 4). A scratchpad candidate with the leak
probe's settings and places sent 8 forms: an ADO.NET and an ODBC connection string, an
environment line, a YAML line, a JSON text, `Authorization: Token …`, an OAuth answer's
`access_token`, and the bare password. They went into the text places, and into the object
places under the keys `password`, `api_key` and `client_secret`. 128 of 128 leaked, on `main`
and on the prototype alike.

**False positives.** Recipe: the rule detector with `SECRET` and `EMAIL` read every `.py`,
`.md`, `.rst`, `.txt`, `.pyi`, `.json`, `.yaml`, `.yml`, `.toml` and `.cfg` file under `docs`,
`src`, `tests`, `tools` and `.venv/lib`. That is 13,229 files and 229 million characters of
real code and documentation, `httpx`, `requests`, `pydantic`, `fsspec` and `transformers`
among them. `SECRET` spans went from 1 to 40:
- 35 are passwords or tokens in example URLs (`user:pass@`, `username:token@`);
- 1 is the Hugging Face hub's public CI token;
- 3 are URL-shaped strings whose `user:x@` is not a credential (`github://org:repo@sha` twice,
  and a URL grammar in a docstring).

No `Bearer`, `Basic`, Stripe, Google or GitLab span was found. `EMAIL` spans went from 7,243 to
7,229. Every one lost was a URL password and its host. The six evaluation reports
(rules only) are byte-identical to `main`'s.

**Timing.** The prototype's rule detector, with `SECRET` and `EMAIL`, on about 100,000
characters of each adversarial input:
- `a://b:` repeated, `a://:` repeated, one run of `a://b:` ending in `@h`;
- `bearer ` repeated, `Bearer ` and 100,000 dots;
- `Basic ` and 100,000 `A` then `===`;
- `glpat-` and 20 letters then `.a` repeated;
- `AIza` repeated;
- a URL password followed by 15,000 email addresses.

Each took 9 to 30 ms. Ten times the input took ten times as long (`a://b:`: 18 ms and 179 ms).

**Stress.** The property tests of `tests/detectors/test_rules.py`, `tests/test_engine.py` and
`tests/test_escapes.py` ran at 2,000 examples on the prototype, with the new vectors among the
pieces the rule properties draw: 1,809 passed. With the prototype, the whole suite but `ml`
passed unchanged (6,752 tests).

## External facts verified (2026-12-11)

- Stripe, https://docs.stripe.com/keys: publishable `pk_`, secret `sk_`, restricted `rk_`,
  test and live (`sk_test_`, `sk_live_`, `rk_live_`), organisation keys `sk_org_live_` and
  `sk_org_test_`. No length or alphabet is stated. https://docs.stripe.com/webhooks: the
  signing secret starts with `whsec_`.
- GitLab, https://docs.gitlab.com/security/tokens/ ("Token prefixes"): the 14 prefixes above
  and the `_gitlab_session=` cookie. Only the personal access token prefix can be configured.
  No length or alphabet is stated.
- Hugging Face, https://huggingface.co/docs/hub/security-tokens: `hf_` in the code sample and
  `hf_oauth_` for OAuth access tokens. No length or alphabet is stated.
- Google Cloud, https://docs.cloud.google.com/docs/authentication/api-keys: neither the
  `AIza` prefix nor a length is stated. The example key shown is 39 characters, starts with
  `AIza`, and holds letters, digits, `-` and `_`.
- RFC 6750 §2.1: `b64token = 1*( ALPHA / DIGIT / "-" / "." / "_" / "~" / "+" / "/" ) *"="`,
  `credentials = "Bearer" 1*SP b64token`. RFC 7617 §2: Basic credentials are the base64 of
  user-id, `:` and password, in token68 syntax. A user-id holding a colon is invalid.
- PostgreSQL 19, libpq §32.1.1.2:
  `postgresql://[userspec@][hostspec][/dbname][?paramspec]`, `userspec` is
  `user[:password]`, the scheme is `postgresql://` or `postgres://`, and symbols with special
  meaning must be percent-encoded.

## Found by the security review (2026-12-11, synthetic data)

- **Blocker: a test domain outside the plan's.** `cluster0.example.net` became
  `cluster0.example.com` (AGENTS.md rule 1 names `example.com` and `example.org`).
- **The domain of an address after a URL password.** The password runs to the last `@` of the
  run, so in `dsn=postgres://app:<pw>@db/app,owner=ana.vidal@vidal.example.org` it ran to the
  address's `@`, the address's email span was dropped, and `@vidal.example.org` reached the
  provider. On `main` the address was replaced whole. Fixed: the email is dropped only when the
  password holds none of `@`, `/`, `?` and `#`, the characters that end the authority or the
  userinfo (RFC 3986), and then that `@` separates the credentials from the URL's own host.
  Otherwise the address is kept and the engine merges it with the password (slice 38's
  absorption), so the request sends one `[SECRET_1]`. The same holds for an escaped address
  (`?notify=ana.vidal%40vidal.example.org`), which the decoded level finds. A first fix checked
  only `@`; the second review found that a port that is not digits
  (`http://localhost:${PORT}/api/invite?email=ana.vidal@vidal.example.org`, a word, an IPv6
  host in brackets) still let the domain through. The cost: a password with a `#` or a `/`
  written unescaped takes the host with it, as on `main` for a host with a dot.
- **A scheme written twice.** `Bearer Bearer <token>` sent the token: the group `Bearer` was
  rejected (too short) and `_scan` resumed one character after the group's start, inside the
  second word. Fixed: it resumes one character after the match's start, as before slice 42.
  Each rejected group is searched again at most once, so the scan stays linear.
- **Basic credentials in Windows-1252 and Latin-1.** RFC 7617 leaves the charset undefined,
  so a token is a secret when it reads as printable text with a colon in UTF-8 or in
  Windows-1252 (`€`, and `contraseña` as Latin-1 writes it). A third, Latin-1 reading was
  tried and dropped: the mutation run showed it could accept nothing more, since Windows-1252
  reads Latin-1's printable characters the same way and the five bytes it cannot read are
  control characters in Latin-1. A token whose every reading holds a control character is
  still not a secret. The false-positive scan was run again with these rules: no new span in
  third-party code.
- **Credential-shaped literals.** The synthetic password and the URLs with credentials in the
  tests and the probe are assembled at run time, as the plan README asks, and no `noqa: S105`
  is left.
- **Docs.** "The scheme, the user and the host stay" now names its two exceptions, and the
  threat model lists what is still sent: a URL password with a space, a quote or an angle
  bracket, one starting with digits followed by `/`, `?` or `#` (read as a port), and Basic
  credentials with a control character.
- **Accepted (utility, nothing leaks).** In a compact JSON text that escapes its quotes as
  `\u0022`, the raw level reads the whole text as one run, so a URL password there runs to the
  text's last `@`. The decoded level reads the quotes, and the merge sends no part of an
  address.

## Decisions made while implementing

- **The validators have names.** `_bearer_credentials` (at least `_BEARER_MIN` characters) and
  `_basic_credentials`, rather than lambdas, so a mutation can target each and their
  docstrings say why.
- **The run end has no `\Z` branch.** `_URL_RUN_END` matches whitespace, a quote or an angle
  bracket, and a run with none ends at the end of the text, so both branches are reachable.
- **More tests than listed.** `test_organisation_and_oauth_keys_are_secrets` (`sk_org_live_`,
  `sk_org_test_`, `hf_oauth_`) and `test_other_email_addresses_next_to_a_url_password_are_kept`.
  The gateway test file also has an `ml` test, which sends the same values with the ML layer on.
- **`test_url_password_is_still_an_email_with_its_host_when_secrets_are_off` passes on `main`.**
  It records behaviour this slice keeps, and kills the mutant that drops the email with secrets
  off.

## Dependencies to add

None. `base64` and `binascii` are in the standard library.

## Files

- `src/aliasgate/detectors/rules.py`: `_Rule.group`, the prefix, `Bearer` and `Basic` rules,
  `_basic_credentials`, `_scan_url_passwords`, the dropped email.
- `tools/leak_probe.py`: candidate `common-credentials`.
- `tests/detectors/test_rules.py`, `tests/proxy/test_app_credentials.py` (new).
- `docs/usage.md` (§6.1), `docs/architecture.md` (§3.2, §10), `docs/threat-model.md` (residual
  risk 1), `docs/plan/backlog.md` (§9), `docs/plan/README.md`, `README.md`, `CHANGELOG.md`.

## Specification

### Rules (`detectors/rules.py`)

`_Rule` gains `group: int = 0`. `_scan` takes the start and the text of that group of each
match, so a rule may require words before its value and replace only the value.

New `SECRET` rules, each with score 1.0. Every prefix rule starts where no letter or digit
precedes:
- `(?:(?:sk|rk)_(?:org_)?(?:live|test)|whsec)_[A-Za-z0-9]{20,}`;
- `AIza[A-Za-z0-9_-]{35,}`;
- `hf_(?:oauth_)?[A-Za-z0-9]{20,}`;
- one of the 14 GitLab prefixes, `-`, `[A-Za-z0-9_-]{20,}`, then `(?:\.[A-Za-z0-9_-]+)*`;
- `(?<=_gitlab_session=)[A-Za-z0-9]{16,}`;
- `(?i:bearer)[ \t]+` and, as group 1, `[A-Za-z0-9._~+/-]*[A-Za-z0-9_~+/-]=*`, accepted when
  the group has at least 16 characters (`_BEARER_MIN`);
- `(?i:basic)[ \t]+` and, as group 1, `[A-Za-z0-9+/]+={0,2}` not followed by another of those
  characters, accepted when `_basic_credentials(group)` holds.

`_basic_credentials(token) -> bool`: the token, padded with `=` to a multiple of four, decodes
with `base64.b64decode(..., validate=True)` and then as UTF-8, and the text holds `:` and is
printable. Any decoding error is `False`.

`_scan_url_passwords(text) -> Iterator[tuple[int, int]]`, run when `SECRET` is enabled:
- `_URL_USER` finds a scheme (a letter, then letters, digits, `+`, `.` or `-`, not preceded by
  one of them), `://`, a user without whitespace, `:`, `/`, `?`, `#`, `@`, quotes or angle
  brackets (possibly empty), and a colon.
- The run that holds the URL ends at the first whitespace, quote or angle bracket after the
  colon. Its end and its last `@` are found once per run.
- When the last `@` lies after the colon and the text between them does not start with digits
  followed by `/`, `?` or `#`, that text is the password. The search goes on after the `@`.
  Otherwise it goes on after the colon.

In `_detect`, when `SECRET` is enabled, an `EMAIL` span is dropped when the first `@` inside it
is the end of a password found by `_scan_url_passwords`. The passwords are added as `SECRET`
spans with the PEM keys.

### Leak probe (`tools/leak_probe.py`)

Candidate `common-credentials`, places as default (text and object places), keys `note` and
`Authorization`. Its forms (secret-shaped values built at run time):
- `stripe-secret-live`, `stripe-secret-test`, `stripe-restricted`: `sk_live_`, `sk_test_` and
  `rk_live_` with `51H` and `Ab1x` six times;
- `stripe-webhook`: `whsec_` and `Ab1x` eight times;
- `google`: `AIzaSy`, `Ab1x` eight times and `_`;
- `hugging-face`: `hf_` and 34 letters;
- `gitlab-personal`, `gitlab-deploy`: `glpat-` and `gldt-` with `Ab1x` five times;
- `url-localhost`, `url-service`, `url-no-user`, `url-hash`, `url-ampersand`, `url-http`: URL
  passwords with a host `localhost` or `db`, no user, and a `#` or `&` inside;
- `bearer-header`, `bearer-curl`, `bearer-value`: `Bearer` and its token in a header line, a
  `curl -H` and alone;
- `basic-header`, `basic-json`: `Basic` and the base64 of `deploy:<password>` in a header line
  and in a JSON text.

Its controls are an `sk-` token, a URL password before `db.example.com`, and one written with
`%40`. Expected: 228 of 228 leaked on `main`, 0 after.

### Architecture (`docs/architecture.md`)

- §3.2, after the paragraphs on what the rules read: the password of a URL is scanned to the
  run's last `@`. Its `@` is no email's, so the email it forms with the host is dropped when
  `SECRET` is enabled.
- §10: a row "A URL's password is a secret up to the last `@` of its run, and the email it
  forms with the host is dropped (slice 42)" against "a URL parser's userinfo, or the email
  rule alone". Reason: a password with `#` or `/` written unescaped would be cut, and the
  email rule misses hosts without a dot and takes the host with the password.

### Threat model (`docs/threat-model.md`)

Residual risk 1 gains, for secrets, what is still sent as written:
- a password or a key under a key that names it (`Password=…;`, `DB_PASSWORD=…`,
  `"password": "…"`, `Authorization: Token …`);
- `Bearer` credentials shorter than 16 characters;
- a GitLab personal access token with a custom prefix;
- the keys of providers without a known prefix.

### Documentation

- `docs/usage.md` §6.1: the `SECRET` description lists the new prefixes, URL passwords, and the
  credentials of `Bearer` and `Basic`. A bullet under the rule notes explains:
  - what is replaced and what stays (user, host, scheme word);
  - the last `@` and the port;
  - the 16-character minimum and the base64 check.
- `docs/plan/backlog.md` §9: "Cut into slice 42" with the numbers above. Still open: passwords
  under a key (128 of 128), `Authorization: Token`, `Bearer` under 16 characters, npm, PyPI,
  SendGrid and other prefixes.
- `CHANGELOG.md` under `## [Unreleased]`:
  - `### Fixed`: a URL's password reached the provider when the host had no dot or the
    password held `#`, `&` or `!`, and with a dotted host it was replaced together with the
    host.
  - `### Added`: Stripe, Google, Hugging Face and GitLab keys and `Bearer` and `Basic`
    credentials are replaced as `SECRET`.

## Tests

Synthetic values only. Secret-shaped values are assembled at run time (plan README,
"Secrets").

### Changed by this slice

None. With the prototype every existing test passed unchanged. No existing test sends a URL
password with `SECRET` and `EMAIL` both enabled and expects the email.

### New tests

`tests/detectors/test_rules.py`

- `SECRETS` gains `sk_live_`, `sk_test_`, `rk_live_`, `rk_test_`, `sk_org_live_` and `whsec_`
  keys, a Google key, `hf_` and `hf_oauth_` tokens, and `glpat-` and `gldt-` tokens. The valid
  vector tests then check each in a sentence and among the pieces of the rule properties.
- `test_every_gitlab_token_prefix_is_a_secret`, parametrised over the 14 prefixes.
- `test_routable_gitlab_token_keeps_its_dots_but_not_one_that_ends_a_sentence`.
- `test_gitlab_session_cookie_gives_its_value`.
- `test_key_glued_to_more_letters_is_taken_whole`: Google and Stripe.
- `test_short_publishable_or_embedded_keys_are_not_secrets`, parametrised: each prefix with one
  character too few, `pk_live_` and `pk_test_` keys, a prefix inside a word (`desk_live_…`,
  `xhf_…`, `myglpat-…`).
- `test_bearer_credentials_are_a_secret_without_the_scheme`, parametrised: a header line, lower
  and upper case, a tab, `curl -H '…'`, a JSON text, the bare value, a final `.`, padding `==`.
- `test_bearer_credentials_shorter_than_16_characters_are_not_a_secret`: RFC 6750's example
  token, `Bearer authentication`, `bearer bonds`.
- `test_basic_credentials_are_a_secret_without_the_scheme`: RFC 7617's example (built with
  `base64`), without padding, lower case, then a final `.`.
- `test_basic_word_without_credentials_is_not_a_secret`, parametrised:
  `Basic authentication`, `Basic internationalization`, a token that decodes without a colon,
  one that decodes to two control characters and a colon, one that decodes to a tab and a
  colon. `test_basic_credentials_are_a_secret_without_the_scheme` also takes a Latin-1 and a
  Windows-1252 token.
- `test_a_scheme_written_twice_still_gives_its_credentials`: `Bearer Bearer` and `Basic Basic`.
- `test_url_password_is_a_secret_up_to_the_last_at`, parametrised: `localhost`, a service
  name, an IPv4 address, no user, `mongodb+srv`, `https`, a `#`, a `&`, a `/`, an `@` and a
  `%40` inside it. The surface is the password.
- `test_url_password_and_its_host_are_not_an_email`, and
  `test_url_password_is_still_an_email_with_its_host_when_secrets_are_off`.
- `test_port_and_path_are_not_a_password`, parametrised: `http://localhost:3000/@alice`,
  `http://example.com:8080/users/@bob`, `https://host:443?x=@y`, `https://host:8080#@frag`.
- `test_url_without_a_password_has_no_secret`, parametrised: `https://user@host`,
  `https://host/a:b@c`, `mailto:ana@example.org`, `redis://:@host`, `a://b:` with no `@`.
- `test_url_password_ends_at_a_space_a_quote_or_an_angle_bracket`.
- `test_url_password_runs_to_the_last_at_of_its_run_and_keeps_the_address_there`:
  `https://u:pw@host/?to=ana@example.org` gives `pw@host/?to=ana`, and the email
  `ana@example.org` is still reported.
- `test_an_address_after_a_url_password_that_may_run_past_the_host_is_kept`, parametrised:
  a password with an `@`, a template port, a word port, an IPv6 host, a fragment.
- `test_adversarial_input_is_scanned_in_linear_time` gains the inputs of "Timing".
- Property `test_url_password_of_any_characters_is_one_secret`: any non-empty password without
  whitespace, quotes or angle brackets, and not a port and a path, in
  `scheme://user:<password>@host[:port]/path`, gives exactly that `SECRET`.
- Property `test_basic_credentials_of_any_user_and_password_are_one_secret`: any user without a
  colon and any password, both printable, encoded in base64 after `Authorization: Basic `,
  give exactly the token.
- Property `test_bearer_credentials_of_any_b64token_are_one_secret`: any `b64token` of at least
  16 characters that does not end in `.`.
- Property `test_provider_key_with_any_body_is_one_secret`: each prefix and any body of its
  alphabet at its minimum length or more.

`tests/proxy/test_app_credentials.py` (new): ten of the probe candidate's forms go once as a
tool result and once pasted into the user message, on both routes, with and without (`ml`) the
ML layer. The upstream body holds no
fragment of the value. The scheme word and the user still reach it, and the host unless the
password holds a `#` (`url-hash`). The answer, which
echoes the placeholders, gives the value back to the client. Three more forms put an address
after a URL password: after a path, plainly and percent-escaped. Two tests pin decision 5:
`test_a_url_password_that_is_a_word_is_replaced_wherever_the_word_is` and
`test_a_url_password_named_by_a_schema_property_fails_the_leak_audit`.

**Mutation** (`tools/mutants.py`):
- `group` ignored by `_scan`;
- `_BEARER_MIN` 15 and 17;
- the colon check and the printable check of `_basic_credentials` removed;
- `rfind` for `find` in `_scan_url_passwords`;
- the port check removed;
- `last_at > start` for `>=`;
- the run end without quotes;
- the dropped email kept;
- the email dropped with secrets off;
- `(?:org_)?` and `hf_oauth_` removed;
- the GitLab dot pieces removed;
- `{35,}` for `{35}`;
- after the security review: the delimiter check of the dropped email removed or reduced to
  `@`, `_scan` resuming after the group's start again, the Windows-1252 reading removed, and
  `_credentials_text`'s colon and printable checks removed.

## Acceptance checklist

- [ ] `leak_probe.py common-credentials` gives 228 of 228 on `main` and 0 of 228 on the branch,
      controls 0; with `--ml` 216 of 228 on `main` and 0 on the branch.
- [ ] Every other candidate's counts and the six evaluation reports are identical to `main`'s.
- [ ] Every existing test passes unchanged.
- [ ] The adversarial inputs run in linear time.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, threat model, usage, backlog, plan README, README and CHANGELOG are updated
      in the same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- Passwords and keys under a key that names them (decision 4), `Authorization: Token`, and an
  OAuth answer's `access_token`.
- npm, PyPI, SendGrid and other providers' prefixes, and keys without a prefix.
- Replacing a URL's user.
- The ML layer.
