# Slice 34: values written with `+` for spaces in a URL query or a form body

## Goal

The gateway finds a value whose spaces are written as `+` in a URL query or in a form body that
holds no percent escape. Forms write a space as `+` (`application/x-www-form-urlencoded`), and so
do browsers in the query of a form sent with GET, tracking links, redirect URLs and the request
lines and bodies that logs record: `https://example.com/pay?iban=ES91+2100+0418+4502+0005+1332`,
`GET /search?who=Juan+Ruiz+Gil HTTP/1.1`, `iban=ES91+2100+0418+4502+0005+1332&amount=10`. Slice 29
reads such a `+` as a space only in a level that holds a percent escape, since a `+` elsewhere is
usually a `+` (phone numbers, base64, `C++`); a value written only with ASCII letters and digits
has no percent escape, so its `+` stays and the value is forwarded: every IBAN, card, phone
number, DNI, SSN and dictionary term of the reproduction below. Backlog §16 noted the gap after
slice 29.

After this slice a `+` between two letters or digits is also a space inside a URL query or a form
body, whatever else the text holds. Outside them a `+` stays as written, as today: in prose, in
code, in base64 and PEM blocks, and in `key=value` pairs separated by spaces as logs write them
(`user=ana+billing@mail.example.com`, where the `+` belongs to the address).

Measured below: a reproduction through the gateway forwards a value in all 320 requests on `main`
(slice 33), and in 252 of 360 with the ML layer; the prototype forwards 32 (24 with the ML layer),
all of them values written with `+` in prose, which this slice leaves.

## Depends on

Slice 33 (merged, not yet released). Every earlier slice is merged.

## Decisions taken with the maintainer before implementation (2026-12-06)

1. **Where a `+` is a space: a URL query or a form body.** A `+` between two letters or digits (or
   before a percent escape) is a space inside a URL query, from a `?` to the first whitespace,
   `#`, quote, `<` or `>`, and inside a form body, two or more `key=value` pairs joined by `&`
   with no whitespace, as slice 29 reads it in a percent-encoded level. That is where form
   encoding defines `+` as a space. Rejected: the value of any `key=`, which also reads a lone
   `iban=ES91+2100+…` but misreads the `key=value` lines of logs, whose `+` is not a space
   (`user=ana+billing@mail.example.com`, five lines of the synthetic corpus), and reads code such
   as `y=mx+b` twice; only after a `?`, which leaves the form bodies (64 of the 320 requests
   forwarded); every `+` between letters or digits, which slice 29 rejected because base64
   secrets and PEM blocks hold `+` (measured: a PEM key would restore with spaces in place of
   its `+`).
2. **The `+` form is an entity of its own.** A value written with `+` keeps it in its surface and
   restores as written, with a placeholder of its own, as slice 29 decided for a range that holds
   no percent escape: `ES91+2100+…` in a URL and `ES91 2100 …` elsewhere in the request are two
   entities. So a URL in the answer still works. Rejected: one entity, keys reading a `+`
   between two letters or digits as a space, which restores the form seen first, so a URL in the
   answer would get spaces when the plain form came first.

## Decisions made while writing this spec

These follow from the decisions above or from the existing contracts. They are binding.

- **The form runs.** One regular expression of `escapes.py` finds them in a level:

  ```python
  _FORM: Final = re.compile(
      r"\?[^\s#\"'<>]*"  # a URL query
      r"|(?<![^\s\"'(\[{<,])"  # or, at the start of a token, a form body:
      r"[A-Za-z0-9_.\-\[\]]+=[^\s&#\"'<>]*(?:&[A-Za-z0-9_.\-\[\]]+=[^\s&#\"'<>]*)+"
  )
  ```

  A query needs no URL before its `?`: a relative URL (`/search?q=…`), a request line and a hash
  route (`#/pay?iban=…`) are queries too. A `?` in prose starts a run that ends at the next
  whitespace, so it reads at most a word glued to it, which a reader would not write with `+`.
  A form body starts after whitespace, a quote, an opening bracket or a comma, so it is never
  the inside of a base64 string, which holds no `&`.
- **The `+` rule, per level.** A level that holds a percent escape reads every `+` between two
  letters or digits as a space, as today. A level that holds none reads only those inside a
  form run of that level. Form runs are found on the level as written, so a query written with
  JSON escapes (`\u003f`) is found in the level after it decodes, and its `+` is read there.
- **When a text is decoded.** `_may_decode` is also true for a text that holds a `+` and a `?` or
  an `=`; a level whose `+` all stand outside a form run decodes nothing, so such a text stays
  its own decoded form and is read once.
- **Surfaces and keys.** No change: a span's surface is its range decoded on its own, and a range
  that holds a value but not the `?` or the pairs around it is no form run, so it keeps its `+`
  (decision 2). The engine, the keys, the term patterns, the detectors and the audit do not
  change; the audit reads the decoded forms, so it finds such a value in a field the gateway
  forwards unchanged.
- **What stays as written.** A `+` in prose (`Datos: 4111+1111+1111+1111`), in code (`y=mx+b`,
  `C++`), in base64 and PEM blocks, in `key=value` pairs separated by spaces, in a fragment
  without `?` (`#q=Juan+Ruiz`), and at the start of a value (`?tel=+34+612+345+678` reads
  `+34 612 345 678`).
- **Cost.** One more search of a text that holds a `+` and a `?` or an `=`, linear in its length;
  a text whose query or form body holds such a `+` is read twice by every detector, as a text
  with a percent escape already is.
- **No text in errors or logs.** Nothing new raises or logs.

## Found while specifying (prototype of 2026-12-06, outside the repository, synthetic data)

Reproduction through the gateway, in process, with mocked upstreams, on both routes. A dictionary
held `Juan Ruiz Gil` (`PERSON`) and `Norte Sur Logistics` (`ORG`); the rules had their defaults.
Eight values, the IBAN `ES91 2100 0418 4502 0005 1332`, the card `4111 1111 1111 1111`, the phone
numbers `612 345 678` and `+34 612 345 678`, the DNI `12345678 Z`, the SSN `078 05 1120`, the
person and the organisation, and with the ML layer a ninth, a person nobody lists
(`Lucia Fernandez Gil`), were each written with `+` for their spaces in 10 places, under a key
that names them (`iban=`, `card=`, `tel=`, `dni=`, `ssn=`, `who=`, `org=`), and sent once as a
tool result and once as the user message: 320 requests, 360 with the ML layer. A value counted as
forwarded when the upstream body, read with JSON escapes, character references and percent
escapes decoded and with every whitespace, `+`, hyphen and underscore removed, still held a
fragment that identifies it: its digits, `ruizgil`, `juanruiz`, `nortesur`, `fernandez` or
`luciafern`.

| Place | Example | `main` | `main` with ML | Prototype | Prototype with ML |
|---|---|---|---|---|---|
| URL query | `Ver https://example.com/pay?iban=ES91+2100+…&ok=1 hoy` | 32 of 32 | 26 of 36 | 0 | 0 |
| URL query, last parameter | `…/pay?ok=1&iban=ES91+2100+… hoy` | 32 | 24 | 0 | 0 |
| Relative URL | `Ver /search?who=Juan+Ruiz+Gil hoy` | 32 | 28 | 0 | 0 |
| Request line of a log | `"GET /pay?iban=ES91+2100+… HTTP/1.1" 200 512` | 32 | 28 | 0 | 0 |
| Form body | `POST /pay body: iban=ES91+2100+…&amount=10` | 32 | 24 | 0 | 0 |
| URL in a JSON document | `{"url": "https://example.com/?iban=ES91+2100+…"}` | 32 | 24 | 0 | 0 |
| HTML link | `<a href="https://example.com/?iban=ES91+2100+…">` | 32 | 24 | 0 | 0 |
| Markdown link | `[pagar](https://example.com/?iban=ES91+2100+…)` | 32 | 24 | 0 | 0 |
| Hash route | `https://example.com/#/pay?iban=ES91+2100+…` | 32 | 26 | 0 | 0 |
| Prose | `Datos: ES91+2100+0418+… gracias` | 32 | 24 | 32 | 24 |
| **Total** | | **320 of 320** | **252 of 360** | **32** | **24** |

Each place is 32 requests without the ML layer (eight values, both routes, as a tool result and
pasted) and 36 with it. On `main`, the ML layer finds the ML-only person in every place, the
dictionary person in all but the hash route and the organisation in seven of the ten places; no
rule finds a value written with `+`, not even the phone number. In prose the prototype keeps
every `+`, so every value is forwarded; with the ML layer the person and the organisation are
found there anyway.

Other findings:

- **The alternatives of decision 1**, on the same prototype: only after a `?` forwards 64 (the
  form body place too); every `+` between letters or digits forwards 4 (the SSN in prose, which
  has no keyword there), but a PEM private key whose base64 holds `+` restores with spaces in
  their place.
- **The existing suite.** 5682 of 5686 tests pass on the prototype; the 4 that fail are the cases
  of the slice 29 test listed under "Changed by this slice". A run of the property tests of the
  core, the detectors and name linking at 2,000 examples each finds nothing more.
- **The evaluation corpora** hold 14 texts with a `+` and an `=`, all of them log lines with
  `key=value` pairs separated by spaces (`user=qhogan+crm@mail.example.com`, `phone="+1 …"`):
  none is a form run, and the six evaluation reports are identical on the prototype.
- **Restoration.** `Ver https://example.com/pay?iban=ES91+2100+0418+4502+0005+1332&ok=1` becomes
  `Ver https://example.com/pay?iban=[IBAN_1]&ok=1`, and the answer restores the IBAN with its
  `+`. `?who=Juan+Ruiz+Gil` and `Juan Ruiz Gil` in one text give `[PERSON_1]` and `[PERSON_2]`
  (decision 2). An address with `+` in a query (`?to=ana+news@example.org&x=1`) is replaced
  whole.

## Decisions made while implementing

None changes the specification. Recorded for the pull request:

- **Two test cases added for mutants that survived**: a text with two queries whose `+` stands in
  the second (`Ver /?a=1 y /?q=a+b`), against testing only the first form run of a level, and
  pairs glued to a sign (`id:a=b+c&d=e`), which are no form body, against dropping the
  lookbehind that makes a form body start a token.
- **Cost in the worst case**, measured with the rules only: a query of 40,000 characters made of
  `1+1+1…` takes 2.3 s instead of 0.3 s, since its decoded form is the costliest text of digit
  groups the rules know (slice 32, `"1 " * 20_000`); a query or a form body of letters, prose
  with `+` and a text with `C++?` take what they took.

## Dependencies to add

None.

## Files

| File | Action |
|---|---|
| `src/aliasgate/escapes.py` | change: form runs, the `+` rule per level, `_may_decode` |
| `tests/proxy/test_app_plus.py` | create |
| `tests/test_escapes.py`, `tests/test_engine.py`, `tests/test_audit.py`, `tests/proxy/test_app_encodings.py` | change: new tests and the changed ones |
| `docs/architecture.md` | change: §4.6, §10 |
| `docs/usage.md` | change: §6 (escapes and encodings) |
| `docs/threat-model.md` | change: risk 1 |
| `docs/plan/README.md`, `docs/plan/backlog.md`, `README.md` | change: status, backlog §16 |
| `CHANGELOG.md` | change: `Unreleased` entries |

Nothing else changes.

## Specification

Read architecture §4.6 and slice 29's specification of the `+` rule before starting.

### Decoded form (`escapes.py`)

- `_FORM` as above, compiled once at module level, with a comment that says what each
  alternative is.
- `_pattern` uses the patterns with the `+` alternative for a level that holds a percent escape,
  as today, or that holds a `+`.
- `_decode_level` finds the form runs of a level that holds no percent escape and a `+`, and
  copies as written each `+` the pattern matches outside them; a level that holds a percent
  escape reads every `+` the pattern matches, as today. The test of a position against the runs
  is a binary search on their starts, so a level costs one pass of `_FORM` and one search per `+`.
- `_may_decode` is also true for a text that holds a `+` and a `?` or an `=`, unless `json_only`.
- The docstrings of the module, of `decode` and of the `+` pattern say that a `+` is a space in a
  percent-encoded level and in a URL query or a form body.

### Architecture (`docs/architecture.md`)

- §4.6, the `+` item of the list: "in a level that holds a percent escape, or inside a URL query
  or a form body (slice 34), each `+` between two letters or digits …", with the two examples of
  the form runs and the sentence on what stays (prose, code, base64, `key=value` pairs separated
  by spaces); in the paragraph on what stays as written, "a `+` elsewhere (`+34 612 345 678`,
  base64, `C++`, prose)".
- §10, a new row. Decision: a `+` between two letters or digits is also a space inside a URL query
  or a form body, whatever the level holds; such a value keeps its own placeholder (slice 34).
  Rejected: the value of any `key=`; only after a `?`; every `+`; one entity. Reason: that is
  where form encoding defines `+` as a space; outside them `+` is a `+`, and in base64 and PEM
  blocks reading it as a space would break what restores; a URL in the answer must keep its `+`.

### Documentation

- `docs/usage.md` §6, the paragraph on escapes and encodings: a `+` between two letters or digits
  is read as a space in a text that holds a percent escape and inside a URL query or a form body
  (`?iban=ES91+2100+…`, `who=Juan+Ruiz+Gil&lang=es`); such a value is replaced and restores with
  its `+`, with a placeholder of its own; a `+` in prose, code or base64 is read as written.
- `docs/threat-model.md` risk 1: "a value written with `+` for its spaces in a text that holds no
  percent escape (`?iban=ES91+2100+…`)" becomes "a value written with `+` for its spaces outside a
  URL query, a form body or a percent-encoded text (`Datos: 4111+1111+1111+1111`)".
- Backlog §16: a note on this slice, with the reproduction's numbers; still open: a value written
  with `+` in prose.
- `CHANGELOG.md`, under `Unreleased`: `Fixed`, a value written with `+` for its spaces in a URL
  query or a form body without percent escapes was forwarded (examples), the audit too.

## Tests

Synthetic values only: the values of the reproduction, `example.com` and `example.org`.

### Changed by this slice

Decided with the maintainer (decision 1). Nothing else may change.

- `tests/proxy/test_app_encodings.py`: the two cases of `FORWARDED`, the IBAN and the card written
  with `+` in a query without percent escapes (`form` encoding), move into
  `test_a_value_written_with_an_encoding_does_not_reach_the_upstream`, whose expected restoration
  for them is the value with `+` for its spaces (a range that holds no percent escape keeps its
  `+`, slice 29); `FORWARDED` and
  `test_an_ascii_value_written_with_plus_in_a_text_without_percent_escapes_is_sent` are removed,
  and the comment above `FORWARDED` goes with them.
- `tests/test_escapes.py`: `test_a_plus_stays_in_a_level_without_percent_escapes` becomes
  `test_a_plus_stays_outside_a_percent_encoded_level_a_query_or_a_form_body`; its cases and
  assertions do not change.

### New tests

`test_escapes.py`

- A `+` between two letters or digits is a space in each form run without percent escapes:
  `https://example.com/pay?iban=ES91+2100&ok=1`, `/search?q=Juan+Ruiz`,
  `"GET /pay?iban=ES91+2100 HTTP/1.1"`, `https://example.com/#/pay?iban=ES91+2100`,
  `iban=ES91+2100&amount=10`, `{"url": "https://example.com/?q=a+b"}`, `<a href="/?q=a+b">`,
  `[x](https://example.com/?q=a+b)`; `original` maps each space back to its `+`.
- A `+` stays outside a form run: `iban=ES91+2100` alone, `user=ana+billing@mail.example.com
  ip=192.0.2.1`, `y=mx+b`, `Datos: 4111+1111`, `QUJD+ZGVm==`, `x = a+b & y=c+d`, a fragment
  without `?` (`https://example.com/#q=a+b`), after the query ends at a space
  (`/?q=a b+c`), at a `#` (`/?q=a#b+c`) or at a quote; `changed` is false for each of them.
- `?tel=+34+612+345+678` reads `?tel=+34 612 345 678`.
- A query written with a JSON escape for its `?` (`/\u003fq=a+b`) reads its `+` in the next
  level.
- A text with a `+` and a `?` but no `+` inside a form run (`Do you know C++?`) is its own decoded
  form.
- property: for any text of ASCII letters, digits and single spaces, `?q=` followed by
  `urllib.parse.quote_plus(text)` decodes to `?q=` followed by the text, and so does the form body
  `q=…&lang=es`.
- property: for any text without `\`, `%`, `&`, `?`, invisible characters and characters of
  `forms.FOLDS`, `decode` changes nothing.
- Linear time: `"?" + "a+" * 20_000`, `"a=b&" * 10_000 + "c=d+e"`, `"a=" + "b+" * 20_000` and
  `"a " * 20_000 + "?x"` decode in well under the bound of the existing linear-time tests.

`test_engine.py`

- Each value of the reproduction written with `+` in a URL query and in a form body is replaced
  over its whole range and restores as written.
- `?who=Juan+Ruiz+Gil` and `Juan Ruiz Gil` in one request give two placeholders, each restored
  as written (decision 2).
- A PEM private key whose base64 holds `+` and `=`, and a log line
  `user=ana+billing@mail.example.com`, give what they give on `main`.

`test_audit.py`

- An IBAN written with `+` in a URL query, in a field the gateway does not read, is reported when
  the IBAN is detected elsewhere; the same IBAN with `+` in prose is not.

`tests/proxy/test_app_plus.py`, both routes:

- Each place of the reproduction table but prose, for each value, as a tool result and pasted:
  the value does not reach the upstream in any form, and the answer restores it with its `+`.
- Prose: every value is recorded as forwarded.
- The audit: an unknown top-level `x_note` holding the URL with the IBAN written with `+`, with the
  IBAN in the user message, is rejected with 500 `leak_audit_failed`.
- The ML rows, `ml`-marked: the ML-only person in each place but prose, with the ML layer on.

Mutation: in turn, drop the query alternative of `_FORM`; drop the form body alternative; let a
form body be a single pair; let the query run cross whitespace; read every `+` of a level that
holds a `+` (no form runs); drop the `+` condition from `_may_decode`; test only the first form
run of a level. Confirm that a test fails each time.

## Acceptance checklist

- [ ] Every place of the reproduction table but prose is replaced on both routes, as a tool
      result and pasted, with and without ML (record the counts in the pull request).
- [ ] Every existing test passes, but the ones listed under "Changed by this slice", which change
      as listed; `main`'s tests run against the new code fail exactly those.
- [ ] The six evaluation reports are identical to `main`'s.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, usage, threat model, plan README, backlog §16 and CHANGELOG are updated in
      the same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- A value written with `+` for its spaces in prose, in code, or in `key=value` pairs separated by
  spaces.
- A fragment that holds parameters without a `?` (`#q=Juan+Ruiz`).
- One entity for a value written with `+` and plainly (decision 2).
