# Slice 43: a password, a key or a token under a name that names it

## Goal

The rules find a secret by the name it is written under, where nothing in the value itself says
it is one:
- after the name of its field in a text: a connection string (`Password=…;`, `Pwd=…;`), an
  environment file (`DB_PASSWORD=…`), YAML (`password: …`), INI (`password = …`), a JSON text
  (`"password": "…"`), a header (`X-API-Key: …`, `Authorization: Token …`), a query
  (`?api_key=…`), a command (`--password=…`), code (`password="…"`), XML
  (`<password>…</password>`), an OAuth answer (`"access_token": "…"`);
- as the value of an object key that names it, in tool-call arguments, tool inputs, input
  examples and metadata (`{"password": "…"}`, `{"client_secret": "…"}`, `{"apiKey": "…"}`).

Each is replaced as a `SECRET`. The name stays, so the model still sees which field it is. After
an `Authorization` name only the credentials are replaced, and the scheme word stays.

Before this slice the `SECRET` rules found only values with a known prefix or shape, URL
passwords and `Bearer` and `Basic` credentials (slice 42). Every value of the reproduction below
reached the provider: 120 of 120 requests with the value in a text and 714 of 714 with it under a
key, on `main` (slice 42). Backlog §9 recorded the gap at slice 42 (decision 4 there).

## Depends on

Slice 42 (merged). No pull request is open.

## Decisions taken with the maintainer before implementation (2026-12-11)

1. **The names.** The words of a name are split at punctuation and where the case changes, as
   slice 35 splits a key, lower-cased and joined. A name names a secret when they:
   - end in `password`, `passwd`, `passphrase` or `secret`;
   - end in `key` after `api`, `access`, `secret`, `private`, `signing`, `encryption` or
     `master`;
   - are `token`, or end in `token` after `access`, `refresh`, `auth`, `api`, `bearer`,
     `session`, `id`, `oauth`, `bot` or `user`;
   - are `pwd`;
   - end in `authorization`, where only the credentials after the scheme word are the secret.

   A name written in capitals that ends in `_TOKEN` names one too (`GITHUB_TOKEN`, `NPM_TOKEN`,
   `VAULT_TOKEN`). So `DB_PASSWORD`, `adminPassword`, `client_secret`, `x-api-key`,
   `AWS_SECRET_ACCESS_KEY`, `access_token`, `refreshToken`, `SLACK_BOT_TOKEN` and
   `Proxy-Authorization` name a secret; `max_tokens`, `unk_token`, `NextToken`, `public_key`
   and `password_hint` do not.

   Rejected: Spanish names (`contraseña`; `clave` is also "palabra clave" and "clave primaria");
   any `*_key`, `pass`, `auth` and `credentials`, which added 59 spans in third-party code
   (`key = "…"`, `CONFIGFILE_KEY = '…'`); and any name that ends in `token`. That was decided
   first and reopened after the measure on the full corpus: it took 137 spans in third-party code
   against 36, nearly all the special tokens of tokenizers (`unk_token="[UNK]"`,
   `pad_token="[PAD]"`), which would also be replaced wherever they appear in a conversation
   about a model.
2. **An unquoted value in a text counts when it holds a digit or a symbol.** A value between
   quotes, between the braces of an ODBC value or inside an XML element counts as written. An
   unquoted value of letters, `_`, `-` and `.` only, a number, or a name that is called or
   indexed reads as code, data or prose and is skipped: `token: str`,
   `password: The password to use`, `token = self.get_token()`, `password=password`,
   `'token': 3291`. In third-party code (measured without the `ml` extra) that took the spans
   from 354 to 21. Rejected: every value, which also finds `DB_PASSWORD=postgres` but would
   replace `str`, `bytes` and `The` wherever they appear in the request; and letters-only values
   in environment lines and connection strings only.
3. **A value that names a secret, or repeats its name, is not one.** `{"password": "password"}`,
   `secret: secret`, `"token": "TOKEN"` stay as written. Otherwise a tool whose schema has a
   property `password` would fail the leak audit (`500 leak_audit_failed`) whenever a call sent
   the word as the value, because the property name is forwarded as written. Any other word is a
   secret and is replaced wherever it appears, as slice 42's decision 5 does for URL passwords
   (`{"password": "admin"}` replaces every `admin` of the request). Rejected: every value;
   skipping the common words of `common_words.py` too.
4. **Two existing expectations change.** `token=abc123` in a URL query is a secret, and so are
   `Bearer` credentials shorter than 16 characters after an `Authorization` name: the name gives
   the context that `Bearer` alone lacks (slice 42 required 16 characters to keep `bearer bonds`
   out). This closes backlog §9's "`Bearer` credentials shorter than 16 characters" where the
   header name is written. `Bearer` alone keeps slice 42's minimum.

## Decisions made while writing this spec

These follow from the decisions above or from the existing contracts. They are binding.

- **The words of a name** are the matches of `_KEY_WORD`, the expression `names_ssn` uses. A name
  may start with `_` (`_password = "…"`, changed after the security review). The
  endings are checked on the joined words, so `apikey`, `APIKey`, `secretAccessKey`,
  `dbpassword` and `X-Auth-Token` name a secret. `pwd` and `token` must be the whole name:
  `OLDPWD`, `cwd` and `page_token` are not.
- **A path under `pwd` is not a secret.** The shell's `PWD` holds the working directory, which an
  environment dump shows (`PWD=/home/app`). A value under `pwd` that starts with `/` or `~`, or
  with a drive letter and `:\`, is a path. ODBC's `Pwd=` keeps every other value.
- **A field in a text** is a name (a letter, then letters, digits, `_`, `.` or `-`), not preceded
  by one of those characters, with up to two `-` before it for a command option. Then optionally
  the quote that closes a quoted name, optional spaces or tabs, `=` or `:`, and optional spaces
  or tabs. Then the value:
  - between `"` or `'`, on one line. A backslash escapes the next character (JSON, shells), and
    the quote written twice stands for itself (ADO.NET). A quote that is not closed on its line
    is read as unquoted after it (changed while implementing, below).
  - between `{` and the next `}`, when the braces hold no line break and the `}` is followed by
    `;`, a line break or the end of the text (an ODBC value); or, in code, by anything but a
    letter, a digit or `_` (a quote, a space, a backtick, `.`, `,`, `)`), when the braces hold no
    format field (`{name!r}`, `{name:>10}`), no whitespace, bracket or parenthesis, and a value
    that would count unquoted (decision 7 and the second security review). Format fields
    (`{token_name}`) and dictionaries (`token = {"a": …}`) are not. For each closing brace, only
    the value of the field that finds it and that of the last opening brace before it are read.
    A brace with no `}` after it is read as unquoted after it.
  - otherwise unquoted: up to the first whitespace, `;`, `&`, `,`, quote, angle bracket, backtick,
    bracket, brace or parenthesis, less any `.`, `,`, `:` or `;` that ends it (decision 2 says
    when it counts). A `!` or `?` at the end stays part of the value.
  An XML element `<name>value</name>` whose name names a secret gives its value, trimmed (changed
  after the security review: a value on its own line was missed). Ruby's `=>`,
  Go's `:=` and a value after a space (`--password value`, `the password is …`) are not read.
- **After an `Authorization` name**, a scheme word followed by spaces or tabs at the start of the
  value is skipped. When nothing follows it, the first word is the credential
  (`Authorization: <credential> ` with a trailing space, changed after the security review), and
  a first word that holds a digit is a credential too, unless it is `SCRAM-SHA-1`,
  `SCRAM-SHA-256` or `AWS4-HMAC-SHA256` (decision 9). A value that is a scheme word alone
  (`"Authorization": "Bearer"`) is not a secret, and neither is a placeholder after a scheme word
  (`Bearer <token>`).
- **What is not a secret**, in a text and under a key:
  - an empty value; whitespace around a value is trimmed;
  - a placeholder: one character repeated, case counting (`****`, `xxxx`, but not `AaAa`), `<…>`
    pieces (`<user>:<password>`),
    a value on one line with `…`, `***` or `...` in it (`hf_...`, `sk-…`), `${…}`, `{{…}}`,
    `$NAME`, `$1`,
    `$@` and the other special parameters, `$(…)`, `%NAME%`, `{name}`, `%(name)s`, and, in any
    case, `null`, `none`, `nil`, `true`, `false`, `undefined` and `redacted`;
  - a value that is itself the name of a secret: one whose joined words are exactly such a name
    (`password`, `api key`, `access_token`), or a name of a secret written as a name, in words
    of letters joined by `_`, `-` or spaces (`my-secret`) or in capitals and digits joined by `_`
    (`GITHUB_TOKEN`, `S3_SECRET`); and a value equal to its name, case aside (decisions 3, 6, 10
    and 11). One word in any case that only ends in such a name (`mysecretpassword`,
    `ADMINPASSWORD`), and words with digits otherwise (`Summer2024-Secret`), are passwords;
  - a path under `pwd`.

  Under a key, the whole value counts otherwise, letters only and numbers included: a JSON value
  is data, not code.
- **The keys are those of slice 35.** `RuleDetector.detect_keyed(text, key)` adds the value's
  secret to what it reports. No dialect, engine or proxy change: the dialects already report the
  key of every value inside an object (`Slot.key`), and the engine already calls `detect_keyed`.
- **The scan is linear.** It goes on after each value it reports and after each unquoted run, so
  each character is in one run. It finds a closing brace once for all the values before it, and
  stops looking for one when none is left.
- **A value two rules report is reported once.** `Authorization: Bearer …` gives the same span
  through the `Bearer` rule and through the name, and `GITHUB_TOKEN=ghp_…` through the prefix and
  the name. Identical spans are reported once, and the order stays `(start, end)` as today.
- **The ML layer is unchanged.**

## Decisions taken with the maintainer after the security review (2026-12-12)

5. **The values a secret covers stay entities.** A value found by its name or its key is a secret
   whole, so it wins over a name or an address inside it (`{"secret": "Ana Ruiz has the vault
   code"}`, `{"secret": "reset for ana@example.org"}`), and on the first implementation that span
   was dropped. On `main` it was an entity, propagated into a key the ML layer does not read
   (`{"Ana Ruiz": true}`) and audited. Now the engine records, after the resolution, the spans a
   secret covers that their own resolution would accept as entities without an occurrence, as
   slices 37 and 38 do for absorbed spans. Rejected: accepting and documenting the gap.
6. **Decision 3 skips only the exact name of a secret.** The first implementation skipped any value
   whose words ended in one (`supersecret`, `mysecretpassword`, `TopSecret`, `adminpassword` were
   sent). Now the joined words must be exactly a name of `_SECRET_NAMES` or `_SECRET_ENDINGS`
   (`password`, `secret`, `api key`, `access_token`), or the value repeats its own name.
7. **Braces in code.** A connection string written in code ends its braced value with a quote
   (`"…;PWD={Zq7v;Px3L}"`), and a value followed by a space, `,` or `)` was sent whole. Such a
   value now counts when the braces hold no format field, whitespace, bracket or parenthesis and
   the value would count unquoted. Rejected: documenting it as still sent.
8. **A secret equal to a word the request forwards fails the audit, documented.** A secret value
   equal to a role or a type the request forwards unchanged (`{"password": "user"}` with
   `"role": "user"`, `{"token": "text"}` with `"type": "text"`) fails with
   `500 leak_audit_failed`, and so does every later turn that sends the tool call again. As slice
   42's decision 5, this fails closed and is documented in usage and the CHANGELOG. Rejected:
   skipping the words of the protocol.

## Found by the security review (2026-12-12, synthetic data)

First round, on `bb364dd`: no blocker. Fixed, besides decisions 5 to 7:
- **Quadratic time on a value with a line break.** The placeholder branch `.*(?:…|\*\*\*|\.\.\.).*`
  backtracked over a value holding a line break: `"." * 20_000 + "\nx"` under `password` took
  0.55 s and grew with the square of the length (a 10 MiB body would hold the gateway for
  hours). Elided values are now found with a substring search, and a backslash no longer lets a
  quoted value cross a line break. 200,000 characters take 0.2 s.
- **An operator before a name.** `_CODE_LIKE` also skipped a name after `+`, `!`, `~`, `*` or `&`
  (`DB_PASSWORD=!Tangerineharbor` was sent), which decision 2 does not say. It now skips letters,
  `_`, `-` and `.` only, and numbers, as decision 2 says; `-index` is still skipped.
- **An XML value with spaces or on its own line** (`<password>\n  …\n</password>`) was missed.
- **A credential without a scheme followed by a space** (`Authorization: <credential> `, a table
  cell, `{"Authorization": "<credential> "}`) was read as the scheme word.
- **Names that start with `_`** were not read in a text.

Documented, not changed (nits): the part of an unquoted value after a `&`, `,`, quote or bracket,
and a value right before a `(`, are sent; `password1`, `API_KEY_2`, `secret_key_base`,
`MYSQL_PWD` and plural keys are not names of decision 1; `$NAME` under a key is a placeholder.

## Decisions taken with the maintainer after the second security review (2026-12-12)

9. **A first word with a digit after `Authorization` is a credential too.** A credential written
   without a scheme and followed by another word was read as the scheme word
   (`Authorization: Zq7vPx3Lm9Kd user=app`, `{"Authorization": "Zq7vPx3Lm9Kd expired"}`). Now a
   first word that holds a digit is reported, unless it is a scheme that holds one
   (`SCRAM-SHA-1`, `SCRAM-SHA-256`, `AWS4-HMAC-SHA256`). Schemes of letters only (`Bearer`,
   `Token`, `ApiKey`) stay visible. Rejected: documenting it as still sent.
10. **A name of a secret written as a name is not a secret.** Decision 6 added 23 spans in
    third-party code, documentation placeholders and names used as values
    (`secret="my-secret"`, `api_key="your-replicate-api-key"`, `ENV_GITHUB_TOKEN = "GITHUB_TOKEN"`),
    and `GITHUB_TOKEN` as a value would have been replaced wherever the request names the
    variable. Now a value whose words, joined by `_`, `-` or spaces or written in capitals, name
    a secret is a name and is skipped; one word in lower or mixed case (`mysecretpassword`,
    `supersecret`, `TopSecret`) is still a password. Third-party code is back to the 35 spans of
    the prototype. Rejected: keeping exact names only.

## Found by the second security review (2026-12-12, synthetic data)

On `a3871a8`: one blocker, fixed.
- **Two secrets that cut each other.** `password=postgres://app:Zq7v;Px3L@db/app`: the value found
  by its name ends at `;` (`postgres://app:Zq7v`), the URL password runs past it (`Zq7v;Px3L`),
  and the resolution kept the longer, so `;Px3L` was sent; `main` replaced the URL password. The
  engine now merges overlapping `SECRET` spans of the rules into one before the resolution, as it
  merges numbers: `password=[SECRET_1]@db/app`.
- **Braces still quadratic** (present since `bb364dd`). After a braced value was rejected, every
  later field inside the same braces read up to the shared `}` again
  (`"password={" * 100_000 + "***}"`, `"pwd={/" * 100_000 + "}"`, `'token={x:' * 100_000 + '}"'`).
  For each closing brace, only the value of the field that finds it and that of the last opening
  brace before it are read now: 1 million characters take 0.4 s, four times that 1.6 s.
- **Braces followed by a backtick or a dot** (`` `…;Pwd={…}` ``, Markdown inline code, or the end of
  a sentence) gave nothing: in code, anything but a letter, a digit or `_` may now follow `}`.
- **Decision 9**, above.
- **Nits fixed**: a placeholder after a scheme word (`"Bearer <token>"`, `"Bearer ${TOKEN}"`) was
  replaced whole by the fallback of decision C5, and an ellipsis anywhere in a value on several
  lines (`"<password>\nrotate soon..."`) made it a placeholder; an elided value is now one on one
  line.
- **Nits documented**: an f-string field whose variable holds a digit (`f"token={tok1}"`) is
  read as a password; a span of the ML layer that a secret of a text cuts at its end, rather
  than covers, is still dropped (backlog §9).

## Decision taken with the maintainer after the third security review (2026-12-12)

11. **Decision 10 holds only for names written as names.** It also skipped real passwords
    (`Summer2024-Secret`, `Acme_2024_Password`, `ADMINPASSWORD`, and keyed prose such as
    `keep the vault code 4821 secret`). Now a value is a name only in words of letters joined by
    `_`, `-` or spaces, or in capitals and digits joined by `_` (`GITHUB_TOKEN`, `S3_SECRET`);
    one word in any case, and words with digits otherwise, are passwords. The 23 placeholders
    of third-party code are still skipped. Rejected: keeping decision 10 and documenting it.

## Found by the third security review (2026-12-12, synthetic data)

On `e7f0925`: one blocker, fixed. The merge of overlapping secrets replaced
`password=postgres://app:Zq7v;Px3L@db/app` whole, but `_inside_secrets` resolved the parts
against each other, so the URL password `Zq7v;Px3L` stopped being an entity: a second text
`psql also rejects Zq7v;Px3L` was sent as written, where `main` replaced it. Every secret of the
rules that a merge took in now stays an entity, even where they overlap. Documented, not changed
(nits): a first word with a digit in prose after `Authorization` (`OAuth2 with PKCE`) and a
variable in braces before `;` (`f"PWD={db_pass};"`) are replaced, which replaces too much and
sends nothing; a braced value between the first and the last of one closing brace is not read
when both are rejected (backlog §9).

## Fourth security review (2026-12-12)

On `923f083`: no blocker, no concern. Three documentation nits, fixed: the brace rule's place in
architecture §3.2, the forms decision 11 still reads as names (`violet harbor secret`,
`ACME_2024_PASSWORD`) in the threat model and the backlog, and the hidden-field case of the
shared-brace rule in the backlog.

## Found by the stress run and the mutation check (2026-12-12)

- **verify.py at 20,000 examples** (on `bb364dd`): the one-character-repeated placeholder ignored
  case, so `Öö` or `AaAaAaAa` under `password` was sent; the check now counts case. The quoted
  property drew `֊־`, two Unicode hyphens the rules read as `--`, a placeholder: the generator
  now reads hyphens as the rules do.
- **Mutation** (on `bb364dd`): 58 of 62 killed. `oauthtoken` was equivalent (`authtoken` covers
  it) and is removed. The operator prefix survived and is gone (above). Two tests were added:
  a field inside a quoted secret is not reported apart, and a field inside a skipped unquoted run
  is not read, with an adversarial input for the latter.
- **Mutation** (on `a3871a8`): 25 of 32 killed. Tests were added for the backslash before a line
  break, for `'`, a tab and `,` after a brace in code, and for two overlapping values inside a
  secret, of which only the one their resolution accepts stays an entity. The index alternative
  of `_FORMAT_FIELD` was equivalent (`_BRACED_CODE` rejects brackets) and is removed. The `kept`
  filter of `_inside_secrets` is equivalent today (the spans earlier passes kept are not in the
  list it reads) and stays as a guard.
- **Mutation** (on `e7f0925`): 14 of 20 killed. Tests were added for `_` after a brace in code,
  a first word without a digit before a credential (`Digest-Auth`), one word of letters, `-` and
  `_` with a trailing space, and a larger shared-brace input for the timing test. The priority
  check of `_rule_secret` is equivalent in the pipeline: a secret of another layer that overlaps
  one of the rules is already absorbed by slice 37's pass. The `isupper` check went with
  decision 11.
- **Mutation by hand** (on `923f083`, `tools/mutants.py` in a scratch worktree): 5 of 6 killed;
  the space in `_SEPARATED_NAME` survived and got the case `a secret`.

## Found while specifying (2026-12-11, synthetic data)

**Leak probe.** Two new candidates (see "Specification"):

| Candidate | `main`, rules | `main`, `--ml` | prototype (`proto-43`), rules |
|---|---|---|---|
| `secret-named-in-text` (15 forms in the 8 text and object places) | 120 of 120 | 120 of 120 | 0 of 120 |
| `secret-under-a-key` (6 values, 17 keys, 2 shapes, 4 object places) | 714 of 714 | 357 of 714 | 0 of 714 |

No control leaked (0 of 16 and 0 of 119) on either tree. The other candidates' counts are as on
`main` (`common-credentials` 0 of 228).

**Through the gateway.** A tool `login` had properties `user` and `password` in its schema. The
tool-call arguments were `{"user": "app", "password": <value>}`, and the user message named
`admin`, `postgres` and `secret`. Without decision 3, the value `password` gave
`500 leak_audit_failed`, and `admin`, `postgres` and `secret` were replaced in the user message
too. With it, `password` and `secret` are sent as written, and `admin` and `postgres` are
replaced everywhere.

**False positives.** Slice 42's recipe: the rule detector with `SECRET` and `EMAIL` read every
`.py`, `.md`, `.rst`, `.txt`, `.pyi`, `.json`, `.yaml`, `.yml`, `.toml` and `.cfg` file under
`docs`, `src`, `tests`, `tools` and `.venv/lib`, with the `ml` extra installed. That is 13,231
files and about 229 million characters. `SECRET` spans went from 54 to 122. Of the 68 new ones, 33
are in this repository's docs, tests and tools. The other 35 are in third-party code:
- 12 example credentials in documentation (`password='password1'`, `token="my_token"`);
- 13 Pygments style dictionaries (`Token: '#ffffff'`, the name `Token` alone);
- 8 class constants of one `transformers` model (`IMAGE_TOKEN = "]<]image[>["`);
- 1 option's help text (`"--token": "Use a User Access Token…"`);
- 1 ABNF grammar (`token = 1*tchar`).

`EMAIL` spans stayed at 7,256, none lost.

How the decisions were measured, on third-party code. Decisions 1 and 2 were measured first
without the `ml` extra (3,832 files, 59 million characters): every unquoted value gave 354 spans,
the filter of decision 2 gave 21, and adding any `*_key`, `pass`, `auth` and `credentials` gave
59 more. The `token` names were measured on the full corpus: any name ending in `token` gave 137
spans, the explicit list 28, the list and the capitals rule 36, and no `token` name 5. The six
evaluation corpora hold none of the names, so their reports cannot change.

**Timing.** The prototype's whole rule detector, on about 100,000 characters of each adversarial
input, each repeated: `password=`, `password="`, `"password": "`, `password={`, `password={a}b`,
`token=x(`, `password='''`, `Authorization: Token ` and `<password>a` took 26 to 46 ms.
`token: a1 `, which gives 10,000 secrets, took 120 ms. Ten times the input took ten times as long
in every case (`password="`: 46 ms and 419 ms). The first prototype was quadratic on `password=`
repeated (2.5 s on 90,000 characters) and on `password={` repeated, because it looked for the end
of each value from each name again.

**Existing tests.** With the prototype, 6,906 of 6,908 tests pass. The 2 that fail are those of
decision 4. The property tests of `tests/detectors/test_rules.py`, `tests/test_engine.py`,
`tests/test_escapes.py` and `tests/dialects` at 2,000 examples found one more: slice 35's
`test_detect_keyed_holds_every_span_of_detect_and_no_more_under_other_keys`, with the key
`SIGNINGKEY` (see "Changed by this slice").

## External facts verified (2026-12-11)

- ADO.NET (`SqlConnection.ConnectionString`, Microsoft Learn, updated 2026-11-03): keywords are
  case-insensitive. The password keyword is `Password` or `PWD`. A value holding `;`, `'` or `"`
  is enclosed in double quotes, or in single quotes, and the enclosing quote is written twice
  inside the value.
- ODBC (`SQLDriverConnect`, Microsoft Learn, updated 2026-08-24): `PWD` is the password. A value
  holding `;` or other special characters is enclosed in braces, and keywords are
  case-insensitive.

## Decisions made while implementing

None changes a decision taken with the maintainer. Recorded for the pull request:

- **A quote or a brace that is never closed is read as unquoted after it.** The spec first said
  it gave no value. A text cut short (a truncated log line or tool output,
  `password="Zq7vPx3Lm9Kd`) would then send the value. Read unquoted, it is found when it holds a
  digit or a symbol, and `password = """` still gives nothing.
- **The secret under a key is added inside `_detect`.** `detect_keyed` passes the key to the
  private detection, so the value goes through the same deduplication and, with `URL` enabled,
  the same filtering of spans inside a URL as every other span.
- **No cache for the end of an unquoted run.** The prototype kept the end of the last run.
  Coverage showed it was never reused, because the search already goes on after each run.
- **A `!` or a `?` at the end stays in an unquoted value.** Only `.`, `,`, `:` and `;` end a
  sentence there, so `DB_PASSWORD=s3cr3t!` keeps its `!`.
- **More tests than listed.**
  - `test_a_value_that_names_a_secret_is_not_one_under_a_key`,
    `test_an_authorization_key_gives_the_credentials_without_the_scheme` and
    `test_secrets_under_a_key_are_not_reported_when_secrets_are_disabled`;
  - XML forms in the placeholder and "names a secret" tests;
  - `test_an_empty_or_unclosed_value_gives_nothing`, in place of
    `test_an_unclosed_quote_or_brace_gives_no_value`: `password="` alone gives nothing, and
    `password="Zq7v…` gives the value (above).
- **Tests added after the security review**: the engine tests
  `test_a_name_inside_a_value_under_a_secret_key_is_still_replaced_in_a_key`,
  `test_an_address_inside_a_value_under_a_secret_key_is_audited` and
  `test_a_value_with_the_bounds_of_the_secret_is_one_entity` (decision 5);
  `test_a_value_ending_in_a_secret_word_is_a_secret_under_a_key` (decision 6);
  `test_one_character_repeated_in_mixed_case_is_a_secret_under_a_key`;
  `test_a_long_value_with_a_line_break_is_scanned_in_linear_time`; and new cases in the text,
  Authorization, code-like and brace tests.
- **The gateway test sends nine of the text forms and four keyed values**, those whose syntax
  differs, rather than every form of the probe, which runs them all.

## Dependencies to add

None.

## Files

- `src/aliasgate/detectors/rules.py`: `names_secret`, the text scan, `detect_keyed`, the
  identical spans.
- `src/aliasgate/engine.py`: the spans a secret covers stay entities (decision 5), and overlapping
  secrets of the rules become one (second security review).
- `tools/leak_probe.py`: candidates `secret-named-in-text` and `secret-under-a-key`,
  `SECRET_KEYS`.
- `tests/detectors/test_rules.py`, `tests/test_engine.py`, `tests/proxy/test_app_named_secrets.py`
  (new).
- `docs/usage.md` (§6.1), `docs/architecture.md` (§3.2, §10), `docs/threat-model.md` (residual
  risk 1), `docs/plan/backlog.md` (§9), `docs/plan/README.md`, `README.md`, `CHANGELOG.md`.

## Specification

### Rules (`detectors/rules.py`)

`names_secret(key: str) -> bool`, next to `names_ssn`, as decision 1 and "The words of a name"
say.

`_scan_named_secrets(text) -> Iterator[tuple[int, int]]` yields the value of every field of the
text whose name names a secret, and of every XML element so named, as "A field in a text", "After
an `Authorization` name" and "What is not a secret" say. `_detect` runs it when `SECRET` is
enabled, and adds its spans as `SECRET` spans with score 1.0, with the PEM keys and the URL
passwords.

`RuleDetector.detect_keyed(text, key)` returns what it returns today, plus the whole text,
trimmed, as a `SECRET` when `SECRET` is enabled, `names_secret(key)` holds and the value is a
secret. After a key that names an `authorization`, the value is taken without a leading scheme
word.

`_detect` reports identical spans once, keeping the `(start, end)` order of today. The class
docstring says what a name finds.

### Leak probe (`tools/leak_probe.py`)

Candidate `secret-named-in-text`: text and object places, key `note`. Its forms use the
synthetic password `Zq7vPx3Lm9Kd` and the 40 hexadecimal digits of `9f3c` written ten times,
both built at run time:
- `ado-net`, `ado-net-quoted`: `Server=…;Database=app;User Id=app;Password=…;`, plainly and
  between single quotes;
- `odbc`: `Driver={PostgreSQL};Server=db;Uid=app;Pwd=…;`;
- `env`, `env-quoted`: `DB_PASSWORD=…` on the second line of an environment file, and
  `export API_KEY="…"`;
- `yaml`, `ini`: `password: …` under `database:`, and `password = …` under `[db]`;
- `json-text`: `{"user": "app", "password": "…"}`;
- `authorization-token`, `api-key-header`: `Authorization: Token …` and `X-API-Key: …`;
- `oauth-answer`: `{"access_token": "…", "token_type": "Bearer", "expires_in": 3600}`;
- `query`: `GET /v1/items?page=2&api_key=…&q=x`;
- `cli`: `mysql -h db.example.com -u app --password=…`;
- `python`: `connect(host="db", user="app", password="…")`;
- `xml`: `<user>app</user><password>…</password>`.

Its controls are a URL password before `db.example.com` and `OPENAI_API_KEY=sk-…`.

Candidate `secret-under-a-key`: object places, shapes `flat` and `nested`, and the 17 keys of
`SECRET_KEYS` (`password`, `db_password`, `adminPassword`, `DB_PASSWORD`, `passwd`, `pwd`,
`api_key`, `apiKey`, `x-api-key`, `client_secret`, `secret`, `access_token`, `refresh_token`,
`token`, `auth_token`, `private_key`, `secret_access_key`). Its values are the password, a short
one (`Kd9xP2q`), a letters-only one (`tangerineharbor`), a passphrase with spaces, the
hexadecimal token and a UUID. Its control is an `sk-` token.

### Architecture (`docs/architecture.md`)

- §3.2, after the paragraph on URL passwords and `Bearer`, a paragraph on slice 43:
  - a value is a `SECRET` by the name it is written under, with the names of decision 1;
  - in a text, the fields it reads and the values that do not count (decision 2);
  - a value under a key, through `detect_keyed`;
  - what is not a secret;
  - a `Bearer` credential after an `Authorization` name has no minimum length.
- §10: a row "A value is a secret by the name of its field in a text or by its key (slice 43)",
  against "every value after a name; any `*_key` or `*token`; Spanish names; a value that names a
  secret is one too". Reason: in code, an unquoted value after `password:` or `token =` is a
  type, a docstring or a variable (354 spans in third-party code, 21 with the filter). Any
  `*_key` added 59 and any `*token` 101, the special tokens of tokenizers. A property named like
  the value would fail the audit.

### Threat model (`docs/threat-model.md`)

Residual risk 1: the "still sent as written" list loses the secrets this slice finds, and gains:
- an unquoted value of letters only (`DB_PASSWORD=postgres`), or one that is a number;
- a value after a space (`--password value`, `the password is …`), or a YAML or INI passphrase
  without quotes;
- a name outside decision 1 (Spanish names, `pass`, `auth`, `credentials`, `githubToken`);
- a value that names a secret (`password: password`);
- Ruby's `=>` and Go's `:=`;
- the values of a tool schema.

### Documentation

- `docs/usage.md` §6.1: the `SECRET` description adds a value under a name that names it. A
  bullet under the rule notes gives the names, the forms, what stays (the name, the scheme word)
  and what is not found.
- `docs/plan/backlog.md` §9: "Cut into slice 43" with the numbers above. Still open: the items
  of the threat model above, and npm, PyPI and SendGrid prefixes.
- `CHANGELOG.md` under `## [Unreleased]`:
  - `### Fixed`: a password, a key or a token reached the provider when only its name said what
    it was (examples: `Password=…;`, `DB_PASSWORD=…`, `{"client_secret": "…"}`).
  - `### Changed`: `Bearer` credentials shorter than 16 characters are replaced after an
    `Authorization` name, and a query's `token=` value is a secret.

## Tests

Synthetic values only. Secret-shaped values are assembled at run time (plan README, "Secrets").

### Changed by this slice

Approved by the maintainer on 2026-12-11 (decision 4):
- `tests/detectors/test_rules.py::test_email_inside_a_url_is_an_email_when_url_is_disabled`:
  `https://example.com/reset?user=juan.perez@example.com&token=abc123` also gives `abc123` as a
  `SECRET`.
- `tests/detectors/test_rules.py::test_bearer_credentials_shorter_than_16_characters_are_not_a_secret`:
  its case `Authorization: Bearer mF_9.B5f-4.1JqM` becomes `Bearer mF_9.B5f-4.1JqM`, still not a
  secret without the name. The header form moves to
  `test_an_authorization_name_gives_the_credentials_without_the_scheme`.

Approved by the maintainer on 2026-12-11, after the stress run:
- `tests/detectors/test_rules.py::test_detect_keyed_holds_every_span_of_detect_and_no_more_under_other_keys`:
  `detect_keyed` equals `detect` under a key that names neither an SSN nor a secret (it was: no
  SSN). Under a key that names a secret it adds the value, which is this slice's behaviour.

### New tests

`tests/detectors/test_rules.py`

- `test_names_that_name_a_secret`, parametrised: every example name of decision 1 and every key
  of the probe, in lower, upper, camel and kebab case.
- `test_names_that_name_no_secret`, parametrised: `max_tokens`, `tokens`, `tokenizer`,
  `token_type`, `unk_token`, `page_token`, `NextToken`, `password_hint`, `passwordLength`,
  `public_key`, `sort_key`, `key`, `primary_key`, `pass`, `bypass`, `auth`, `credentials`,
  `OLDPWD`, `cwd`, `contraseña`, `secretary`, `secrets_dir`, `githubToken`, `name`.
- `test_a_field_in_a_text_gives_its_value`, parametrised over each probe form and these variants:
  - the quoted and braced ones;
  - a quote written twice inside an ADO.NET value;
  - a backslash-escaped quote in a JSON text;
  - a value at the end of the text, and one before `.`;
  - a lower-case and an upper-case name, and spaces around `=` and `:`;
  - a value ending in `!`.
- `test_an_authorization_name_gives_the_credentials_without_the_scheme`: `Token`, `ApiKey`,
  `Bearer` with 15 characters (decision 4), `Proxy-Authorization`, quoted and unquoted, and a
  value without a scheme.
- `test_a_code_like_unquoted_value_is_not_a_secret`, parametrised: `token: str`,
  `password: The password to use`, `token = self.get_token()`, `token = b64encode(x)`,
  `password=password`, `password: Optional[str]`, `Token: Keyword.Type`, `token: re-exchanging`,
  `'token': 3291`, `DB_PASSWORD=postgres`, `If `token=True` and`.
- `test_braces_that_are_no_odbc_value_give_nothing`: `f"token: {token_name}."`,
  `token = {\n "a": 1}`, `password={a}b`.
- `test_a_placeholder_is_not_a_secret`, parametrised over every placeholder form, quoted,
  unquoted and under a key.
- `test_a_value_that_names_a_secret_is_not_one`: `password: password`, `{"secret": "SECRET"}`,
  `"api_key": "api key"`, `token=TOKEN`.
- `test_a_path_under_pwd_is_not_a_secret`: `PWD=/home/app`, `~/x`, `C:\x`. `Pwd=Zq7v…;` is one.
- `test_an_unclosed_quote_or_brace_gives_no_value` (changed while implementing, above).
- `test_a_value_under_a_key_that_names_a_secret_is_one`: `detect_keyed` with each value of the
  probe under `password`, `apiKey` and `client_secret`, a number, a value with spaces around it
  (trimmed), and `Authorization` with `Token …`.
- `test_a_value_under_a_key_that_names_no_secret_is_not_one`: the same values under `note`,
  `max_tokens` and `public_key`.
- `test_a_value_found_twice_is_reported_once`: `Authorization: Bearer <16 or more>`,
  `GITHUB_TOKEN=ghp_…`.
- `test_adversarial_input_is_scanned_in_linear_time` gains the inputs of "Timing".
- Property `test_a_password_of_any_characters_after_its_name_is_one_secret`: any non-empty value
  without whitespace, quotes, `;`, `&`, `,`, angle brackets, backticks, brackets, braces or
  parentheses, holding a digit or another symbol than `_`, `-` and `.`, not a placeholder and not
  ending in `.`, `,` or `:`, after `Password=` and before `;`, gives exactly that `SECRET`.
- Property `test_any_quoted_value_after_a_secret_name_is_one_secret`: any one-line value without
  `"` or a backslash, not blank, not a placeholder and not naming a secret, between `"` after
  `"password": `.
- Property `test_any_value_under_a_secret_key_is_one_secret`: `detect_keyed` with any value that
  is not blank, not a placeholder and not naming a secret gives it, trimmed.

`tests/proxy/test_app_named_secrets.py` (new): the forms of `secret-named-in-text` as a tool
result and pasted into the user message, and the values of `secret-under-a-key` as tool-call
arguments and as a tool input, on both routes. The upstream body holds no fragment of the value
and still holds the name, and the answer that echoes the placeholders gives the value back. Two
tests pin decision 3:
- `test_a_value_that_names_a_secret_is_sent_and_the_request_passes_the_audit` (the `login` tool
  with `{"password": "password"}`);
- `test_a_word_under_a_secret_key_is_replaced_wherever_it_appears` (`admin`).

**Mutation** (`tools/mutants.py`):
- each ending of `names_secret` removed, `pwd` and `token` as endings, the capitals rule removed;
- the path check of `pwd` removed;
- the doubled-quote and backslash rules of a quoted value removed;
- the brace conditions (line break, what follows `}`) removed;
- the trailing punctuation kept, and `!` stripped;
- the code-like check removed, and each of its branches; the called-name check removed;
- the scheme skip removed, for a text and for a key;
- the scheme-word-alone check removed;
- each placeholder branch removed;
- the "names a secret" and "equals its name" checks removed;
- the resume after a value or a run removed (timing test);
- the identical spans kept twice.

## Acceptance checklist

- [ ] `leak_probe.py secret-named-in-text secret-under-a-key` gives 120 of 120 and 714 of 714 on
      `main` and 0 on the branch, controls 0; with `--ml` 120 and 357 on `main`, 0 on the branch.
- [ ] Every other candidate's counts and the six evaluation reports are identical to `main`'s.
- [ ] Only the expectations listed under "Changed by this slice" change.
- [ ] The adversarial inputs run in linear time.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, threat model, usage, backlog, plan README, README and CHANGELOG are updated
      in the same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- Spanish names, `pass`, `auth`, `credentials`, other `*_key` and other `*token` names
  (decision 1).
- A value after a space (`--password value`, prose), Ruby's `=>`, Go's `:=`.
- The values of a tool schema (`default`, `examples`, `enum`, `const`), as in slice 35.
- npm, PyPI, SendGrid and other prefixes.
- The ML layer.
