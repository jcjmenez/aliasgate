# Slice 25: URL overlaps, bare SSNs and joined PEM keys

## Goal

Three kinds of value that v0.10.0 sends to the provider unchanged are replaced. They are the
rule gaps left open in backlog §9, plus one found while reproducing them:

- **A URL that loses an overlap.** With `URL` enabled, a span of another detector that
  overlaps a URL makes the resolver drop the whole URL. Since slice 14 the rule detector drops
  the values inside a URL, so these values are forwarded too. Example:
  `https://crm.example.com/Globex/contacts?email=ana.lopez@example.org`, where `Globex` is a
  dictionary alias, is sent as `https://crm.example.com/[ORG_1]/contacts?email=ana.lopez@example.org`.
  A value that starts inside the URL and goes on after it does the same: in
  `https://shop.example.com/u/ana.lopez@example.org/pay/4111 1111 1111 1111` the card wins and
  the email is sent; in `https://example.com/call/+34 612 345 678` the URL wins and
  `612 345 678` is sent.
- **A bare SSN whose keyword is not right before it.** Nine digits without hyphens are an SSN
  today only after a keyword at most 25 characters before them, on the same line. A Markdown,
  CSV or TSV table whose header says `SSN`, a keyword on the line before, or a longer sentence
  (`SSN of the customer whose account was opened: 078051120`) forwards the number.
- **A PEM private key joined on one line, without END line.** When the base64 follows the BEGIN
  line on the same line (separated by spaces, by tabs or by nothing), only the BEGIN line is
  replaced and the whole key is sent.

After this slice a URL absorbs every span that overlaps it, a bare SSN counts anywhere in a
text that names an SSN keyword, and a key without END line also runs over base64 chunks on its
BEGIN line. Measured below: 38 of 52 synthetic requests leak a value under v0.10.0, 2 with the
prototype. The 2 left are a bare SSN as the value of an `ssn` key in tool arguments, which this
slice leaves open (see Out of scope).

## Depends on

Slice 24 (v0.10.0 released). Every earlier slice is merged.

## Decisions taken with the maintainer before implementation (2026-11-29)

1. **A URL absorbs the spans that overlap it.** Before overlap resolution, each group of spans
   that overlap one another, directly or through other spans, and that holds a `URL` span is
   replaced by one `URL` span from the group's first start to its last end, whatever detector
   found each span (literal, dictionary, rule, ML). 14 leaking requests become 0. Architecture
   §3.3 says there is no merging; that changes for groups with a URL only. The cost: a
   dictionary term inside a URL is part of `[URL_1]`, not `[ORG_1]`. Rejected: bringing back
   the spans inside a URL when the URL loses, which still forwards the rest of the URL and
   still forwards part of a phone number when the URL wins; and merging every partial overlap
   of every type, which changes the ML and dictionary results everywhere.
2. **A bare SSN counts anywhere in a text that names an SSN keyword.** In a text where one of
   the keywords `SSN`, `SSNs`, `SS#` or `social security` occurs, every plausible nine-digit
   number without hyphens (`078051120`, `078 05 1120`) is an SSN, before or after the keyword,
   at any distance. 10 leaking requests become 0, with a change to the rule only. The cost:
   any other plausible nine-digit number of that text (an order number, a Spanish mobile
   written without spaces) is replaced as `NATIONAL_ID`. This replaces slice 14's decision 2
   (keyword on the same line, at most 25 characters before, no digit in between), so four
   test expectations of slice 14 change (see Tests). Rejected: a keyword anywhere in the
   request, which also covers a value under an `ssn` key in tool arguments but needs a new
   per-request mechanism in the engine; and column-aware table parsing, which needs more code
   and misses a keyword far from the number.
3. **A PEM key without END line takes full-line chunks on its BEGIN line.** A base64 chunk
   continues the key when it comes right after the BEGIN line on the same line, or after a
   chunk of at least 64 characters (a full PEM line, RFC 7468), whether a space, a tab or one
   line break separates them. After a line break, a line made only of base64 characters
   continues the key as today. 12 leaking requests become 0, and the text after the key is
   kept, except one word when the key's last chunk has at least 64 characters (a last line of
   exactly 64, or a body written as one chunk), and any word right after the BEGIN line when no
   base64 follows. Rejected: taking every chunk up to the first
   word with a character that is not base64, which would hide a sentence such as
   `Thanks for the help` after the key.
4. **JSON numbers are left to a slice of their own.** Found while reproducing: a JSON number in
   tool-call arguments or a `tool_use` input (`{"card": 4111111111111111}`) is not a slot, so it
   is forwarded, and the leak audit does not search numbers. Replacing one changes the value's
   JSON type, and restoring it needs a rule of its own. It goes to the backlog with the
   measurement (new §18).

## Decisions made while writing this spec

These follow from the decisions above or from the existing contracts. They are binding.

- **Absorption is a core function, called by the engine.** `resolve.absorb_overlaps` takes the
  spans of one text and the absorbing type; the engine calls it with `URL` in `_detect`, after
  the allow list and the contextual filters, before `resolve_overlaps`, for every text, label
  slots included. No configuration: only a `URL` span starts a group, and there is none unless
  the `URL` rule is enabled, a dictionary term has the type `URL`, or an ML label is mapped to
  it.
- **Groups.** Two spans overlap as in §3.3 (`a.start < b.end and b.start < a.end`); spans that
  only touch (`a.end == b.start`) do not. A group is a connected set of overlapping spans. A
  group of one span, or a group with no `URL` span, is returned as it is.
- **The absorbing span.** The group's anchor is its first `URL` span in the resolution order of
  §3.3 step 2. When the anchor covers the whole group, the anchor is the result, unchanged (its
  link kept). Otherwise the result is the anchor with the group's first start and last end and
  no link, because a link groups surfaces of one entity and this surface is new. Score, source
  and priority are the anchor's. The result does not depend on the order of the input.
- **Literals inside a URL group are restored byte for byte.** A placeholder-looking text that
  the group absorbs is part of the URL's surface; `restore` is one pass, so `[URL_1]` gives the
  original text back, the literal included, and the literal is never restored as a placeholder.
- **The rule detector keeps its URL filter.** `RuleDetector.detect` still drops a rule span
  that lies entirely inside a URL span (slice 14). Absorption makes the same choice for it, so
  the filter changes nothing in the engine, and the detector's output, which the evaluation
  harness and slice 14's tests read, stays the same.
- **Propagation is not changed.** An occurrence of a known value that partly overlaps a
  resolved span (a URL among them) is still skipped (§4.3 step 3); absorption runs on detected
  spans only.
- **The SSN keyword is read per text.** The keyword and the number must be in the same text (one
  slot). A JSON document inside a text counts (`{"ssn": "078051120"}` in a tool result), as
  today. A key slot `ssn` and its value slot are two texts, so the value is not found (Out of
  scope). The keyword pattern does not change: `(?i)(?<![a-z0-9])(?:ssns?|ss\#|social[ \t]+security)(?![a-z])`,
  so `ssn_number`, `user_ssn=` and `"ssn":` count, and `ssnrecord` and `classn` do not.
- **The number pattern and the score do not change.** `(?<!\d)\d{3}[ ]?\d{2}[ ]?\d{4}(?![\d-])`,
  validated with `us_ssn_plausible`, score 0.95. The hyphenated rule does not change.
- **PEM chunks.** A chunk is a maximal run of base64 characters (`A-Za-z0-9+/=`, and `\/` in
  escaped text), as in a body line today. A separator is a run of spaces or tabs, or one line
  break (`\n`, `\r\n` or their JSON escapes) that spaces or tabs may precede; a line never
  starts with spaces, and two line breaks end the key, as today. The header lines of an
  encrypted key are read as today; after them, a chunk on the last header's line is not part of
  the key. A key with an END line does not change.
- **Public interfaces.** `absorb_overlaps` is new in `resolve.py`. `RuleDetector`, `Span`,
  `resolve_overlaps` and the engine's methods keep their signatures. The architecture is
  updated in the same pull request.
- **No configuration, no metric.**

## Found while specifying (prototype of 2026-11-29, outside the repository, synthetic data)

Reproduction through the gateway, in process, with mocked upstreams, the default configuration
plus a dictionary (`Globex S.L.` with the alias `Globex`, ORG), and `URL` added to the rule
types for the URL rows. Each text was the only user message of a request, on both routes
(`gpt-4.1-mini` on OpenAI, `claude-sonnet-5-5` on Anthropic). The PEM bodies were random base64
from a fixed seed: one 64-character line starting `MIIEvQIBADANBgkqhkiG9w0BAQEFAASC`, five more
of 64 characters and a last one of 22 characters. The prototype changed `rules.py`,
`resolve.py` and `engine.py` as this file specifies.

| Case | v0.10.0 | Prototype |
|---|---|---|
| PEM without END line, body joined with spaces, with tabs, with nothing after BEGIN, with one space after BEGIN and nothing between lines, `RSA PRIVATE KEY`, only the first three lines: 6 cases | every body line sent; only the BEGIN line replaced | `[SECRET_1]`; a word after a short last chunk is kept (`Key: [SECRET_1] Thanks`), and the word after a body written as one chunk is taken (` ok`) |
| PEM with line breaks and no END line; PEM joined with spaces and an END line (controls) | replaced | replaced |
| URL with a dictionary alias and an email inside (`https://crm.example.com/Globex/contacts?email=ana.lopez@example.org`) | `https://crm.example.com/[ORG_1]/contacts?email=ana.lopez@example.org` | `[URL_1]` |
| URL with a dictionary alias only | `https://crm.example.com/clients/[ORG_1]/report` | `[URL_1]` |
| URL with a placeholder-looking text in its path and an email after it | `https://crm.example.com/[LITERAL_1]/x?email=[EMAIL_1]` | `[URL_1]/x?email=[EMAIL_1]` (the URL pattern stops at `]`) |
| URL then an IBAN with spaces (`?iban=ES91 2100 0418 4502 0005 1332`) | `https://bank.example.com/transfer?iban=[IBAN_1]` | `[URL_1]` |
| URL holding an email, then a card with spaces | `https://shop.example.com/u/ana.lopez@example.org/pay/[CREDIT_CARD_1]` | `[URL_1]` |
| URL then a phone with spaces (`/call/+34 612 345 678`) | `[URL_1] 612 345 678` | `[URL_1]` |
| URL then an email with an apostrophe (`/to/o'connor@example.com`) | `https://example.com/to/[EMAIL_1]` | `[URL_1]` |
| URL with an email only; email then card without the `URL` rule (controls) | replaced | replaced |
| Bare SSN in a Markdown table, a CSV and a TSV (`078 05 1120`) whose header says `SSN`/`ssn`; `SSN:` on the line before; `SSN of the customer whose account was opened: 078051120`: 5 cases | number sent | `[NATIONAL_ID_1]` |
| `SSN: 078051120`; `{"name": "Ana", "ssn": "078051120"}` as a text (controls) | replaced | replaced |
| Tool-call arguments / `tool_use` input `{"ssn": "078051120", "name": "Ana"}` in the history | number sent | number sent |

Totals: 25 texts on two routes and the structured case on two routes, 52 requests. 38 leak a
value under v0.10.0 (12 PEM, 14 URL, 10 SSN, 2 structured) and 2 with the prototype (the
structured case). In the URL rows, v0.10.0 sends a detected value's neighbour too: the email
in 4 requests and `612 345 678` in 2.

Also found: `{"card": 4111111111111111, "phone": 34612345678, "ssn": 219099999}` as tool-call
arguments or a `tool_use` input is forwarded unchanged on both routes, because JSON numbers are
not slots (slice 05) and the leak audit searches strings and keys only (decision 4).

**Edges, measured on the prototype's rule detector.** `BEGIN` followed by a 64-character chunk
and ` Thanks` gives the key and `Thanks`; with a 63-character chunk, the key only.
`BEGIN please see the file` gives `BEGIN please`. `BEGIN\nhello there\nQUJD` gives the BEGIN line
only, as today. The scan stays linear: a 1.95 MB key of 64-character chunks takes 0.18 s,
50,000 BEGIN lines each followed by `AAAA` 0.24 s, a BEGIN line and then 64-character lines each
followed by a space and another chunk (2.6 MB) 0.30 s, `SSN` followed by 100,000 numbers
0.18 s, and 200,000 keywords before one number 0.07 s.

**Evaluation.** The six evaluation reports are identical to v0.10.0's: rules only on the
synthetic corpus, the person and organisation corpora with their configurations, and the same
three with the ML layer on. The corpora hold no URL, no SSN keyword and no PEM key.

**Test changes.** With the prototype, 2655 of the 2659 tests pass. The four that fail are slice
14's expectations that decision 2 replaces: three cases of
`test_bare_nine_digits_without_a_keyword_right_before_are_not_a_national_id` (`SSN (2024): 078051120`,
`SSN\n078051120`, and `SSN` followed by 26 spaces and the number) and
`test_each_bare_ssn_needs_its_own_keyword`.

## Decisions made while implementing

- **A total order inside `absorb_overlaps`.** Spans are sorted by `(start, end)` and then by
  the resolution order, so that two spans with the same range come out in the same order
  whatever the input order (the property test needs list equality).
- **The bare SSN is a `_Rule` scanned by `_scan`.** It is not in `_RULES`, because it runs only
  when the keyword occurs; `_scan` gives it the same retry as every validated rule (an
  implausible candidate resumes one character after its start).
- **No chunk can follow a header on its line.** A `Proc-Type:` or `DEK-Info:` header runs to the
  end of its line or to a backslash, which is not a base64 character, so "a chunk on the last
  header line does not continue the key" holds by construction. The mutation that lets it
  continue is equivalent; `test_encrypted_key_headers_are_read_as_before_with_joined_chunks_after_them`
  pins the boundary instead.
- **Keys whose last chunk is full are tested without a word after them.** A body written as one
  chunk, or three 64-character chunks, takes the next word (decision 3), so those cases end the
  text or a paragraph, and `test_a_word_after_a_full_last_chunk_is_taken_with_the_key` covers
  the word.
- **Spaces before a line break.** Spaces or tabs may now stand between the BEGIN line (or a
  chunk) and the next line break: `BEGIN   \nQUJD` was the BEGIN line alone, and is now the key.
  It only adds detections; no existing test changes.
- **Docstrings.** The module docstring is one line, so the `RuleDetector` class docstring says
  that a bare SSN needs a keyword in its text, and `_pem_body_end` states the chunk rule and
  that each character is read once.

## Dependencies to add

None.

## Files

| File | Action |
|---|---|
| `src/aliasgate/resolve.py` | change: `absorb_overlaps` |
| `src/aliasgate/engine.py` | change: absorb URL groups before resolving |
| `src/aliasgate/detectors/rules.py` | change: bare SSNs per text, PEM chunks |
| `tests/test_resolve.py`, `tests/test_engine.py` | change |
| `tests/detectors/test_rules.py` | change |
| `tests/proxy/test_app.py`, `tests/proxy/test_app_anthropic.py` | change |
| `docs/architecture.md` | change: §3.3, §4.3 step 1, §10 |
| `docs/usage.md` | change: §6.1 |
| `docs/plan/slice-14-rule-gaps.md` | change: "Changed in slice 25" notes |
| `docs/plan/README.md`, `docs/plan/backlog.md`, `README.md` | change: status, shared test data, backlog §9 and §18 |
| `CHANGELOG.md` | change: `Unreleased` entries |

The dialects, the audit, the mapping, the configuration, the CLI and the evaluation corpora do
not change.

## Specification

Read slices 02 and 14 and architecture §3 and §4.3 before starting.

### Resolver (`resolve.py`)

```python
def absorb_overlaps(spans: Iterable[Span], entity_type: str) -> list[Span]:
    """Replace each group of spans that overlap one another, directly or through other spans,
    and hold a span of `entity_type`, by one span of that type over the whole group."""
```

1. Drop spans where `start >= end`, as `resolve_overlaps` does.
2. Sort by `(start, end)` and sweep: a span whose `start` is below the greatest `end` of the
   current group joins it; otherwise it starts a new group.
3. A group of one span, or with no span of `entity_type`, gives its spans unchanged.
4. Otherwise the anchor is the group's first span of `entity_type` in the order of
   `_resolution_order`. If the anchor's range covers the group, the result is the anchor.
   Otherwise it is `Span(first start, last end, entity_type, anchor.score, anchor.source,
   anchor.priority)`, with no link.
5. Return the spans sorted by `(start, end)`.

Linear after the sort. It raises nothing for valid spans.

### Engine (`engine.py`)

`_detect` returns `resolve_overlaps(absorb_overlaps(kept, URL))`, where `kept` are the spans
the allow list keeps, as today. `analyze` therefore reports an absorbed group as one span with
the anchor's score, source and priority. The class docstring says that a URL absorbs the spans
that overlap it.

### Rules (`detectors/rules.py`)

**Bare SSNs.** The keyword `_Rule` of slice 14 is removed. With `NATIONAL_ID` enabled, `detect`
also yields, for a text in which the keyword pattern matches anywhere, every match of the
number pattern that `us_ssn_plausible` accepts, as `NATIONAL_ID` with score 0.95. The keyword is
searched once per text, and the numbers in one pass. `_Rule.group` and its use in `_scan` are
removed: the keyword rule was the only rule with a group.

**PEM keys without END line.** `_pem_body_end` reads, after the header lines and the blank line
after them as today, a sequence of chunks:

- A chunk on the BEGIN line itself (after spaces or tabs, or directly after `-----`) continues
  the key. A chunk on the last header line does not.
- After spaces or tabs, a chunk continues the key when the chunk before it has at least 64
  characters.
- After one line break (spaces or tabs may precede it), a chunk continues the key when its
  whole line is made of base64 characters followed only by spaces or tabs, ending at a line
  break, at the end of the text or before a closing quote (today's body line), or when it or the
  chunk before it has at least 64 characters.
- Anything else ends the key, which ends at the last base64 character taken.

The 64 is a module constant named for a full PEM line. The scan stays linear: each character
is read once per BEGIN line, and the END line is still searched for only until it is missing
once. The module docstring and `_scan_pem`'s say so.

### Architecture (`docs/architecture.md`)

- §3.3: a step before the sort. Each group of spans that overlap one another, directly or
  through other spans, and that holds a `URL` span becomes one `URL` span from the group's first
  start to its last end, with the score, source and priority of its first `URL` span in the
  order of step 2, and no link unless that span covers the group (`absorb_overlaps`, slice 25).
  "There is no merging and no trimming" becomes "Apart from URL groups, there is no merging
  and no trimming"; the lower-priority sentence stays for everything else.
- §4.3 step 1: drop allow-listed and contextual spans, absorb URL groups, resolve overlaps.
- §10, a new row. Decision: a URL absorbs the spans that overlap it (slice 25). Rejected:
  bringing back the spans inside a URL that loses; merging every partial overlap. Reason: with
  `URL` enabled the operator asked for URLs to be replaced, and a URL that loses an overlap
  forwards its other values, which slice 14's filter no longer reports.

### Documentation

- `docs/usage.md`, §6.1, the forms each rule recognises:
  - **US SSN** with hyphens anywhere. Without hyphens, in a text that names one of the keywords,
    anywhere in that text, before or after the number: a table whose header says `SSN`, a
    keyword on the line before. Every plausible nine-digit number of such a text is replaced,
    so an order number or a Spanish mobile written without spaces in it becomes `NATIONAL_ID`.
    The keyword must be in the same text: a bare number as the value of an `ssn` key in tool
    arguments is not found.
  - **PEM private keys**: also a key without END line whose base64 follows its BEGIN line on
    the same line, joined with spaces, tabs or nothing; it runs while each chunk follows a full
    line of 64 characters, so the word after it is kept unless the last chunk has 64 or more.
  - **URL**: replaced whole, together with anything that overlaps it: an email, a token or
    credentials inside it, a dictionary term inside it, and a value that starts inside it and
    goes on after it (a card or a phone number written with spaces after the last `/`). Remove
    the two sentences on partial overlaps and dictionary terms.
- `docs/plan/slice-14-rule-gaps.md`: a "Changed in slice 25" note under decisions 2, 4 and 5,
  and under its US SSN, URL and PEM sections, pointing here.
- `docs/plan/README.md`, shared test data: the US SSN row says `078051120` in a text that names
  the keyword `SSN`.
- Backlog §9: remove the three gaps this slice closes from the first "Still open" list. The
  "Cut into slice 25" note and §18 "JSON numbers" were added with this file.
- `CHANGELOG.md`, under `Unreleased`:
  - `Fixed`: with `URL` enabled, a URL that held a dictionary term, or that a value overlapped
    in part, was sent with every other value inside it, an email included; a US SSN without
    hyphens was sent when its keyword was not right before it on the same line (a table whose
    header says `SSN`); a PEM private key without END line whose base64 followed its BEGIN line
    on the same line was sent whole.
  - `Changed`: with `URL` enabled, a URL is replaced together with every span that overlaps it;
    in a text that names an SSN keyword, every plausible nine-digit number is replaced as
    `NATIONAL_ID`.

## Tests

Synthetic values only: the shared test data, `Globex` from a dictionary, `ana.lopez@example.org`.
Build PEM keys at run time from the `PEM_BEGIN` and `PEM_END` helpers of `test_rules.py` and
repeated base64 (`"QUJD" * 16` is a 64-character chunk), never as a literal key. Write
non-ASCII characters with `\u` escapes.

### Changed by decision 2 (slice 14 expectations replaced)

In `test_rules.py`, `SSN (2024): 078051120`, `SSN\n078051120` and `SSN` followed by 26 spaces and
`078051120` move from `test_bare_nine_digits_without_a_keyword_right_before_are_not_a_national_id`
to the test that finds the number; the other cases stay. Rename the test to say that the
number needs a keyword in the same text. `test_each_bare_ssn_needs_its_own_keyword` becomes a
test that `SSNs: 078051120, 219099999` gives both numbers. No other existing expectation
changes.

### New tests

`test_resolve.py` (`absorb_overlaps`)

- A rule span inside a URL, a dictionary span inside a URL, a span that starts inside a URL and
  ends after it, and one that starts before it and ends inside it: one `URL` span over the
  group.
- A chain: a URL, a span overlapping it and a third overlapping only the second give one span
  over all three.
- Spans that only touch a URL, and groups without a URL, are returned unchanged.
- The anchor that covers the group is returned unchanged, its link kept; a new span has no link
  and the anchor's score, source and priority; with two URLs in one group, the anchor is the
  first in the resolution order.
- Empty spans are dropped.
- property: the output does not depend on the order of the input.
- property: no output span of the type overlaps another output span; every position covered by
  an input span of a group with a URL is covered by exactly one output span of the type, and
  every input span of a group without one is in the output.

`test_engine.py`

- With rules including `URL` and a dictionary alias `Globex`: the reproduction's first URL text
  gives `See [URL_1] now`, `analyze` reports one `URL` span with the rule's score, and `restore`
  gives the text back.
- `https://crm.example.com/[PERSON_1]/x`: the URL pattern stops before `]`, so the URL and the
  literal `[PERSON_1]` overlap. The text gives `[URL_1]/x`, with one `URL` entity whose surface
  is `https://crm.example.com/[PERSON_1]` and no `LITERAL` entity, and `restore` gives the
  text back byte for byte.
- Without the `URL` rule, the same texts give what they give today.

`test_rules.py`

- Bare SSNs: the five reproduction texts (Markdown table, CSV, TSV with `078 05 1120`, keyword
  on the line before, keyword 43 characters before) give the number; a keyword after the number
  (`078051120 is the SSN`), a JSON key `"ssn"` in the text, and three numbers after one keyword
  give each number; implausible numbers (`000051120`, `666051120`, `900051120`) and ten digits
  do not; without a keyword nothing is found; `classn` and `ssnrecord` are not keywords.
- PEM without END line: a body of six 64-character chunks and a short last chunk joined with
  spaces, with tabs, with nothing, and after one space with nothing between the chunks; the same
  after a line break; `RSA PRIVATE KEY`; three chunks only. Each gives one span ending at the
  last base64 character, and a word after it (`Thanks`) is kept. A last chunk of exactly 64
  characters, and a body written as one chunk, take the next word. A chunk on the last header line of an encrypted key is not
  taken. Every existing PEM test passes unchanged.
- Linear time, under the existing 15 s bound: a BEGIN line followed by 30,000 chunks of 64
  characters; `(BEGIN + " AAAA ") * 50_000`; `"SSN " + " 078051120" * 100_000`.
- property (existing ones): pass unchanged.

Proxy tests (`test_app.py`, `test_app_anthropic.py`), both routes, `URL` enabled and the
dictionary alias `Globex`:

- The URL with a dictionary alias and an email inside, and the URL followed by `+34 612 345 678`:
  200, the upstream gets `[URL_1]` and none of the values; the answer restores the URL.
- A PEM key joined with spaces without END line, and a CSV with an `ssn` header: 200, the
  upstream gets `[SECRET_1]` and `[NATIONAL_ID_1]`.

Evaluation: every gate in `tests/eval` passes unchanged. Record in the pull request that the six
evaluation reports are the same as before.

Mutation: in turn, skip absorption, absorb only spans contained in the URL, keep the anchor's
link on a new span, group touching spans, take the last URL as anchor, search the SSN keyword
only before the number, drop the plausibility check, let a short chunk be followed by another
on the same line, take a chunk on a header line, and drop the "or it has at least 64" case after
a line break. Confirm that a test fails each time.

## Acceptance checklist

- [ ] Every row of the reproduction table behaves as the prototype column says, on both routes
      (record the counts in the pull request).
- [ ] `absorb_overlaps` groups transitively, returns groups without a URL unchanged, and does not
      depend on input order; the engine calls it before `resolve_overlaps`.
- [ ] A bare SSN is found anywhere in a text that names a keyword, and nowhere else.
- [ ] A PEM key without END line takes the chunks of its BEGIN line as specified; keys with an
      END line and every existing PEM expectation are unchanged; the scan stays linear.
- [ ] The only changed expectations are the four of decision 2.
- [ ] The six evaluation reports are unchanged.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, usage, slice 14, plan README, backlog §9 and §18, and CHANGELOG are updated
      in the same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- JSON numbers in tool arguments, tool inputs, examples and metadata (decision 4, backlog §18).
- A bare SSN as the value of an `ssn` key in structured data, or with its keyword in another
  text of the request (backlog §9).
- Propagation that extends a resolved span, and merging partial overlaps without a URL.
- The URL pattern itself (it still stops at `]`, `)`, `'`, `"`, `<`, `>` and whitespace).
- Identifiers of other countries, passports, licence plates and new secret formats (backlog §9).
- Changes to the dialects, the audit, the mapping, the configuration, the CLI or the evaluation
  corpora.
