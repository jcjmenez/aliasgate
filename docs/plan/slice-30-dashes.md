# Slice 30: values whose groups are joined by a hyphen or a dash

## Goal

The gateway finds a value whose groups are joined by a Unicode hyphen or a dash. Text copied
from PDFs, word processors and typeset pages writes the hyphen between the groups of a number as
the hyphen U+2010, as the non-breaking hyphen U+2011 that word processors insert to keep a number
on one line, or as a dash (the figure dash U+2012, the en dash U+2013, the minus sign U+2212);
full-width text writes U+FF0D. A dictionary term with a hyphen (`Ana-María López`) is written
the same ways. Today the rules accept only `-` (U+002D) and the dictionary matches only the
hyphen the term was written with, so `078–05–1120`, `4111‑1111‑1111‑1111`, `12345678‑Z` or
`Ana‑María López` is forwarded; the provider's model reads them as the plain values. Two gaps
leak with `-` itself: an IBAN written with hyphens between its groups is not found, and neither
is a card or an SSN right after a word and a hyphen, or followed by one (`SSN-078-05-1120`,
`Visa-4111111111111111`), because the rules take any hyphen next to the digits for part of a
longer number. Slice 29 left dashes out of scope.

After this slice every rule reads the Unicode hyphens as `-`, and the rules for numbers (IBAN,
card, Spanish identifiers, SSN, phone numbers) read the dashes as `-` too. An IBAN may have a
hyphen before every group. A hyphen stops a card or an SSN only where a digit is on its other
side. A hyphen or a dash in a dictionary term, in a surface that propagation searches for and in
a surface that the leak audit searches for matches any hyphen or dash, and keys read every
hyphen and dash as `-`, so a value written with two different dashes in one request is one
entity. Offsets do not change, and a value restores as written.

Measured below: a reproduction through the gateway forwards a value, whole or in part, in 488 of
600 requests on `main` (slice 29), and in 326 with the ML layer; the prototype forwards 60, and
42 with the ML layer, all of them left on purpose.

## Depends on

Slice 29 (merged; not released yet). Every earlier slice is merged.

## Decisions taken with the maintainer before implementation (2026-12-04)

1. **Which rules read the dashes.** Every rule reads the 14 Unicode hyphens as `-`. The rules for
   numbers, IBAN, card, DNI, NIE, CIF, the SSN with and without hyphens, and the phone number
   matcher, also read the 12 dashes as `-`. Rejected: every rule reading the dashes, which
   forwards nothing in the reproduction but makes an em dash glued to an address or a key part of
   it (`our team—support@example.com—for` becomes one `EMAIL` that swallows `team—` and `—for`,
   `sk-…—don't` becomes a `SECRET` that swallows `—don`), which is common in English prose and in
   text written by a model; the email rule reading neither, which leaves 48 requests instead of
   24.
2. **Terms, propagation and the audit.** A hyphen or a dash in a dictionary term or alias, in a
   surface that propagation searches for, and in a surface that the leak audit searches for,
   matches `-` and every hyphen and dash. Rejected: the rules only, which leaves the 96 requests
   whose dictionary person or organisation is written with another hyphen or dash (the ML layer
   finds those two, so with it none would be left).
3. **One entity.** `normalize_key` reads every hyphen and dash as `-` before NFKC, so
   `078-05-1120` and `078–05–1120` in one request are one entity with one placeholder, restored as
   the form seen first, as NFKC already makes one entity of a value written with U+00A0 and with
   a space. Rejected: one entity per form, which forwards nothing but shows the model two values
   where there is one.
4. **Values next to a hyphen.** The card rule, the SSN rule with hyphens and the bare SSN rule
   take a hyphen next to the value for part of a longer number only when a digit stands on its
   other side: `SSN-078-05-1120`, `Visa-4111111111111111` and `4111-1111-1111-1111-` are found,
   `1-078-05-1120` and `2024-4111111111111111` still are not. Rejected: today's lookarounds,
   which keep those leaks and, once the dashes read as `-`, would lose `Visa–4111111111111111`,
   which is found today. Cost: digit groups after a word and a hyphen
   (`Ref-1234-56-7890-1234`) become a card candidate, so the one in ten that passes the Luhn
   check is replaced, as the same code after a space already is (measured on 50,000 random such
   codes: on `main` 5,032 with a space and 0 with a hyphen; the prototype 5,024 with a hyphen).

## Decisions made while writing this spec

These follow from the decisions above or from the existing contracts. They are binding.

- **The tables.** A new core module, `dashes.py`, writes out the 14 hyphens and the 12 dashes.
  Their union is Unicode's `Pd` category (dash punctuation) without U+002D, plus U+2212 MINUS
  SIGN (category `Sm`); a hyphen is a `Pd` character whose name holds `HYPHEN`, or the Hebrew
  hyphen U+05BE HEBREW PUNCTUATION MAQAF:

  | Table | Characters |
  |---|---|
  | `HYPHENS` | U+058A, U+05BE, U+1400, U+1806, U+2010, U+2011, U+2E17, U+2E1A, U+2E40, U+2E5D, U+30A0, U+FE63, U+FF0D, U+10EAD |
  | `DASHES` | U+2012, U+2013, U+2014, U+2015, U+2212, U+2E3A, U+2E3B, U+301C, U+3030, U+FE31, U+FE32, U+FE58 |

  A test compares them with `unicodedata` of the running Python. Python 3.12 (Unicode 15.0) and
  3.13 (15.1) have the same `Pd` characters; a later Unicode that adds one fails the test, which
  is the cue to add it.
- **An IBAN with hyphens has one before every group.** The IBAN rule accepts today's form (an
  optional space before each group) or a hyphen before every group after the first four
  characters: `ES91-2100-0418-4502-0005-1332`. Rejected: an optional hyphen before each group,
  as the card rule has, which took 244 of 50,000 random UUIDs for IBANs in the prototype
  (`ea190b2a-5806-4a9d-8c31` of `ea190b2a-5806-4a9d-8c31-406deea3d685` passes the mod-97 check,
  which about one candidate in 97 does); with a hyphen before every group it took none. Random
  codes of four-character groups that start with two letters and two digits pass as often with
  hyphens as they already do with spaces (53 of 50,000 with hyphens on the prototype, 54 with
  spaces on `main`).
- **The soft hyphen stays as written.** U+00AD is a format character (`Cf`), invisible unless a
  line breaks at it. Read as `-` it would fix the numbers of its 36 requests, but not a soft
  hyphen inside a word without a hyphen (`Ló­pez`), which needs the character removed rather than
  replaced. It belongs with the zero-width space, the word joiner and the other invisible
  characters, in backlog §16.
- **Where the tables apply in the rules.** `RuleDetector.detect` reads the text once with every
  Unicode space as a space and every hyphen as `-`, and once more with every dash as `-` too,
  one character for one, so spans keep their offsets. The patterns, the checksums, the shortener
  and the phone number matcher read the translated text; the surface is taken from the text as
  written.
- **`terms.term_body`** writes `-` and every hyphen and dash of a token as one character class
  that matches all of them. The dictionary builds its patterns with `term_body` instead of its
  own copy, so terms, propagation, the candidates of name linking and both searches of the audit
  share it.
- **The audit's folded text does not change.** The audit also searches each entity's key in the
  NFKC-normalised, case-folded text (architecture §8). Keys now hold `-` where the surface had any
  hyphen or dash, and `term_body` of the key matches any of them, so the folded text needs no
  translation of its own.
- **Dictionary entries.** Two entries, or an entry and one of its aliases, that differ only in
  their hyphens and dashes now have the same key. Two such entries are the same term (the same
  entry twice is kept once; with two types it is an error, as today), and such an alias repeats
  its term, which is an error at start-up, as an alias that differs only in case already is. A
  dictionary that loaded on 0.14.0 with such an alias no longer loads; the alias added nothing,
  since the term now matches it.
- **The allow list** reads hyphens and dashes as `-` through `normalize_key`: allowing `Norte-Sur`
  also drops `Norte–Sur`.
- **Name linking.** `names.py` splits a hyphenated name token on `-`, U+2010 and U+2011 since
  slice 17; that does not change.
- **Restoration** does not change. A value restores as its entity's canonical surface, the form
  seen first.
- **Cost.** One more `str.translate` of each text in the rules; a term pattern holds a character
  class where it held `\-`.
- **No text in errors or logs.** Nothing new raises or logs.

## Found while specifying (prototype of 2026-12-04, outside the repository, synthetic data)

Reproduction through the gateway, in process, with mocked upstreams, on both routes
(`gpt-4.1-mini`, `claude-sonnet-5-5`). A dictionary held `Ana-María López` (`PERSON`) and
`Logística Norte-Sur S.L.` (`ORG`); the rules had their defaults. Ten values, the SSN
`078-05-1120`, the card `4111-1111-1111-1111`, the IBAN `ES91-2100-0418-4502-0005-1332`, the DNI
`12345678-Z`, the NIE `X-1234567-L`, the CIF `A-58818501`, the phone number `+34-612-345-678`,
the person, the organisation and `ana-maría.lópez@example.org`, were each written in fifteen
ways and sent once as a tool result (OpenAI `tool` message content, Anthropic `tool_result`
content) and once as the user message: 600 requests. A value counted as forwarded when the
upstream body, read with JSON escapes, character references and percent escapes decoded and with
every whitespace, hyphen, dash and soft hyphen removed, still held a fragment that identifies it:
its digits, `anamaría`, `nortesur`, or the part of the email before the dash right before the
placeholder (`ana–[EMAIL_1]`).

| Written as | Example | `main` | `main` with ML | Prototype | Prototype with ML |
|---|---|---|---|---|---|
| `-` | `ES91-2100-0418-…` | 4 of 40 | 4 | 0 | 0 |
| Hyphen U+2010 | `078‐05‐1120` | 36 | 28 | 0 | 0 |
| Non-breaking hyphen U+2011 | `4111‑1111‑1111‑1111` | 36 | 22 | 0 | 0 |
| Figure dash U+2012 | `078‒05‒1120` | 36 | 28 | 4 | 4 |
| En dash U+2013 | `12345678–Z` | 36 | 24 | 4 | 4 |
| Em dash U+2014 | `X—1234567—L` | 36 | 24 | 4 | 0 |
| Minus sign U+2212 | `A−58818501` | 36 | 24 | 4 | 4 |
| Small hyphen-minus U+FE63 | `+34﹣612﹣345﹣678` | 40 | 26 | 0 | 0 |
| Full-width hyphen-minus U+FF0D | `Ana－María López` | 36 | 22 | 0 | 0 |
| Named reference | `078&ndash;05&ndash;1120` | 36 | 20 | 4 | 4 |
| Decimal reference | `078&#8209;05&#8209;1120` | 36 | 18 | 0 | 0 |
| JSON escape in a JSON document | `{"contact": "078‑05‑1120"}` | 36 | 24 | 0 | 0 |
| Glued to a word, `-` | `Ref-078-05-1120-ok` | 12 | 12 | 0 | 0 |
| Glued to a word, en dash | `Ref–078–05–1120–ok` | 36 | 28 | 4 | 4 |
| Soft hyphen U+00AD | `078­05­1120` | 36 | 22 | 36 | 22 |
| **Total** | | **488 of 600** | **326** | **60** | **42** |

Each row is 40 requests: ten values, both routes, as a tool result and pasted. Every row
forwarded by the prototype but the last is the email written with a dash: its rule reads only
the hyphens (decision 1), so the part before the dash is sent (`ana–[EMAIL_1]`); with the ML
layer, the em dash version is found whole. The last row is the soft hyphen, which this slice
leaves as written. On `main`, the phone number matcher already accepts every hyphen and dash but
U+FE63, the dictionary and the rules find nothing written with another dash, and the IBAN is not
found with any hyphen, `-` included. The ML layer finds the person and the organisation in
every row, and some Spanish identifiers.

Other findings:

- **The existing suite.** All 3260 tests pass on the prototype unchanged.
- **The evaluation corpora** hold no hyphen or dash other than `-` (0 in every file) and 5,621
  of `-`; the six evaluation reports are identical on the prototype.
- **Prose.** With the prototype, `our team—support@example.com—for` keeps its em dashes and
  `Escríbeme —ana@example.com— cuando quieras` its Spanish dashes: only the address is replaced,
  as on `main`. `Pages 12–34` and `Range 2019–2024` are not replaced.
- **Phone numbers** written with any hyphen or dash are found by the prototype, U+FE63 included.

## Decisions made while implementing

- **The Hebrew maqaf.** The test that checks the names found that U+05BE HEBREW PUNCTUATION
  MAQAF, the Hebrew hyphen, has no `HYPHEN` in its name. It stays among the hyphens, and the rule
  of the tables above names it.
- **A bare SSN before a dash and a digit.** The mutation that has the bare SSN rule read the text
  with the dashes as written survived the listed tests, so `078051120–5` was added to the cases
  that are not found, with `078–05–1120–5` for the SSN rule with hyphens.

## Dependencies to add

None.

## Files

| File | Action |
|---|---|
| `src/aliasgate/dashes.py` | create: the tables, the character class, `hyphen_minus` |
| `src/aliasgate/detectors/rules.py` | change: hyphens and dashes read as `-`; IBAN form with hyphens; card and SSN lookarounds |
| `src/aliasgate/terms.py` | change: `term_body` matches any hyphen or dash |
| `src/aliasgate/detectors/dictionary.py` | change: patterns built with `term_body` |
| `src/aliasgate/mapping.py` | change: `normalize_key` reads hyphens and dashes as `-` |
| `src/aliasgate/audit.py` | change: docstring of `_fold` |
| `tests/test_dashes.py`, `tests/proxy/test_app_dashes.py` | create |
| `tests/detectors/test_rules.py`, `tests/test_terms.py`, `tests/detectors/test_dictionary.py`, `tests/test_mapping.py`, `tests/test_engine.py`, `tests/test_audit.py` | change: new tests |
| `docs/architecture.md` | change: §1, §3.2, §4.2, §4.3, §8, §10 |
| `docs/usage.md` | change: §5, §6.1, §7, §9 |
| `docs/threat-model.md` | change: risks 1 and 9 |
| `docs/plan/README.md`, `docs/plan/backlog.md`, `README.md` | change: status, backlog §9 and §16 |
| `CHANGELOG.md` | change: `Unreleased` entries |

The engine, the decoded form, the dialects, the restorers, the proxy, the configuration, the
metrics, name linking and the evaluation corpora do not change.

## Specification

Read slice 29's "Rules" section and architecture §3.2, §4.2 and §8 before starting.

### Hyphens and dashes (`dashes.py`)

A core module without dependencies:

```python
HYPHENS: Final[str]       # the 14 hyphens of the table, in code point order
DASHES: Final[str]        # the 12 dashes of the table, in code point order
ANY_HYPHEN: Final[str]    # a regular expression character class: "-" and every hyphen and dash

def hyphen_minus(text: str) -> str:
    """The text with every hyphen and dash replaced by "-", one character for one."""
```

### Rules (`detectors/rules.py`)

- `detect` translates the text once with the 16 spaces of slice 29 to U+0020 and the hyphens to
  `-`, and once more with the dashes to `-` as well. The rules of `IBAN`, `CREDIT_CARD`,
  `NATIONAL_ID` and `TAX_ID`, the bare SSN rule and the phone number matcher run on the second;
  the rules of `EMAIL`, `IP_ADDRESS`, `URL` and `SECRET` and the PEM scan run on the first. The
  SSN keyword is searched in the first. Both have the length of the text.
- IBAN: `(?<![A-Za-z0-9])[A-Za-z]{2}\d{2}` followed by either today's groups,
  `(?:[ ]?[A-Za-z0-9]{4}){2,7}(?:[ ]?[A-Za-z0-9]{1,3})?`, or the same groups each after a
  hyphen, `(?:-[A-Za-z0-9]{4}){2,7}(?:-[A-Za-z0-9]{1,3})?`, then `(?![A-Za-z0-9])`. The shortener
  drops the last group after a space or a hyphen.
- Card: `(?<!\d)(?<!\d-)\d(?:[ -]?\d){12,18}(?!-?\d)`.
- SSN with hyphens: `(?<!\d)(?<!\d-)\d{3}-\d{2}-\d{4}(?!-?\d)`.
- Bare SSN: `(?<!\d)\d{3}[ ]?\d{2}[ ]?\d{4}(?!-?\d)` (the lookbehind does not change).
- The docstrings of `detect` and `RuleDetector` name the hyphens and the dashes.

### Terms (`terms.py`) and the dictionary (`detectors/dictionary.py`)

- `term_body(surface)`: each character of a token that is `-` or in `HYPHENS` or `DASHES` becomes
  `ANY_HYPHEN`; every other character is escaped as today. The docstrings of `term_body` and
  `build_term_pattern` say so.
- The dictionary's `_body` is removed; its combined pattern and the fallback of `_surface_of` use
  `term_body`. The class docstring names hyphens.

### Keys (`mapping.py`) and the audit (`audit.py`)

- `normalize_key(surface)`: `hyphen_minus`, then NFKC, case folding, whitespace runs collapsed to
  one space, stripped. The docstring says so.
- `audit._fold` does not change; its docstring says that the key's pattern matches any hyphen or
  dash, so the folded text keeps them as written.

### Architecture (`docs/architecture.md`)

- §1, the core row: `dashes`.
- §3.2, after the paragraph on spaces: every rule reads the Unicode hyphens as `-`, and the rules
  for numbers read the dashes as `-` too; an IBAN may have a hyphen before every group; a hyphen
  next to a card or an SSN stops it only with a digit on its other side (slice 30).
- §4.2: the comment of `normalize_key` starts with "every hyphen and dash read as `-`"; one
  sentence on the consequence (`078-05-1120` and `078–05–1120` are one entity).
- §4.3 step 3: `build_term_pattern` writes `-` and every hyphen and dash of a token as one
  character class.
- §8, the audit row: unchanged in substance; "the propagation pattern of §4.3 step 3" already
  covers the hyphens.
- §10, a new row. Decision: every rule reads the Unicode hyphens as `-`, the rules for numbers
  the dashes too; terms, propagation and the audit match any hyphen or dash; keys read them as
  `-`; an IBAN has a hyphen before every group or none; a hyphen stops a card or an SSN only next
  to a digit (slice 30). Rejected: every rule reading the dashes; the rules only; one entity per
  form; an optional hyphen before each IBAN group. Reason: a dash glued to a word is punctuation
  in prose, between digit groups it is a separator; the dictionary's terms are the operator's
  own list; the same value should be one entity; the optional form took one UUID in 200 for an
  IBAN.

### Documentation

- `docs/usage.md` §5: a term matches with any whitespace between its words and any hyphen or dash
  where it has one; the allow list's normalisation reads hyphens and dashes as `-`; an alias that
  differs from its term only in its hyphens or dashes is an error.
- `docs/usage.md` §6.1: an IBAN with a hyphen before every group; after the paragraph on spaces,
  a paragraph: wherever a rule for numbers accepts a hyphen, it accepts any Unicode hyphen or
  dash (examples), and an email any Unicode hyphen but not a dash; a card or an SSN may follow a
  word and a hyphen (`SSN-078-05-1120`).
- `docs/usage.md` §7: a bullet: hyphen variants merge, `078-05-1120` and `078–05–1120` are one
  entity restored as the form seen first.
- `docs/usage.md` §9: the audit finds a value written with another hyphen or dash.
- `docs/threat-model.md` risk 1: replace "groups separated by a dash other than `-`" by what this
  slice leaves: a soft hyphen or another invisible character inside a value, and the part of an
  email before a dash (not a hyphen) inside it. Risk 9: "written plainly, with another hyphen or
  dash, with JSON escapes, …".
- Backlog §9: a note that slice 30 added the IBAN with hyphens and the card and SSN after a word
  and a hyphen. Backlog §16: a note on this slice; still open: invisible characters inside a value
  (the soft hyphen U+00AD, the zero-width space U+200B, the word joiner U+2060, U+FEFF), an
  email with a dash inside it, and digits of other scripts (full-width `０７８`).
- `CHANGELOG.md`, under `Unreleased`: `Fixed`, the leaks (dashes and Unicode hyphens between the
  groups of a number, the IBAN with hyphens, a card or an SSN next to a word and a hyphen, a
  dictionary term written with another hyphen or dash, the audit); `Changed`, one entity for a
  value written with different hyphens or dashes, the alias that differs only in them is an
  error, and digit groups after a word and a hyphen can be replaced as a card.

## Tests

Synthetic values only: the values of the reproduction, `example.org` and `example.com` emails.

### Changed by this slice

None. Every existing test passes unchanged; a failing one is a contradiction to report, not an
expectation to edit.

### New tests

`test_dashes.py`

- The union of `HYPHENS` and `DASHES` is the `Pd` characters of `unicodedata` without U+002D,
  plus U+2212; the two are disjoint and hold no repeated character; every character of
  `HYPHENS` but U+05BE (the maqaf) has `HYPHEN` in its name and none of `DASHES` has.
- `hyphen_minus` turns each of the 26 characters into `-` and leaves `-`, U+00AD, `_`, `~` and
  letters unchanged.
- `ANY_HYPHEN` matches `-` and each of the 26 characters, and not U+00AD, `_` or a space.
- property: `hyphen_minus(text)` has the length of `text` and differs from it exactly where
  `text` holds a hyphen or a dash.

`detectors/test_rules.py`

- Each of the 26 characters between the groups of `078-05-1120`, `4111-1111-1111-1111`,
  `ES91-2100-0418-4502-0005-1332` and `+34-612-345-678`, before the letter of `12345678-Z`, in
  both places of `X-1234567-L` and after the letter of `A-58818501` gives the span that `-`
  gives.
- An email with U+2010, U+2011 or U+FF0D in its local part is found whole; with an en dash or an
  em dash, from the character after the dash.
- `our team—support@example.com—for more` gives the span of `support@example.com`;
  `sk-` and 24 letters followed by `—don't` gives a `SECRET` that ends before the em dash.
- The IBAN with a hyphen before every group is found; `ES91 2100-0418-4502-0005-1332` (mixed) is
  not; `ea190b2a-5806-4a9d-8c31-406deea3d685` holds no `IBAN`; `Ref-ES91-2100-…-1332-ok` gives
  the IBAN alone.
- `SSN-078-05-1120`, `Visa-4111111111111111`, `4111-1111-1111-1111-`, `Visa–4111111111111111` and
  `078-05-1120-ok` are found; `1-078-05-1120`, `078-05-1120-5` and `2024-4111111111111111` are
  not, nor is `078–05–1120–5`. With an SSN keyword in the text, `078051120-ok` and
  `078051120–ok` are found and `078051120-5` and `078051120–5` are not.
- `Pages 12–34` and `Range 2019–2024` give no span.
- property: a text built from the reproduction's values written with `-`, words, spaces and
  punctuation gives the same spans of every type but `EMAIL` and `SECRET` when each `-` is
  replaced by any hyphen or dash, and the same spans of every type when it is replaced by any
  hyphen. Check that the generator reaches each value with a replaced `-`.

`test_terms.py`

- `build_term_pattern("Ana-María López")` matches `Ana‑María López`, `ana–maría lópez` and
  `Ana−María  López`, and not `AnaMaría López`, `Ana María López` or `Ana­María López` (soft
  hyphen).
- A surface written with an en dash matches the same surface with `-`.

`detectors/test_dictionary.py`

- `Logística Norte-Sur S.L.` is found written with U+2011, U+2013 and U+FF0D, with the span, type
  and link it has with `-`.
- An alias that differs from its term only in a dash raises `ValueError` naming the entry; two
  entries that differ only in a dash, with one type, give one term; with two types, raise.

`test_mapping.py`

- `normalize_key` gives `078-05-1120` for `078` + each of the 26 characters + `05` + the same +
  `1120`; U+00AD stays.

`test_engine.py`

- `SSN 078-05-1120` and `ssn 078–05–1120` in two texts become `[NATIONAL_ID_1]` in both, and
  the mapping restores `078-05-1120` for it.
- The dictionary person written with U+2011 in one text and with `-` in another: one placeholder.
- A person that a fake contextual detector finds as `Jean-Pierre Dupont` in one text is replaced
  by propagation where another text writes `Jean‑Pierre Dupont`, with the same entity.
- The allow list `Norte-Sur` drops a detection of `Norte–Sur`.

`test_audit.py`

- An entity `Ana-María López` written with U+2011 or U+2013 in a field the gateway does not read
  is reported; an entity detected as `078–05–1120` is reported where an unread field holds
  `078-05-1120`; the same fields without them are not.

`tests/proxy/test_app_dashes.py`, both routes:

- Each row of the reproduction table for each value, as a tool result and pasted: the value does
  not reach the upstream in any form, and the answer restores it, except the email written with
  a dash (U+2012, U+2013, U+2014, U+2212, `&ndash;`, glued with an en dash) and the soft hyphen
  row but the phone number, which are recorded as forwarded.
- The audit: an unknown top-level `x_note` holding `Ana–María López`, with `Ana-María López` in
  the user message, is rejected with 500 `leak_audit_failed`.
- The ML rows, `ml`-marked: the person and the SSN of each row but the soft hyphen with the ML
  layer on.

Mutation: in turn, read only U+2011 as a hyphen; give the email rule the dashes; make the number
rules read only the hyphens; drop the character class from `term_body`; keep the dictionary's own
`_body`; drop `hyphen_minus` from `normalize_key`; restore the old card lookbehind, the old SSN
lookahead and the old bare SSN lookahead; give the IBAN an optional hyphen before each group;
drop the IBAN form with hyphens. Confirm that a test fails each time.

## Acceptance checklist

- [ ] Every row of the reproduction table is replaced on both routes, as a tool result and
      pasted, with and without ML, but the requests that decision 1 and the soft hyphen leave
      (record the counts in the pull request).
- [ ] Every existing test passes unchanged; `main`'s tests run against the new code pass.
- [ ] The six evaluation reports are identical to `main`'s.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, usage, threat model, plan README, backlog §9 and §16 and CHANGELOG are updated
      in the same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- The soft hyphen U+00AD and other invisible characters inside a value (U+200B, U+200C, U+200D,
  U+2060, U+FEFF).
- The part of an email before a dash (not a hyphen) inside it.
- Splitting person names on dashes (`names.py` splits on `-`, U+2010 and U+2011).
- Digits of other scripts (full-width `０７８－０５－１１２０`), which the checksums reject.
- Checking an IBAN's country code and length.
- A bare SSN as the value of an `ssn` key in tool-call arguments (backlog §9).
