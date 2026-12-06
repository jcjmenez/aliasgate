# Slice 33: values written with other forms of digits and letters

## Goal

In this file a character outside ASCII is written as itself where it is visible; a JSON escape
is written as the text holds it (`\uff14`).

The gateway finds a value written with other forms of the ASCII digits and letters. Unicode has
several of them, and text in the wild uses them:

- **digits of other scripts**: Arabic-Indic `٠١٢…٩` in Arabic, extended Arabic-Indic `۰۱۲…۹` in
  Persian and Urdu, Devanagari `०१२…९` in Hindi and Marathi, Bengali, Thai and others, which
  phones and keyboards type in those languages (`٤١١١ ١١١١ ١١١١ ١١١١`);
- **full-width forms**, which the input methods of Chinese, Japanese and Korean type
  (`１２３４５６７８Ｚ`, `ａｎａ．ｌｏｐｅｚ＠ｅｘａｍｐｌｅ．ｏｒｇ`), and which Japanese pages use
  for the `＠` of an address to keep harvesters away (`info＠example.org`);
- **mathematical alphanumeric symbols**, which social networks and chat apps use for bold, italic
  or monospace text (`𝐀𝐧𝐚 𝐌𝐚𝐫í𝐚 𝐋ó𝐩𝐞𝐳`, `𝟒𝟏𝟏𝟏 𝟏𝟏𝟏𝟏 𝟏𝟏𝟏𝟏 𝟏𝟏𝟏𝟏`);
- **Latin ligatures**, which text copied from a PDF carries (`ﬁona.ﬂores@example.org`,
  `Oﬁcina`).

Today the rules read digits and letters as written. Python's `\d` matches every decimal digit,
but the checksums accept ASCII only, the patterns of the IBAN and of the Spanish identifiers
accept ASCII letters only, and an email needs `@`. So a card, an IBAN, a DNI or an SSN written
with any of these is forwarded, and so are an email with `＠` and a dictionary term written in
full-width or mathematical letters or with a ligature. Only the phone number is found, because
the phone number matcher reads every decimal digit and the full-width forms. The provider's model
reads all of them as the value. Backlog §16 noted the digits of other scripts after slice 30.

After this slice every text is also read with these characters as their ASCII form, in the
decoded form of slices 28 and 31, whose offsets already map back to the text as written. A value
found there is replaced in the text as written. It keeps its form in its surface and restores as
written. Keys and term patterns read these characters as ASCII, so `٤١١١ ١١١١ ١١١١ ١١١١` and
`4111 1111 1111 1111` are one entity, restored as the form seen first.

Measured below: a reproduction through the gateway forwards a value, whole or in part, in 288 of
372 requests on `main` (0.16.0), and in 290 of 388 with the ML layer; the prototype forwards none,
with or without the ML layer.

## Depends on

Slice 32 (merged, released in 0.16.0). Every earlier slice is merged.

## Decisions taken with the maintainer before implementation (2026-12-06)

1. **Which characters.** 1,445 characters, each read as its ASCII form: the 670 decimal digits of
   scripts other than ASCII (`Nd` in Unicode, 67 runs of ten, the full-width and mathematical
   digits among them); the 94 full-width forms U+FF01 to U+FF5E (letters, digits and
   punctuation); the 702 mathematical alphanumeric symbols whose compatibility form is ASCII (the
   Latin letters in 13 styles and the digits in 5); the 32 letterlike symbols whose compatibility
   form is one ASCII letter (`ℂ`, `ℝ`, `ℤ`, which the mathematical styles use for the letters
   they lack, and the Kelvin sign); and the 7 Latin ligatures U+FB00 to U+FB06 (`ﬀ ﬁ ﬂ ﬃ ﬄ ﬅ ﬆ`),
   each read as two or three letters. Rejected: the digits only, which leaves 80 of the 372
   requests (a DNI whose control letter is full-width or mathematical, an IBAN with `ＥＳ`, the
   person and the organisation in full-width or mathematical letters, the email with `＠`, the
   organisation with `ﬁ`); every character whose NFKC form differs, which adds superscripts,
   circled numbers, Roman numerals, `º`, `ª`, `…` and `™`, reads `1º` as `1o`, makes every text
   with `º`, `…` or `²` be read twice, and finds nothing more in the reproduction.
2. **Full-width punctuation, always.** The full-width punctuation (`，：（）．＠`) is read as ASCII
   in every text. Cost, accepted: a Chinese or Japanese text, which almost always holds some, is
   read twice, so every detector runs twice on it, the ML layer included (measured: 98 ms to
   197 ms with the ML layer on a 600-character text the detection cache had not seen; 0.2 ms to
   0.8 ms without it). Rejected: reading it only in a text that also holds a full-width letter or
   digit, `＠` or another character of decision 1, which costs nothing for Chinese and Japanese
   text but still sends a value whose only other form is that punctuation (the organisation
   written `S．L．`, 4 of the 372 requests).
3. **Restoration.** A value keeps its form in its surface and restores as written, as the form
   seen first. Keys and term patterns read these characters as ASCII, so a value written in
   another form and plainly is one entity. Rejected: one entity per form, which keeps the keys of
   today (NFKC already reads the full-width forms, the mathematical letters and the ligatures as
   ASCII, but not the digits of other scripts), so a card written in Arabic-Indic digits and in
   ASCII gets two placeholders; surfaces read as ASCII, which gives a user who wrote Arabic-Indic
   or Devanagari digits an answer in ASCII digits. This changes one case of an audit test, listed
   under "Changed by this slice": a name written in full-width capitals (`ＭＥＳＡ`) is now read as
   the name.

## Decisions made while writing this spec

These follow from the decisions above or from the existing contracts. They are binding.

- **The table.** A new core module, `forms.py`, writes out where the characters are and builds
  the table from Python's `unicodedata`:

  | Characters | What | Count | Read as |
  |---|---|---|---|
  | 67 runs of ten from each zero of `DIGIT_ZEROS` | decimal digits of other scripts | 670 | their value, `0` to `9` |
  | U+FF01–U+FF5E | full-width forms | 94 | their NFKC form, one ASCII character |
  | U+1D400–U+1D7FF whose NFKC form is ASCII | mathematical letters and digits | 702 | that form, one character |
  | U+2100–U+214F whose NFKC form is one ASCII letter | letterlike symbols | 32 | that letter |
  | U+FB00–U+FB06 | Latin ligatures | 7 | their NFKC form, two or three letters |

  The full-width and mathematical digits are both digits and in a block; they read the same
  either way, and the table counts each character once (1,445). `DIGIT_ZEROS` is written out,
  as `invisible.RANGES` is, so that both Python versions read the same digits; a test checks it
  against `unicodedata`: every `Nd` character other than ASCII is in exactly one run, and each
  run holds the values 0 to 9 in order. Python 3.12 (Unicode 15.0) and 3.13 (15.1) give the same
  67 zeros. A mathematical Greek letter, whose NFKC form is a Greek letter, is not in the table.
- **Where they are read.** In the decoded form (architecture §4.6): a character of the table is
  one more kind of sequence, which decodes to its ASCII form. So it is read in every level,
  together with escapes, encodings and invisible characters, and `&#65300;`, `\uff14` and
  `%EF%BC%94` decode to `４` in one level and to `4` in the next. A text that holds one is not
  its own decoded form, so every detector also reads it with them as ASCII, and the leak audit
  searches it that way too. With `json_only`, used for a URL's surface, they stay.
- **Offsets.** Each character of the table is a sequence of its own, whose width is the length of
  its form: 1, or 2 or 3 for a ligature. `Decoded.original` maps every character of a form back
  to the one character it came from, so a span of the decoded form that starts or ends inside a
  ligature's letters covers the whole ligature. No span of the text as written starts strictly
  inside such a sequence, since it is one character, so the engine's rule for misread spans does
  not change. The rules' character classes read a character of the table as they read its form
  (`\d` matches every decimal digit, `\w` every letter), but for `＿` (U+FF3F), which is not a
  word character while `_` is; spans of numbers that overlap merge anyway (slice 32), and the
  engine property below checks the rest.
- **Surfaces keep them.** A span's surface is the decoded form of its range with these characters
  kept, as its invisible characters are, so it restores as written. `decode`'s `keep_invisible`
  is renamed `surface`, since it now keeps both kinds; architecture §4.6 says so. A `LITERAL`
  keeps its range as written, as today, so a placeholder written in full-width forms
  (`［ＰＥＲＳＯＮ＿１］`), found in the decoded form, becomes `[LITERAL_1]` and restores byte for
  byte.
- **Keys read them as ASCII.** `normalize_key` reads the characters of the table as ASCII after
  removing invisible characters and reading hyphens and dashes as `-`, before NFKC. NFKC already
  read the full-width forms, the mathematical letters and the ligatures that way; the digits of
  other scripts are new. So two surfaces that differ only in them are one entity, and the allow
  list, the contextual filter and name linking, which compare keys, read them as ASCII.
- **Term patterns read them as ASCII.** `term_body` builds its pattern from the surface without
  its invisible characters and with these characters as ASCII. It matches the decoded form of a
  text, which holds none of them, and the leak audit's folded strings, built from the decoded
  forms too; it no longer matches a surface that holds one as written, which no test pins.
- **Dictionary entries.** Two entries, or an entry and one of its aliases, that differ only in
  these characters have the same key: two such entries are one term (with two types, an error,
  as today), and such an alias repeats its term, which is an error at start-up. For the
  full-width forms, the mathematical letters and the ligatures this is already so, through NFKC.
- **Rules and name linking.** No change: the rules read the decoded form like every detector,
  and `names.py` and `orgs.py` make their word keys with `normalize_key` and their candidate
  patterns with `term_body`.
- **What stays as written.** Superscript and subscript digits (`²`, `₂`), circled and
  parenthesised numbers (`①`, `⑴`), Roman numerals (`Ⅳ`), `º`, `ª`, `…`, `™`, `№`, the
  mathematical Greek letters, half-width katakana, and letters of other scripts that look like
  Latin letters (the Cyrillic `а`, the Greek `ο`).
- **Cost.** One more search of each text for a character of the table (a character class, in
  C). A text that holds one is read twice by every detector: an Arabic, Persian, Hindi, Bengali
  or Thai text with a digit, a Chinese or Japanese text with full-width punctuation (decision 2),
  a text copied from a PDF with a ligature. The detection cache keeps each form under its own key.
- **No text in errors or logs.** Nothing new raises or logs.

## Found while specifying (prototype of 2026-12-06, outside the repository, synthetic data)

Reproduction through the gateway, in process, with mocked upstreams, on both routes. A dictionary
held `Ana María López` (`PERSON`) and `Oficina Norte-Sur S.L.` (`ORG`); the rules had their
defaults. Eight values, the SSN `078-05-1120` after `SSN:`, the card `4111 1111 1111 1111`, the
IBAN `ES91 2100 0418 4502 0005 1332`, the DNI `12345678Z`, the phone number `+34 612 345 678`,
`fiona.flores@example.org`, the person and the organisation, and with the ML layer a ninth, a
person nobody lists (`Lucía Fernández Gil`), were each written in 17 ways and sent once as a tool
result and once as the user message, on both routes. A way that leaves a value unchanged (a digit
form for a value without digits) is not counted: 372 requests, 388 with the ML layer. A value
counted as forwarded when the upstream body, read with JSON escapes, character references and
percent escapes decoded, in NFKC with every decimal digit as ASCII, and with every whitespace,
hyphen, dash and format character removed, still held a fragment that identifies it: its digits,
`lópez`, `anamaría`, `nortesur`, `fiona.fl`, `flores@ex`, `fernández` or `lucía`.

| Written as | Example | `main` | `main` with ML | Prototype | Prototype with ML |
|---|---|---|---|---|---|
| Full-width digits | `４１１１ １１１１ １１１１ １１１１` | 16 of 20 | 16 of 20 | 0 | 0 |
| Full-width letters and digits | `ＥＳ９１ ２１００ ０４１８ …`, `１２３４５６７８Ｚ` | 24 of 32 | 28 of 36 | 0 | 0 |
| Full-width everything, ideographic spaces | `ｆｉｏｎａ．ｆｌｏｒｅｓ＠ｅｘａｍｐｌｅ．ｏｒｇ` | 28 of 32 | 32 of 36 | 0 | 0 |
| Full-width punctuation only | `fiona.flores＠example.org`, `Oficina Norte－Sur S．L．` | 8 of 16 | 0 of 16 | 0 | 0 |
| One full-width digit | `4111 111１ 1111 1111` | 16 of 20 | 16 of 20 | 0 | 0 |
| Arabic-Indic digits | `٤١١١ ١١١١ ١١١١ ١١١١` | 16 of 20 | 16 of 20 | 0 | 0 |
| Extended Arabic-Indic (Persian) digits | `۱۲۳۴۵۶۷۸Z` | 16 of 20 | 16 of 20 | 0 | 0 |
| Devanagari digits | `०७८-०५-११२०` | 16 of 20 | 16 of 20 | 0 | 0 |
| Bengali digits | `ES৯১ ২১০০ ০৪১৮ …` | 16 of 20 | 16 of 20 | 0 | 0 |
| Thai digits | `+34 ๖๑๒ ๓๔๕ ๖๗๘` | 16 of 20 | 14 of 20 | 0 | 0 |
| One Arabic-Indic digit | `ES91 2100 04١8 …` | 16 of 20 | 16 of 20 | 0 | 0 |
| Mathematical bold | `𝐀𝐧𝐚 𝐌𝐚𝐫í𝐚 𝐋ó𝐩𝐞𝐳`, `𝟏𝟐𝟑𝟒𝟓𝟔𝟕𝟖𝐙` | 24 of 32 | 28 of 36 | 0 | 0 |
| Mathematical monospace | `𝚏𝚒𝚘𝚗𝚊.𝚏𝚕𝚘𝚛𝚎𝚜@𝚎𝚡𝚊𝚖𝚙𝚕𝚎.𝚘𝚛𝚐` | 24 of 32 | 28 of 36 | 0 | 0 |
| Latin ligatures | `ﬁona.ﬂores@example.org`, `Oﬁcina Norte-Sur S.L.` | 4 of 8 | 4 of 8 | 0 | 0 |
| Decimal references in a page, full-width digits | `<p>SSN: &#65296;&#65303;&#65304;-…</p>` | 16 of 20 | 12 of 20 | 0 | 0 |
| JSON escapes in a JSON document, full-width digits | `{"contact": "SSN: \uff10\uff17\uff18-…"}` | 16 of 20 | 16 of 20 | 0 | 0 |
| Percent escapes in a link, Arabic-Indic digits | `?q=…%D9%A4%D9%A1…` | 16 of 20 | 16 of 20 | 0 | 0 |
| **Total** | | **288 of 372** | **290 of 388** | **0** | **0** |

Each value written in a way is four requests (both routes, as a tool result and pasted). The
digit ways apply to the five values with digits, the letter ways to every value. On `main`, the
phone number is found in every row, and the ML layer finds the email and the organisation
written with full-width punctuation, some cards and the persons it reads in some rows, and none
of the identity numbers or the IBAN.

Other findings:

- **Digits only** (decision 1, rejected): the same prototype reading only the 670 digits
  forwards 80 of the 372 requests, in the rows with letters.
- **The existing suite.** 5254 of 5256 tests pass on the prototype; a run of the property tests
  of the core, the detectors and name linking at 2,000 examples each finds three more. The five
  are those listed under "Changed by this slice" with a reason, not the rename.
- **The evaluation corpora** hold no character of the table (0 in every file); the six
  evaluation reports are identical on the prototype.
- **Restoration.** `Tarjeta ٤١١١ ١١١١ ١١١١ ١١١١ y DNI １２３４５６７８Ｚ` then
  `Otra vez 4111 1111 1111 1111 y 12345678Z` become `Tarjeta [CREDIT_CARD_1] y DNI
  [NATIONAL_ID_1]` and `Otra vez [CREDIT_CARD_1] y [NATIONAL_ID_1]`, and the answer restores the
  card in Arabic-Indic digits and the DNI in full-width forms. `Firma: 𝐀𝐧𝐚 𝐌𝐚𝐫í𝐚 𝐋ó𝐩𝐞𝐳` and
  `Ana María López confirma` share `[PERSON_1]`.
- **Cost**, measured on a 600-character Spanish text the detection cache had not seen: rules
  only, 0.2 ms plain, 0.8 ms with a full-width digit or with full-width commas; with the ML
  layer, 98 ms, 206 ms and 197 ms.

## Decisions made while implementing

None changes the specification. Recorded for the pull request:

- **The tests that change** are the five listed under "Changed by this slice" and the rename;
  `main`'s tests run against the new code fail the `full-width` audit case and the three tests
  that pass `keep_invisible`, while the three properties pass with their usual number of
  examples, as found while specifying.
- **Cost in the worst case**, measured with the rules only on texts made of digit groups: a text
  of 40,000 characters of single Arabic-Indic or full-width digits takes 3.9 s instead of 1.9 s,
  since it is read twice; the same text in ASCII digits, and a text without characters of the
  table, take what they took.

## Dependencies to add

None.

## Files

| File | Action |
|---|---|
| `src/aliasgate/forms.py` | create: `DIGIT_ZEROS`, `BLOCKS`, `FOLDS`, `ANY_FOLDED`, `holds_folded`, `folded` |
| `src/aliasgate/escapes.py` | change: a character of the table decodes to its ASCII form; `keep_invisible` renamed `surface` |
| `src/aliasgate/engine.py` | change: surfaces keep these characters |
| `src/aliasgate/mapping.py` | change: `normalize_key` reads them as ASCII |
| `src/aliasgate/terms.py` | change: `term_body` reads them as ASCII |
| `src/aliasgate/audit.py` | change: docstrings of `_forms` and `_fold` |
| `tests/test_forms.py`, `tests/proxy/test_app_forms.py` | create |
| `tests/test_escapes.py`, `tests/test_engine.py`, `tests/test_mapping.py`, `tests/test_terms.py`, `tests/detectors/test_dictionary.py`, `tests/test_audit.py` | change: new tests and the changed ones |
| `docs/architecture.md` | change: §1, §4.2, §4.3, §4.6, §8, §10 |
| `docs/usage.md` | change: §5, §6.1, §7, §9 |
| `docs/threat-model.md` | change: risks 1 and 9 |
| `docs/plan/README.md`, `docs/plan/backlog.md`, `README.md` | change: status, backlog §16 |
| `CHANGELOG.md` | change: `Unreleased` entries |

The detectors, the dialects, the restorers, the proxy, the configuration, the metrics, name
linking and the evaluation corpora do not change.

## Specification

Read architecture §4.6 and slice 31's specification of the decoded form before starting.

### Other forms (`forms.py`)

A core module whose only dependency is `unicodedata`:

```python
DIGIT_ZEROS: Final[tuple[int, ...]]  # the 67 zeros of the table, in order; each starts ten digits
BLOCKS: Final[tuple[tuple[int, int], ...]]  # the four inclusive ranges of the table, in order
FOLDS: Final[Mapping[str, str]]  # each character of the table and its ASCII form; read-only
ANY_FOLDED: Final[str]  # a regular expression character class of every character of FOLDS

def holds_folded(text: str) -> bool:
    """Whether the text holds a character written in another form."""

def folded(text: str) -> str:
    """The text with every character written in another form read as its ASCII form."""
```

`FOLDS` is built once, at import, from `DIGIT_ZEROS` (each zero plus `n` reads as `str(n)`) and
`BLOCKS` (each character whose NFKC form differs from it and is printable ASCII without
whitespace; in U+2100–U+214F only those whose form is one letter), and wrapped in
`types.MappingProxyType`. `ANY_FOLDED` joins consecutive code points into ranges.

### Decoded form (`escapes.py`)

- `decode(text, *, json_only=False, surface=False)`. Unless `json_only` or `surface`, each level
  also matches `(?P<folded>` + `ANY_FOLDED` + `)` after the invisible alternative, and decodes it
  to `FOLDS[character]`. With `surface`, invisible characters and characters of the table are
  kept (`keep_invisible` before). The docstrings of the module, `decode`, `Decoded` and `_Level`
  say so; `_Level`'s says that a width is 0 for a run of invisible characters, the length of the
  form for a character of the table, and 1 for every other kind.
- `_may_decode` is also true for a text that holds a character of the table, unless `json_only`
  or `surface`.
- `Decoded.changed` is also true when a character of the table was read as ASCII.

### Engine (`engine.py`)

- `_decoded_surface` decodes the range with `surface=True`; its docstring and `_surface`'s say
  that invisible characters and characters written in another form are kept.
- Nothing else changes: `_decoded_or_none`, `_masked` and the audit's `_forms` call `decode`
  with its defaults, so the forms they make read these characters as ASCII.

### Keys (`mapping.py`) and terms (`terms.py`)

- `normalize_key(surface)`: invisible characters removed, every hyphen and dash read as `-`,
  every character written in another form read as ASCII, then NFKC, case folding, whitespace
  runs collapsed to one space, stripped. The docstring says so.
- `term_body(surface)`: the tokens of `folded(visible(surface))`; with none, the `ValueError` of
  today. The docstrings of `term_body` and `build_term_pattern` say that characters written in
  another form are read as ASCII.

### Audit (`audit.py`)

- The docstring of `_forms` says that the decoded form reads characters written in another form
  as ASCII, and `_fold`'s that the folded strings include the decoded forms, so a key's pattern
  needs no such character.

### Architecture (`docs/architecture.md`)

- §1, the core row: `forms`.
- §4.2: the comment of `normalize_key` adds "other forms read as ASCII" after the hyphens; one
  sentence: `٤١١١` and `4111`, `ＡＣＭＥ` and `ACME` are one entity, restored as the form seen
  first.
- §4.3 step 3: `build_term_pattern` reads the characters of the surface written in another form
  as ASCII; the decoded form, which it searches too, holds none.
- §4.6: a new kind of sequence in the list, each character written in another form by its ASCII
  form (`forms.FOLDS`, 1,445 characters, slice 33), with the four groups of decision 1 and the
  example of `&#65300;` read in two levels; the `decode` signature gets `surface` in place of
  `keep_invisible`; surfaces keep these characters; a text without `\`, `%`, `&`, invisible
  characters and characters of the table is its own decoded form; the cost paragraph names a
  text with digits of another script, a Chinese or Japanese text with full-width punctuation and
  a text with a ligature.
- §8, the audit row: the decoded forms read characters written in another form as ASCII.
- §10, a new row. Decision: the 670 digits of other scripts, the full-width forms, the
  mathematical letters and digits, the letterlike letters and the Latin ligatures are read as
  ASCII in the decoded form, the full-width punctuation always; surfaces keep them and values
  restore as written; keys and term patterns read them as ASCII (slice 33). Rejected: the digits
  only; every NFKC difference; the full-width punctuation only next to a letter or a digit of the
  table; one entity per form; surfaces read as ASCII. Reason: the provider's model reads these
  forms as the value; the table holds the forms people type and paste, and nothing that reads
  differently once folded (`1º`, `…`); the gateway should hand back what it was given.

### Documentation

- `docs/usage.md` §5: a term matches a text that writes it in full-width or mathematical letters,
  with a ligature or with digits of another script, and its own such characters are read as
  ASCII; the allow list's normalisation reads them as ASCII; an alias that differs from its term
  only in them is an error.
- `docs/usage.md` §6.1, after the paragraph on invisible characters: every value is also found
  written with digits of another script (Arabic-Indic, Persian, Devanagari, Bengali, Thai and the
  others), in full-width forms (`１２３４５６７８Ｚ`, `info＠example.org`), in mathematical letters
  and digits (`𝟒𝟏𝟏𝟏 …`), or with a Latin ligature (`ﬁ`), also escaped (`&#65300;`); superscripts,
  circled numbers, Roman numerals and letters of other scripts that look Latin are read as
  written.
- `docs/usage.md` §7: the bullet on case variants adds a value written with and without these
  forms (`٤١١١ ١١١١ ١١١١ ١١١١` and `4111 1111 1111 1111`); a bullet: a value written in another
  form comes back as written.
- `docs/usage.md` §9: the audit finds a value written in another form (`𝐀𝐧𝐚 𝐌𝐚𝐫í𝐚 𝐋ó𝐩𝐞𝐳`).
- `docs/threat-model.md` risk 1: a sentence that a value written with digits of another script,
  in full-width forms, in mathematical letters or with a ligature is found; still sent as written
  are values written with superscripts, circled numbers or letters of other scripts that look
  Latin. Risk 9: "written plainly, with another hyphen or dash, with invisible characters, in
  another form of its digits or letters, with JSON escapes, …".
- Backlog §16: a note on this slice, with the reproduction's numbers; still open: an email with a
  dash inside it, tag characters read as ASCII, an invisible character in place of a space,
  letters of other scripts that look Latin.
- `CHANGELOG.md`, under `Unreleased`: `Fixed`, a value written with digits of another script, in
  full-width forms, in mathematical letters or with a ligature was forwarded (examples), the
  audit; `Changed`, one entity for a value written in another form and plainly, restored as the
  form seen first; an alias that differs from its term only in digits of another script is an
  error; a text with such a character, a Chinese or Japanese text with full-width punctuation
  included, is read by every detector twice.

## Tests

Synthetic values only: the values of the reproduction, `example.org` and `example.com` emails.
Characters outside ASCII are built with `chr` or written as escapes in Python sources, so that
the linter's check for ambiguous characters keeps passing.

### Changed by this slice

Decided with the maintainer (decisions 1 and 3), and the rename. Nothing else may change. The
first two fail on the prototype; the next three pass with their usual number of examples only
because none drew a character of the table, and a run at 2,000 examples finds each.

- `tests/test_escapes.py`: `test_a_text_without_escapes_decodes_to_its_visible_form` becomes
  `test_a_text_without_escapes_decodes_to_its_visible_folded_form`: its texts are any Unicode
  text, so they may hold a digit of another script or a full-width form, which the decoded form
  now reads as ASCII; it compares with `folded(visible(text))`, and checks that each character of
  the decoded form maps back to a range whose `folded` form holds that character.
- `tests/test_audit.py`: the `full-width` case of
  `test_a_capitalised_entity_is_not_reported_for_a_lower_case_or_folded_form` moves to a new
  test, `test_a_capitalised_entity_is_reported_written_in_full_width_or_mathematical_capitals`:
  `ＭＥＳＡ` and `𝐌𝐞𝐬𝐚` are now read as `MESA` and `Mesa`, which start with a capital.
- `tests/test_escapes.py`: `test_percent_encoding_and_html_references_decode_back_to_the_visible_text`
  becomes `..._decode_back_to_the_visible_folded_text` and compares with `folded(visible(text))`
  (found with `𝕊`, a mathematical double-struck capital).
- `tests/test_terms.py`: `test_pattern_always_matches_its_own_visible_stripped_surface` becomes
  `test_pattern_always_matches_its_own_folded_visible_stripped_surface`: for a surface with a
  character other than whitespace once read with `folded`, the pattern fully matches
  `folded(visible(surface)).strip()` (found with `ﬀ`).
- `tests/test_audit.py`: `_reference`, the oracle of
  `test_property_the_combined_search_equals_searching_each_entity_alone`, also searches each
  payload text read with `folded`, as the audit searches the decoded forms (found with a
  capitalised entity `ＡＣＭＥ` in a payload that writes it so: the term pattern, now read as
  ASCII, matches only the folded text).
- `tests/test_escapes.py`: the rename. Every `keep_invisible=True` becomes `surface=True`, and
  `test_json_only_and_keep_invisible_keep_the_invisible_characters` becomes
  `test_json_only_and_surface_keep_the_invisible_characters`; their assertions do not change.

### New tests

`test_forms.py`

- `DIGIT_ZEROS` is sorted, holds 67 zeros and not U+0030; each zero and the nine characters after
  it have the decimal values 0 to 9.
- Every `Nd` character of `unicodedata` other than ASCII is a key of `FOLDS` that maps to its
  decimal value, and lies in exactly one run of `DIGIT_ZEROS`.
- `FOLDS` holds 1,445 characters: 610 digits outside `BLOCKS`, 94 in U+FF01–U+FF5E, 702 in
  U+1D400–U+1D7FF, 32 in U+2100–U+214F and 7 in U+FB00–U+FB06. Every value is printable ASCII
  without whitespace; every key that is not a digit is in `BLOCKS` and maps to its NFKC form; the
  keys in U+2100–U+214F map to one letter; `FOLDS` cannot be changed.
- `folded` reads `٤١١١`, `۱۲۳۴`, `४१११`, `๔๑๑๑` and `𝟒𝟏𝟏𝟏` as `4111`, `１２３４５６７８Ｚ` as
  `12345678Z`, `ａｎａ＠ｅｘａｍｐｌｅ．ｏｒｇ` as `ana@example.org`, `𝐀𝐧𝐚` and `𝙰𝚗𝚊` as `Ana`,
  `ﬁona.ﬂores` as `fiona.flores`, `ℤ` as `Z`; it keeps `é`, `º`, `ª`, `²`, `₂`, `①`, `⑴`, `Ⅳ`,
  `…`, `™`, `№`, U+3000, the mathematical bold capital alpha U+1D6A8, the Cyrillic `а`, `ß`,
  `–` and U+FF0D read by the dashes as today; `holds_folded` agrees.
- `ANY_FOLDED` matches the first and the last character of each run of digits and of each block's
  part in `FOLDS`, and none of the code points just outside them.
- property: `folded(text)` is `text` with each key of `FOLDS` replaced by its value, and
  `holds_folded(text)` is whether they differ.

`test_escapes.py`

- `decode("٤١١١ ١١١١")` gives `4111 1111`, `changed`; `original` maps each digit to its own
  character.
- `decode("ﬁona")` gives `fiona`; `original` maps `f` and `i` each to the ligature, `fi` to it,
  and `ona` to the three characters after it.
- `&#65300;`, `&#xFF14;`, `\uff14` (a JSON escape) and `%EF%BC%94` decode to `4`, each range
  mapping back over the whole escape.
- `json_only=True` keeps the characters of the table; `surface=True` keeps them and still decodes
  `&eacute;`; neither changes a text that holds only such characters.
- `inside_escape` and `touches_removed` are false at every position of a run of characters of the
  table.
- A text that holds a character of the table, an invisible character and an escape decodes all
  three.
- property: for texts built from letters, digits, characters of the table, escapes, their pieces
  and invisible characters, the decoded form holds no character of the table and no invisible
  character, and every character of it maps back to a range whose decoded form, decoded on its
  own, holds that character.

`test_mapping.py`

- `normalize_key` gives `4111 1111 1111 1111` for the card written with each digit form of the
  reproduction; `ﬁona.ﬂores@example.org` and `fiona.flores@example.org` have the same key.

`test_terms.py`

- `build_term_pattern("Oﬁcina")` matches `Oficina` and `oficina`; the pattern of the card written
  in Arabic-Indic digits matches it written in ASCII; the pattern of `𝐀𝐧𝐚` matches `ana`.

`detectors/test_dictionary.py`

- A term written with a ligature matches the text written without it, with the term's type.
- An alias that differs from its term only in digits of another script raises `ValueError`
  naming the entry; two entries that differ only in them, with one type, give one term; with two
  types, raise.

`test_engine.py`

- Each value of the reproduction written in each way of the table that changes it is replaced
  over its whole range, and the mapping restores it as written.
- The card in Arabic-Indic digits in one text and in ASCII in another: one placeholder, restored
  as the form seen first.
- A placeholder written in full-width forms becomes `[LITERAL_1]` and restores byte for byte.
- The allow list `Ana María López` drops a detection of `𝐀𝐧𝐚 𝐌𝐚𝐫í𝐚 𝐋ó𝐩𝐞𝐳`.
- A text whose only characters of the table stand outside every value (full-width commas, an
  Arabic-Indic year) is replaced as without them.
- property: a text built from the reproduction's values, words and separators, with characters
  replaced at random by another form (each digit by the digit of a script drawn from the table,
  ASCII letters and punctuation by their full-width or mathematical forms, `fi`, `fl` and `ff`
  by their ligatures), pseudonymises to a text that, read with `folded`, holds no digit of a
  number value and none of the other values' fragments, and that restores as written. Check that
  the generator reaches a replaced character inside each value.

`test_audit.py`

- An entity `Ana María López` and an entity `4111 1111 1111 1111` are reported where a field the
  gateway does not read writes them in mathematical letters or with Arabic-Indic digits; the
  same fields with unrelated text in those forms are not.

`tests/proxy/test_app_forms.py`, both routes:

- Each row of the reproduction table for each value it changes, as a tool result and pasted: the
  value does not reach the upstream in any form, and the answer restores it as written.
- The audit: an unknown top-level `x_note` holding the card in Arabic-Indic digits, with the
  card in ASCII in the user message, is rejected with 500 `leak_audit_failed`.
- The ML rows, `ml`-marked: the ML-only person, in the rows that change it, and the SSN, in the
  rows that change it, with the ML layer on.

Mutation: in turn, drop the folded alternative from the decoded form; drop `holds_folded` from
`_may_decode`; ignore `surface` for the characters of the table; drop `folded` from
`normalize_key`; drop it from `term_body`; drop the zero U+0660, U+0966 or U+0E50; drop each of
the four blocks; keep only the first letter of a ligature's form; let `json_only` read them.
Confirm that a test fails each time.

## Acceptance checklist

- [ ] Every row of the reproduction table is replaced on both routes, as a tool result and
      pasted, with and without ML (record the counts in the pull request).
- [ ] Every existing test passes, but the ones listed under "Changed by this slice", which change
      as listed; `main`'s tests run against the new code fail exactly those.
- [ ] The six evaluation reports are identical to `main`'s.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, usage, threat model, plan README, backlog §16 and CHANGELOG are updated in
      the same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- Superscript and subscript digits, circled and parenthesised numbers, Roman numerals, `º`, `ª`
  and the other compatibility characters that decision 1 leaves.
- Letters of other scripts that look like Latin letters (`аna.lopez@example.org` with a Cyrillic
  `а`), which are other letters.
- A value written in tag characters alone, which some models read as the ASCII they mirror.
- The part of an email before a dash (not a hyphen) inside it.
- An invisible character in place of the space between the words of a term.
- Fold-aware propagation (`STRASSE` for `Straße`, a decomposed `é`), base64, quoted-printable,
  `\x41`.
