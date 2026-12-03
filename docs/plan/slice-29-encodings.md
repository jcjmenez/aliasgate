# Slice 29: values written with percent-encoding, HTML character references or Unicode spaces

## Goal

The gateway finds a value written with percent-encoding or HTML character references, and a
value whose groups are separated by a Unicode space. A tool that fetches a web page returns HTML,
where `é` is often `&eacute;` or `&#233;`, `@` is `&#64;` in addresses hidden from spammers, and
a space is `&nbsp;`; a link carries its query string percent-encoded
(`?email=ana.lopez%40example.org`, `?who=Jos%C3%A9%20P%C3%A9rez`), and a form writes a space as
`+`. Bank statements and documents copied from the web separate the groups of an IBAN or a
phone number with a no-break space (U+00A0), a narrow no-break space (U+202F) or a thin space
(U+2009). Today the detectors read all of these as plain characters, so the value is not found
and is forwarded; the provider's model reads them without effort. Slice 28 left these
encodings open in backlog §16.

After this slice the decoded form of slice 28 also decodes percent escapes and HTML character
references, level after level together with JSON escapes, and reads a `+` as a space where a
level is percent-encoded. A value found in it is replaced whole in the text as written and gets
the decoded surface, so `?email=ana.lopez%40example.org` becomes `?email=[EMAIL_1]` and the
answer restores `ana.lopez@example.org`. The rules read every Unicode space as a space. The leak
audit, which searches decoded forms since slice 28, finds these values too. A text without `\`,
`%` or `&` is decoded as today, and a text with them but nothing that decodes is processed as
today.

Measured below: a reproduction through the gateway forwards a value, whole or in part, in 252
of 336 requests on v0.14.0, and in 244 with the ML layer; the prototype forwards 8.

## Depends on

Slice 28 (v0.14.0 released). Every earlier slice is merged.

## Decisions taken with the maintainer before implementation (2026-12-03)

1. **Percent-encoding and HTML character references.** The decoded form decodes `%XX` escapes
   (the bytes of a valid UTF-8 sequence as one character, any other byte as Windows-1252) and
   HTML character references: named ones from the HTML5 list written with their `;`, decimal
   (`&#233;`) and hexadecimal (`&#xE9;`) ones with or without `;`. Rejected: percent-encoding
   only, which leaves the 120 requests of the reproduction that carry HTML references (the
   decision was put to the maintainer with this count understated as 84); adding
   quoted-printable (`=C3=A9`), base64 or the escapes of programming languages (`\x41`), which
   would give a second form to almost any text with an `=` followed by two hexadecimal digits
   (code, colours such as `=FF0000`) or with a long run of letters, and run the ML layer twice
   on it.
2. **A `+` is a space only in a percent-encoded level.** A level that holds a percent escape
   also decodes a `+` that stands between two letters or digits (or before a percent escape) to
   a space, as forms write it (`?who=Jos%C3%A9+P%C3%A9rez`). Rejected: never, which leaves the
   20 requests whose value is written with `+` in a query string; also in a level that holds an
   `=`, which would read base64 secrets and PEM blocks, which hold both `+` and `=`, as words
   and restore them with spaces.
3. **The rules read every Unicode space as a space.** Before the rules run, each character of
   Unicode's `Zs` category other than U+0020 (16 characters, U+00A0, U+202F and U+2009
   included) is read as U+0020. Offsets do not change, and a span's surface is taken from the
   text, so the value restores as written. Rejected: a slice of its own, which leaves the
   IBAN, phone and card numbers of the reproduction separated by such spaces, and every IBAN
   written with `&nbsp;`, which decodes to U+00A0.
4. **The decoded surface**, as in slice 28: a value found through a percent escape or a
   character reference gets the decoded text of its range as its surface, so the answer
   restores `ana.lopez@example.org` and the value written plainly and encoded is one entity.
   Two exceptions keep their range as written: a `LITERAL`, as in slice 28, and a `URL`, whose
   percent escapes and character references are part of what it means (`a%2Fb` is not `a/b`,
   `50%25` is not `50%`); its JSON escapes are still decoded. Rejected: the surface as written,
   which restores `Jos%C3%A9%20P%C3%A9rez` into prose and gives the two forms of a value two
   placeholders.

## Decisions made while writing this spec

These follow from the decisions above or from the existing contracts. They are binding.

- **One decoded form.** Each level of `escapes.decode` decodes JSON escapes, percent escapes
  and character references in one pass, left to right, so nested and mixed encodings decode
  level after level within the same `MAX_LEVELS` (8): `%2540` and `&amp;#64;` give `@` in two
  levels, `%5Cu00e9` and `\u0026eacute;` give `é` in two. Rejected: a decoded form per
  encoding, which would run every detector, the ML layer included, up to four times on a text.
- **What stays as written.** A `%` not followed by two hexadecimal digits (`50%`, `%G1`); a
  byte that is neither part of a valid UTF-8 sequence nor defined in Windows-1252 (`%81`,
  `%8D`, `%8F`, `%90`, `%9D`); a named reference without its `;` (`&copy=2` in a query string,
  `AT&T`, `&eacute`), one not in the HTML5 list (`&foo;`), and one that stands for two
  characters (`&NotEqualTilde;`); a numeric reference to 0, to a surrogate or above U+10FFFF.
  A numeric reference from 0x80 to 0x9F is read as Windows-1252, as HTML reads it (`&#128;` is
  `€`), where that code page defines one, and as its code point otherwise.
- **Each sequence is one character.** A percent sequence of a UTF-8 character (`%C3%A9`, up to
  12 characters for four bytes), a character reference, a `+` read as a space and a JSON escape
  each become one character of the decoded form and come from one range of the text, as in
  slice 28; `original` and `inside_escape` keep their meaning.
- **The `+` rule is decided per level.** A level that holds `%` followed by two hexadecimal
  digits reads each `+` that follows a letter or digit and precedes a letter, a digit or a
  percent escape as a space. A `+` that a percent escape decodes to (`%2B`) is a `+` of the
  next level, which reads it again by the same rule. A `+` at the start of a value
  (`+34%20612%20345%20678`, as JavaScript's `encodeURI` writes it) stays a `+`.
- **Surfaces are decoded on their own range**, as in slice 28. A value whose range holds no
  percent escape keeps its `+`: in `?who=Ana+Ruiz&mail=ana%40example.org` the dictionary term
  `Ana Ruiz`, found in the decoded form, gets the surface `Ana+Ruiz`, so it is replaced and
  restored as written, with its own placeholder.
- **`decode(text, *, json_only=False)`.** With `json_only=True` a level decodes JSON escapes
  only, as in slice 28; the engine uses it for the surface of a `URL` span.
- **When decoding is tried.** A text, a level or a surface range is decoded only when it holds
  `\`, `%` or `&`; any other text is its own decoded form at the cost of one search per
  character class. A text with these characters and nothing that decodes is its own decoded
  form, so the engine processes it as before slice 29.
- **Where it applies.** Everywhere slice 28's decoded form applies: detection, surfaces, name
  linking, propagation and the leak audit, for every text and label slot. The dialects, the
  mapping, the restorers and the proxy do not change.
- **Unicode spaces in the rules** apply to every rule: the regular expressions, the checksums
  and the phone number matcher read the text with those spaces replaced by U+0020. The
  dictionary already matches them (its patterns join words with `\s+`), and so do propagation
  and the audit. The table of the 16 characters is written out in `rules.py`; a test compares it
  with Unicode's `Zs` category of the running Python.
- **Placeholders written with encodings** (`%5BPERSON_1%5D`, `&#91;PERSON_1&#93;`), which the
  literal detector finds in the decoded form, become `LITERAL`s that restore byte for byte, as
  slice 28 does for `[PERSON\u005f1]`.
- **Restoration** does not change. A restored value written into a URL or an HTML page that
  the model echoes is not re-encoded: `?who=[PERSON_1]` restores to `?who=José Pérez`.
- **Cost.** Detection runs twice, the ML layer included, on a text that decodes: an HTML page or
  a text with percent-encoded links. Decoding stays linear in the text's length per level.
- **No text in errors or logs.** `escapes.py` raises nothing and logs nothing.

## Found while specifying (prototype of 2026-12-03, outside the repository, synthetic data)

Reproduction through the gateway, in process, with mocked upstreams, on both routes
(`gpt-4.1-mini`, `claude-sonnet-5-5`). A dictionary held `José Pérez` (`PERSON`),
`Ibérica Logística S.L.` (`ORG`) and `Proyecto Águila` (`PROJECT`); the rules had their
defaults. Seven values, the person, the organisation, `maría.núñez@example.org`,
`ES91 2100 0418 4502 0005 1332`, `+34 612 345 678`, `12345678Z` and `4111 1111 1111 1111`, were
each written in twelve ways and sent once as a tool result (OpenAI `tool` message content,
Anthropic `tool_result` content) and once as the user message: 336 requests. A value counted
as forwarded when the upstream body, read with JSON escapes, percent escapes (with `+` as a
space) and character references decoded and Unicode spaces as spaces, still held it or a
fragment that identifies it (`maría.n`, `Pérez`, the IBAN's digits).

| Written as | Example | v0.14.0 | v0.14.0 with ML | Prototype, with and without ML |
|---|---|---|---|---|
| Percent-encoded in a query string | `?who=Jos%C3%A9%20P%C3%A9rez` | 24 of 28 | 24 | 0 |
| Form-encoded, spaces as `+` | `?who=Jos%C3%A9+P%C3%A9rez` | 24 | 24 | 8 |
| Percent-encoded twice | `?next=%2Fform%3Fwho%3DJos%25C3%25A9…` | 28 | 28 | 0 |
| Named references, `&nbsp;` for spaces | `Jos&eacute;&nbsp;P&eacute;rez` | 24 | 20 | 0 |
| Decimal references | `mar&#237;a&#46;n&#250;&#241;ez&#64;example&#46;org` | 24 | 24 | 0 |
| Hexadecimal references | `Jos&#xe9;&#x20;P&#xe9;rez` | 24 | 24 | 0 |
| References escaped again, in an attribute | `title="Jos&amp;#233;&amp;#32;…"` | 24 | 24 | 0 |
| No-break spaces (U+00A0) | `ES91 2100 …` with U+00A0 | 8 | 8 | 0 |
| Narrow no-break spaces (U+202F) | `+34 612 345 678` with U+202F | 12 | 12 | 0 |
| Thin spaces (U+2009) | `4111 1111 …` with U+2009 | 12 | 12 | 0 |
| Named references in a JSON document | `{"html": "<td>Jos&eacute;&nbsp;P&eacute;rez</td>"}` | 24 | 20 | 0 |
| Percent-encoded in a JSON document | `{"url": "https://example.com/?q=Jos%C3%A9%20P%C3%A9rez"}` | 24 | 24 | 0 |
| **Total** | | **252 of 336** | **244** | **8** |

Each row is 28 requests: seven values, both routes, as a tool result and pasted. The DNI holds
no character that these encodings change, so it is replaced in every row but the one encoded
twice, where it follows `%3D` and the `D` breaks its word boundary. The eight left by the
prototype are the IBAN and the card
written with `+` in a query string that holds no percent escape (`?who=ES91+2100+0418+…`),
which decision 2 leaves as written. With the ML layer, v0.14.0 replaces the person written with
named references, in the page and in the JSON document; nothing else.

Other findings:

- **Spaces alone.** Without any encoding, an IBAN separated by U+00A0 or U+202F and a phone
  number or a card separated by U+202F or U+2009 are forwarded by v0.14.0: the IBAN and card
  rules accept only U+0020 between groups, and the phone number matcher accepts U+00A0 but not
  U+202F or U+2009. The dictionary already matches a term written with any of them.
- **URL surfaces.** With the `URL` type enabled, the prototype's first version gave a URL the
  decoded surface, so `https://example.com/a%2Fb?c=50%25&d=1` restored as
  `https://example.com/a/b?c=50%&d=1`, a different and invalid URL; v0.14.0 restores it as
  written. Decision 4 keeps a URL's percent escapes and references as written.
- **The existing suite.** Against the prototype, all 2972 tests pass unchanged, with and
  without the `+` rule. One property of slice 28 is no longer true in general and is changed
  below: `decode` of the body of `json.dumps(text)` gives `text` back only when `text` holds no
  percent escape or character reference.
- **The evaluation corpora** hold no percent escape, no character reference and no Unicode
  space other than U+0020 (0 in every file), so the six evaluation reports cannot change.
- **Cost** (prototype, pure Python): a 1 MB HTML table full of references and percent-encoded
  links decodes in 55 ms; 1 MB of prose with `&` and `%` and nothing to decode is checked in
  23 ms; a `%25` chain and an `&amp;` chain 10,000 levels deep stop after eight in 4 ms.

## Decisions made while implementing

- **One expression per kind of level.** `escapes.py` compiles three patterns with named groups:
  JSON escapes only (`json_only`), JSON escapes and encodings, and the same with the `+` rule.
  Each level picks one by whether it holds a percent escape, and `_characters` dispatches on
  `match.lastgroup`. A match yields a list of characters, since a run of percent escapes holds
  one per UTF-8 sequence; every character still comes from one range of the level, so
  `_Level`, `original` and `inside_escape` are unchanged.
- **Windows-1252 through the codec.** A byte outside a valid UTF-8 sequence, and a numeric
  reference from 0x80 to 0x9F, are read with Python's `cp1252` codec; the five bytes it leaves
  undefined stay as written for a percent escape and give their own code point for a numeric
  reference, as HTML does.
- **The `+` rule reads the level as written.** Its lookbehind sees the characters of the
  level, so a `+` right after a percent escape whose last digit is a letter or digit is a space
  too: `a%20+b` decodes to `a  b`, which is how forms read it. A `+` that follows a space or an
  `=` (`+34`, `=+34`) stays.
- **Found while implementing: a value glued to an encoded occurrence of it.** The 20,000-example
  stress run of the new engine property failed on `Alice&#65;lice`. The first `Alice` is
  detected in the text as written, where `&` ends its word; decoded, the text is `AliceAlice`
  and neither occurrence has a boundary, so the second is found in no form, and once the first is
  replaced the provider reads `[PERSON_1]Alice`. Through the gateway with the dictionary,
  `José Pérez\u004aos\u00e9 Pérez` on v0.14.0, and `José Pérez&#74;os&eacute; Pérez` with this
  slice before the fix, reached the provider as `[PERSON_1]José [PERSON_1_B]` once decoded: the
  audit does not report `José`, which is no entity of its own. The engine now builds, after
  detection, the decoded form of each text with its detected spans blanked out (`_masked`, a
  NUL per character, so offsets hold) and gives it to name linking and propagation in place of
  the decoded form; detection still reads the unmasked one. Blanking only adds word
  boundaries, so it finds everything found before; all existing tests pass unchanged. Both
  examples become `[PERSON_1][PERSON_1]`. This fixes a leak of slice 28 too; it is recorded in
  the CHANGELOG and in architecture §4.6.
- **Surfaces.** `_decoded_surface` calls `decode` on every range: `decode` checks for `\`, `%`
  and `&` first, and the function runs only for texts that have a decoded form.
- **The Unicode spaces** are written in `rules.py` as code points and ranges; the test that
  compares them with `unicodedata` passes on Python 3.12 and 3.13.
- **Test sources** write the no-break, narrow no-break and thin spaces, U+201A and U+0081 as
  `\u` escapes, because Ruff rejects them as ambiguous characters (RUF001).
- **Proxy tests in one new file.** `tests/proxy/test_app_encodings.py` runs every row of the
  reproduction for every value on both routes, as a tool result and pasted, against an upstream
  that echoes the placeholders it receives, and judges what reached it with the standard
  library's decoders (`html.unescape`, `urllib.parse.unquote`, which are more lenient than the
  gateway's: named references without `;`, every `+`), JSON escapes and Unicode spaces as
  spaces. The two requests per route that decision 2 leaves are a test of their own that
  asserts they are forwarded, so that a change to the rule shows. The ML rows are an
  `ml`-marked test in the same file.
- **Tests added beyond the list:** `+` before a percent escape (`Jos%C3%A9+%C3%81lvarez`) and in
  `C++` after a percent escape; a JSON-escaped URL still decoded with `URL` enabled; `&lbrack;`
  as a placeholder bracket; a text with encodings detected as written and decoded (detector
  log); a shorter form written with references is a variant (step 2b); propagation into a
  percent-encoded and a referenced text; a value glued to an occurrence of it written with JSON
  escapes, references or percent escapes is replaced whole.
- **Measured** (2026-12-03, the reproduction of this file run against the implementation): 8 of
  336 requests forward a value, with and without ML (the IBAN and the card of the form-encoded
  row, as decision 2 says), none rejected. A detected URL restores byte for byte. The six
  evaluation reports are identical to `main`'s. `main`'s 2972 tests pass against the new code
  (the changed property included: its generator did not reach a text holding `%41`). The suite
  has 3260 tests (not `ml`) at 100% coverage, and the 38 `ml` tests pass offline.
- **Mutation:** 26 mutants, 26 killed: each item of the Tests section, plus the `+` lookbehind
  and lookahead, no four-byte UTF-8, the percent offsets off by one, a numeric reference to 0,
  numeric references from 0x80 to 0x9F read as code points, named references of two
  characters (first character kept), the decoding trigger ignoring `&` or `%`, `json_only`
  ignored, a `URL` kept wholly as written, the rules ignoring Unicode spaces, and the masked
  form missing or blanking nothing.
- **Stress:** at 20,000 examples each, the 29 property tests of `test_escapes.py`,
  `test_engine.py`, `test_audit.py`, `test_rules.py`, `test_stream.py` and the evaluation
  metrics pass. The first run found the glued occurrence above and a generator of the new
  `test_escapes.py` property that produced lone surrogates (`st.characters` now has
  `codec="utf-8"`).
- **Cost:** a 1 MB HTML table full of references and percent-encoded links decodes in 55 ms;
  1 MB of prose with `&` and `%` and nothing to decode is checked in 17 ms; `%25` and `&amp;`
  chains 10,000 levels deep stop after eight in 4 ms. Under coverage, the timing tests take what
  they take on `main` (3.1 s and 2.3 s for the two name linking tests, 0.7 s for the slowest
  adversarial rule input).

## Dependencies to add

None. `html.entities.html5` is in the standard library.

## Files

| File | Action |
|---|---|
| `src/aliasgate/escapes.py` | change: percent escapes, character references, `+` rule, `json_only` |
| `src/aliasgate/engine.py` | change: decoding trigger for surfaces, `URL` surface; the masked decoded form for name linking and propagation (added while implementing) |
| `src/aliasgate/detectors/rules.py` | change: Unicode spaces read as U+0020 |
| `tests/test_escapes.py`, `tests/test_engine.py`, `tests/test_audit.py`, `tests/detectors/test_rules.py` | change: new tests, one changed property |
| `tests/proxy/test_app_encodings.py` | create: the reproduction through the gateway, both routes |
| `docs/architecture.md` | change: §3.2, §4.6, §8, §10 |
| `docs/usage.md` | change: §6, §6.1, §6.2, §7, §9 |
| `docs/threat-model.md` | change: risks 1 and 9 |
| `docs/plan/README.md`, `docs/plan/backlog.md`, `README.md` | change: status, backlog §16 |
| `CHANGELOG.md` | change: `Unreleased` entries |

The dialects, the mapping, the restorers, the proxy, the audit's code, the configuration, the
metrics and the evaluation corpora do not change.

## Specification

Read slice 28, architecture §4.6 and §8 before starting.

### Decoded form (`escapes.py`)

```python
def decode(text: str, *, json_only: bool = False) -> Decoded:
    """The decoded form of a text: its JSON string escapes and, unless `json_only`, its
    percent escapes and HTML character references decoded level after level, at most
    MAX_LEVELS times, while a level decodes anything."""
```

`Decoded`, `MAX_LEVELS`, `original` and `inside_escape` keep their signatures; the docstrings
name the new sequences. One level, read left to right:

- the JSON escapes of slice 28, unchanged;
- a run of `%XX`: each valid UTF-8 sequence of its bytes is one character from its 3 to 12
  characters; any other byte is one character from its 3, read as Windows-1252, or stays as
  written where Windows-1252 does not define it;
- `&#` and decimal digits, or `&#x` / `&#X` and hexadecimal digits, with or without a final
  `;`: the code point, read as Windows-1252 from 0x80 to 0x9F where it defines one; 0, a
  surrogate and anything above U+10FFFF stay as written;
- `&`, a name and `;`, where the name with its `;` is a key of `html.entities.html5` whose
  value is one character;
- in a level that holds `%` followed by two hexadecimal digits, a `+` preceded by a letter or
  digit and followed by a letter, a digit or `%` with two hexadecimal digits: a space.

### Rules (`detectors/rules.py`)

`RuleDetector.detect` reads the text with each of the 16 `Zs` characters other than U+0020
replaced by U+0020 (one `str.translate` with a table written out in the module). Spans and
their offsets are those of that text, which has the same length.

### Engine (`engine.py`)

- A range is decoded for its surface when it holds `\`, `%` or `&`.
- A `URL` span's surface is `decode(text[start:end], json_only=True).text`; a `LITERAL`'s is
  its range as written, as today; any other span's is `decode(text[start:end]).text`.

Nothing else changes: the engine already detects, links and propagates on the decoded form of
`escapes.decode`. (While implementing, name linking and propagation were given the decoded form
with the detected values blanked out; see "Decisions made while implementing".)

### Leak audit (`audit.py`)

The code does not change: `_forms` calls `decode`, which now decodes the new sequences. The
module docstring and the one of `audit_outbound` name them.

### Architecture (`docs/architecture.md`)

- §3.2, after the table: the rules read every Unicode space as a space (slice 29).
- §4.6 becomes **Text written with escapes or encodings**: the decoded form also decodes percent
  escapes and character references, in the same levels; what stays as written; the `+` rule;
  the `URL` surface; `decode`'s `json_only`.
- §8, the audit row: "the decoded form of one that holds escapes or encodings (§4.6)".
- §10, a new row. Decision: percent escapes and HTML character references are decoded with JSON
  escapes in one decoded form; `+` is a space in a percent-encoded level; the rules read every
  Unicode space as a space; a `URL` keeps its encodings in its surface (slice 29). Rejected:
  a decoded form per encoding; quoted-printable and base64; `+` as a space everywhere; the
  surface as written. Reason: one form costs one more detection, not three; `=XX` and base64
  would give a second form to most code and long words; a `+` outside a percent-encoded text is
  usually a `+` (phone numbers, base64, `C++`); a URL's escapes are part of what it means.

### Documentation

- `docs/usage.md` §6, the escapes paragraph: also percent-encoding and HTML character
  references (examples), `+` in a percent-encoded text; what stays as written.
- `docs/usage.md` §6.1, rule forms: groups separated by any Unicode space (no-break, narrow,
  thin).
- `docs/usage.md` §6.2: an HTML page or a text with percent-encoded links is read twice by the
  ML layer.
- `docs/usage.md` §7: a value found through an encoding comes back decoded; a detected URL comes
  back as written; a restored value is not re-encoded inside a URL or HTML the model echoes.
- `docs/usage.md` §9: the audit also decodes percent escapes and character references.
- `docs/threat-model.md` risk 1: percent-encoding and HTML references are found (slice 29);
  still sent as written: base64, quoted-printable, programming-language escapes, a named
  reference without `;`, an ASCII value written with `+` in a text without percent escapes, and
  a value nested more than eight levels. Risk 9: the audit decodes these encodings too.
- Backlog §16: a note on this slice; still open: fold-aware propagation, base64,
  quoted-printable, `\x41`, and the `+` of a text without percent escapes.
- `CHANGELOG.md`, under `Unreleased`, `Fixed`: values written with percent-encoding, HTML
  character references or Unicode spaces between groups were forwarded; they are found now, and
  the audit decodes them too. A placeholder written with these encodings becomes a literal.

## Tests

Synthetic values only: the values of the reproduction, `example.org` emails.

### Changed by this slice

- `tests/test_escapes.py::test_the_body_of_json_dumps_decodes_back_to_the_text` calls
  `decode(..., json_only=True)`. It states what JSON decoding gives back for any text without a
  backslash, which is still true; with every encoding, a text holding `%41` or `&amp;` decodes
  further, as decision 1 wants. A new property below covers `decode` itself.

Every other existing test passes unchanged; a failing one is a contradiction to report, not an
expectation to edit.

### New tests

`test_escapes.py`

- `%40` and `%4a`/`%4A` decode; `%C3%A9`, a three-byte and a four-byte sequence each decode to
  one character whose range is the whole sequence.
- `%E9` decodes to `é` and `%80` to `€` (Windows-1252); `%81` stays as written; a truncated
  sequence (`%C3` alone, `%E2%82`) decodes byte by byte as Windows-1252; an encoded surrogate
  (`%ED%A0%80`) too.
- `50%`, `%G1`, `%4` and a trailing `%` stay as written.
- `&eacute;`, `&amp;` and `&nbsp;` (U+00A0) decode; `&eacute`, `&copy=2`, `AT&T`, `&foo;` and
  `&NotEqualTilde;` stay.
- `&#64;`, `&#64`, `&#x40;`, `&#X40` decode; `&#0;`, `&#xD800;` and `&#x110000;` stay;
  `&#128;` is `€` and `&#129;` is U+0081.
- `+`: `Jos%C3%A9+P%C3%A9rez` gives `José Pérez`; `Ana+Ruiz` and `C++` stay; in
  `+34%20612%20345%20678` the first `+` stays; `%2B34+612` gives `+34 612`; `ana+news@x` stays in a
  level without percent escapes.
- Mixed levels: `%2540`, `&amp;#64;`, `%5Cu00e9` and `\u0026eacute;` decode in two levels; a
  chain mixing `%25` and `&amp;` nine levels deep stops after eight.
- `json_only=True` leaves `%40` and `&amp;` as written and still decodes `\u00e9`.
- A text with `&` and `%` and nothing to decode (`R&D 50% AT&T`) is its own decoded form.
- `original` of each character of `a%C3%A9&amp;` gives `(0, 1)`, `(1, 7)`, `(7, 12)`;
  `inside_escape` is True strictly inside `%C3%A9` and `&amp;`.
- property: for any text without `\`, `%`, `&` and `+`, `decode` of `urllib.parse.quote(text,
  safe="")`, of `html.escape(text)` with every non-ASCII character as a decimal reference, and
  of the body of `json.dumps` of the percent-encoded text, gives it back.
- property: the ranges property of slice 28 with pieces that include `%`, hexadecimal digit
  pairs, `&`, `#`, `;`, `amp`, `eacute` and `+`: increasing, contiguous, covering the text;
  each range decodes on its own to its character, except a `+` read as a space.

`detectors/test_rules.py`

- An IBAN, a card, a phone number and a NIE separated by U+00A0, U+202F or U+2009 are found
  with the ranges of the same value separated by U+0020.
- The module's table equals the `Zs` characters other than U+0020 of `unicodedata`.

`test_engine.py`

- `?email=ana.lopez%40example.org` becomes `?email=[EMAIL_1]` and restores to
  `?email=ana.lopez@example.org`; the same email written plainly in another text is the same
  entity.
- The dictionary person written with named references, decimal references and
  `Jos%C3%A9+P%C3%A9rez` is replaced whole and restores to `José Pérez`.
- With `URL` enabled, `https://example.com/a%2Fb?c=50%25&amp;d=1` restores byte for byte, and
  an email percent-encoded inside it is replaced with the URL.
- `%5BPERSON_1%5D` and `&#91;PERSON_1&#93;` become `[LITERAL_1]` and restore byte for byte.
- A text with `&` and `%` and nothing to decode gives the output of a text without them.
- `?who=Ana+Ruiz&mail=ana%40example.org` with the term `Ana Ruiz` replaces `Ana+Ruiz`.
- property: the escape-token property of slice 28 with tokens that include `%40`, `%C3%A9`,
  `%20`, `+`, `&eacute;`, `&#64;` and `&nbsp;`.

`test_audit.py`

- An entity written with percent escapes, with named references or with numeric references in a
  field the gateway does not read is reported; the same field without the entity is not.

`tests/proxy/test_app_encodings.py`, both routes:

- Each row of the reproduction table for each value, as a tool result and pasted: the value does
  not reach the upstream in any form, except the IBAN and the card of the form-encoded row,
  which are recorded as forwarded; the answer restores the others.
- The audit: an unknown top-level `x_note` holding `ana.lopez%40example.org`, with the email in
  the user message, is rejected with 500 `leak_audit_failed`.
- The ML rows, `ml`-marked: the person of each row with the ML layer on.

Mutation: in turn, skip percent escapes, character references or the `+` rule; decode `+`
everywhere; decode named references without `;`; read invalid bytes as Latin-1 instead of
Windows-1252 and as UTF-8 only; give a `URL` the fully decoded surface; read only U+00A0 as a
space in the rules; decode a numeric reference to a surrogate. Confirm that a test fails each
time.

## Acceptance checklist

- [ ] Every row of the reproduction table is replaced on both routes, as a tool result and
      pasted, with and without ML, but the 8 requests decision 2 leaves (record the counts in
      the pull request).
- [ ] A detected URL restores byte for byte.
- [ ] Every existing test but the one listed passes unchanged; `main`'s tests run against the
      new code pass but that one.
- [ ] The six evaluation reports are identical to `main`'s.
- [ ] Chains of `%25` and `&amp;` decode in bounded time (eight levels).
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, usage, threat model, plan README, backlog §16 and CHANGELOG are updated in
      the same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- Base64, quoted-printable, punycode, and escapes that JSON does not define (`\x41`,
  `\U0001F600`, `\N{...}`).
- A `+` in a text without percent escapes (`?iban=ES91+2100+…`).
- Re-encoding a restored value where the answer writes it into a URL or an HTML page.
- Fold-aware propagation (backlog §16).
- Hyphens and dashes other than `-` between groups (U+2011, U+2013).
