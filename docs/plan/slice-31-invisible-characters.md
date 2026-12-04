# Slice 31: values with an invisible character inside

## Goal

In this file an invisible character is written as its Python escape (`\u00ad` for the soft
hyphen); in the rows of references, JSON escapes and percent escapes, the escape is what the text
holds.

The gateway finds a value that holds an invisible character. Text copied from web pages, PDFs,
word processors and chat apps carries characters that take no room on screen: the soft hyphen
U+00AD that hyphenation inserts inside long words and numbers, the zero-width space U+200B that
pages put inside long strings to let them break, the word joiner U+2060 and the byte order mark
U+FEFF, the direction marks U+200E and U+200F and the isolates U+2066 to U+2069 that chat apps
wrap around phone numbers, the zero-width joiners U+200C and U+200D, the variation selectors that
emoji and some names carry. Today every detector reads them as written, so `Ló\u00adpez` is not
`López`, `4111 11\u200b11 1111 1111` has a 16-digit card in neither half, and
`ana.lo\u200bpez@example.org` is found from `pez@` on; the provider's model reads the value as
if they were not there. Slice 30 left the soft hyphen out of scope, with the other invisible
characters, in backlog §16.

After this slice every text is also read with its invisible characters removed, in the decoded
form of slice 28, whose offsets already map back to the text as written. A value found there is
replaced in the text as written, its invisible characters included. Keys and term patterns
ignore invisible characters, so `López` and `Ló\u00adpez` are one entity, and a value restores as
written, as the form seen first.

Measured below: a reproduction through the gateway forwards a value, whole or in part, in 668 of
736 requests on `main` (0.15.0), and in 450 of 828 with the ML layer; the prototype forwards 16,
and 8 with the ML layer, all of them a dictionary term with an invisible character in place of
the space between its words, which this slice leaves.

## Depends on

Slice 30 (merged, released in 0.15.0). Every earlier slice is merged.

## Decisions taken with the maintainer before implementation (2026-12-04)

1. **Which characters.** Every default ignorable code point of Unicode
   (`Default_Ignorable_Code_Point` in `DerivedCoreProperties.txt`): 4,174 code points in 17
   ranges, the soft hyphen, the zero-width space and joiners, the direction marks, embeddings
   and isolates, the word joiner and the invisible operators, the byte order mark, the variation
   selectors, the Hangul fillers, the tag characters and the code points Unicode reserves as
   ignorable. Rejected: all of them but the variation selectors and the zero-width joiner U+200D,
   which emoji use, so a text with an emoji would cost nothing more, but a value with one of them
   inside would still be sent (about 64 more requests of the reproduction); the six characters
   that backlog §16 names (soft hyphen, U+200B, U+200C, U+200D, U+2060, U+FEFF), which leaves the
   direction marks and isolates that chat apps add around phone numbers, among others (about
   280 more). Cost, accepted: a text that holds any of them, an emoji written with U+FE0F
   included, is read in two forms, so every detector runs twice on it, the ML layer included
   (measured: 79 ms to 153 ms with the ML layer on a 600-character text the detection cache had
   not seen).
2. **Restoration.** A value keeps its invisible characters in its surface and restores as
   written, as the form seen first; keys and term patterns ignore them, so `López` and `Ló\u00adpez`
   are one entity. Rejected: surfaces and restored values without them, as escapes restore
   decoded, which is simpler and changes fewer tests but would change names on the way back in
   scripts where these characters spell the word: the zero-width non-joiner of Persian, the
   zero-width joiner of Indic scripts, the variation selectors of Japanese names. This changes 14
   existing tests, listed under "Changed by this slice".

## Decisions made while writing this spec

These follow from the decisions above or from the existing contracts. They are binding.

- **The table.** A new core module, `invisible.py`, writes out the ranges:

  | Range | What |
  |---|---|
  | U+00AD | soft hyphen |
  | U+034F | combining grapheme joiner |
  | U+061C | Arabic letter mark |
  | U+115F–U+1160 | Hangul choseong and jungseong fillers |
  | U+17B4–U+17B5 | Khmer inherent vowels |
  | U+180B–U+180F | Mongolian free variation selectors and vowel separator |
  | U+200B–U+200F | zero-width space, non-joiner and joiner, left-to-right and right-to-left marks |
  | U+202A–U+202E | direction embeddings and overrides |
  | U+2060–U+206F | word joiner, invisible operators, direction isolates, reserved |
  | U+3164 | Hangul filler |
  | U+FE00–U+FE0F | variation selectors |
  | U+FEFF | zero-width no-break space (byte order mark) |
  | U+FFA0 | half-width Hangul filler |
  | U+FFF0–U+FFF8 | reserved |
  | U+1BCA0–U+1BCA3 | shorthand format controls |
  | U+1D173–U+1D17A | musical symbol format controls |
  | U+E0000–U+E0FFF | tags, variation selectors supplement, reserved |

  Python's `unicodedata` does not carry the property, so a test checks the table against what it
  is derived from: every format character (`Cf`) is in it but the prepended concatenation marks
  (U+0600–U+0605, U+06DD, U+070F, U+0890, U+0891, U+08E2, U+110BD, U+110CD), the interlinear
  annotation characters (U+FFF9–U+FFFB) and the Egyptian hieroglyph format controls
  (U+13430–U+1343F), which are visible or delimit text; every other character of it is
  unassigned (`Cn`), a variation selector, or one of U+034F, U+115F, U+1160, U+17B4, U+17B5,
  U+3164 and U+FFA0. Python 3.12 (Unicode 15.0) and 3.13 (15.1) give the same result.
- **Where they are removed.** In the decoded form (architecture §4.6): a run of invisible
  characters is one more kind of sequence, which decodes to nothing. So it is removed in every
  level, together with escapes and encodings, and `&shy;`, `&#8203;`, `\u200b` and `%E2%80%8B`
  decode to an invisible character in one level and are removed in the next. A text that holds
  an invisible character is not its own decoded form, so every detector also reads it without
  them, and the leak audit searches it without them too. With `json_only`, used for a URL's
  surface, they stay.
- **Offsets.** Each sequence a level decodes records how many characters it decoded to, 0 for a
  run of invisible characters and 1 for every other kind, so `Decoded.original` and
  `Decoded.inside_escape` keep mapping both ways. A span of the decoded form maps to a range of
  the text that holds the invisible characters inside the value and none of those around it. A
  span of the text as written that starts or ends strictly inside a run of them, or at either
  end of one, and that a span of the decoded form overlaps, is dropped, as for an escape (the
  ends were added while implementing, see below).
- **Surfaces keep them.** A span's surface is the decoded form of its range with its invisible
  characters kept (`decode(..., keep_invisible=True)`), so it restores as written. A `LITERAL`
  keeps its range as written, as today, so a placeholder written with an invisible character
  inside (`[PERSON\u200b_1]`), found in the decoded form, becomes `[LITERAL_n]` and restores byte
  for byte.
- **Keys ignore them.** `normalize_key` removes them first, so two surfaces that differ only in
  them are one entity, and the allow list, the contextual filter and name linking, which compare
  keys, ignore them.
- **Term patterns ignore them.** `term_body` builds its pattern from the surface without its
  invisible characters. It matches the decoded form of a text, which holds none, and the leak
  audit's folded strings, built from the decoded forms too; it no longer matches a surface that
  holds one as written, which is why the property test of `build_term_pattern` changes. A surface
  with no character left but whitespace raises the `ValueError` that a whitespace-only one does.
- **Dictionary entries.** Two entries, or an entry and one of its aliases, that differ only in
  invisible characters have the same key: two such entries are one term (with two types, an
  error, as today), and such an alias repeats its term, which is an error at start-up, as an
  alias that differs only in case is. A term written with an invisible character matches the
  term written without it.
- **Rules and name linking.** No change: the rules read the decoded form like every detector,
  and `names.py` and `orgs.py` make their word keys with `normalize_key` and their candidate
  patterns with `term_body`.
- **An invisible character between words.** A soft hyphen or a zero-width space in place of the
  space between the words of a term (`Ana\u00adMaría\u00adLópez`) reads as the words written
  together (`AnaMaríaLópez`), which the dictionary does not match written plainly either; the ML
  layer finds the person, not the organisation. These are the 16 requests the prototype forwards (8
  with the ML layer). A soft hyphen in place of the hyphens of an SSN (`078\u00ad05\u00ad1120`)
  reads as `078051120`, found next to an SSN keyword, as written plainly.
- **Tag characters** are removed like the others. A text written in tag characters alone is not
  read as the ASCII they mirror (backlog §16).
- **Cost.** One more search of each text for an invisible character (a character class, in C);
  a text that holds one is read twice by every detector (decision 1). The detection cache keeps
  each form under its own key.
- **No text in errors or logs.** Nothing new raises or logs, but the term error, whose message
  names no text.

## Found while specifying (prototype of 2026-12-04, outside the repository, synthetic data)

Reproduction through the gateway, in process, with mocked upstreams, on both routes. A dictionary
held `Ana María López` (`PERSON`) and `Logística Norte-Sur S.L.` (`ORG`); the rules had their
defaults. Eight values, the SSN `078-05-1120` after `SSN:`, the card `4111 1111 1111 1111`, the
IBAN `ES91 2100 0418 4502 0005 1332`, the DNI `12345678Z`, the phone number `+34 612 345 678`,
`ana.lopez@example.org`, the person and the organisation, and with the ML layer a ninth, a person
nobody lists (`Lucía Fernández Gil`), were each written in 23 ways and sent once as a tool result
and once as the user message: 736 requests, 828 with the ML layer. A value counted as forwarded
when the upstream body, read with JSON escapes, character references and percent escapes decoded
and with every whitespace, hyphen, dash, format character and default ignorable code point
removed, still held a fragment that identifies it: its digits, `lópez`, `nortesur`,
`fernández`, `ana.lo` or `pez@ex`.

| Written as | Example | `main` | `main` with ML | Prototype | Prototype with ML |
|---|---|---|---|---|---|
| Soft hyphen U+00AD inside | `Ló\u00adpez` | 28 of 32 | 16 of 36 | 0 | 0 |
| Zero-width space U+200B inside | `4111 11\u200b11 1111 1111` | 28 | 16 | 0 | 0 |
| Zero-width non-joiner U+200C inside | `ana.lo\u200cpez@example.org` | 32 | 20 | 0 | 0 |
| Zero-width joiner U+200D inside | `ES91 2100 0\u200d418 …` | 32 | 20 | 0 | 0 |
| Word joiner U+2060 inside | `078-0\u20605-1120` | 28 | 16 | 0 | 0 |
| Byte order mark U+FEFF inside | `1234\ufeff5678Z` | 32 | 20 | 0 | 0 |
| Left-to-right mark U+200E inside | `+34 61\u200e2 345 678` | 32 | 20 | 0 | 0 |
| Right-to-left mark U+200F inside | | 32 | 20 | 0 | 0 |
| Left-to-right isolate U+2066 inside | | 32 | 20 | 0 | 0 |
| Pop directional formatting U+202C inside | | 32 | 20 | 0 | 0 |
| Mongolian vowel separator U+180E inside | | 32 | 20 | 0 | 0 |
| Combining grapheme joiner U+034F inside | | 28 | 20 | 0 | 0 |
| Invisible times U+2062 inside | | 32 | 20 | 0 | 0 |
| Variation selector 16 U+FE0F inside | | 32 | 22 | 0 | 0 |
| Hangul filler U+3164 inside | | 28 | 20 | 0 | 0 |
| Soft hyphen for each space or hyphen | `4111\u00ad1111\u00ad1111\u00ad1111` | 20 | 16 | 8 | 4 |
| Zero-width space for each space or hyphen | `Ana\u200bMaría\u200bLópez` | 20 | 16 | 8 | 4 |
| Zero-width space between every character | `a\u200bn\u200ba\u200b.\u200bl\u200bo\u200b…` | 28 | 32 | 0 | 0 |
| Soft hyphen between every character | | 28 | 32 | 0 | 0 |
| Named reference in a page | `Ló&shy;pez` | 28 | 16 | 0 | 0 |
| Decimal reference in a page | `Ló&#8203;pez` | 28 | 16 | 0 | 0 |
| JSON escape in a JSON document | `{"contact": "Ló\u200bpez"}` | 28 | 16 | 0 | 0 |
| Percent escape in a link | `?q=…Ló%E2%80%8Bpez` | 28 | 16 | 0 | 0 |
| **Total** | | **668 of 736** | **450 of 828** | **16** | **8** |

Each row is 32 requests without the ML layer (eight values, both routes, as a tool result and
pasted) and 36 with it. A character inserted "inside" stands once in the middle of a word or
digit group of the value. On `main`, the phone number matcher already reads some values with a
character inside, and the ML layer finds most persons and organisations, the email in some rows,
and none of the numbers. The rows the prototype forwards are the person and the organisation with
an invisible character in place of the space between words; with the ML layer, the organisation
only.

Other findings:

- **The existing suite.** 3873 of 3887 tests pass on the prototype; the 14 that fail are those
  listed under "Changed by this slice".
- **The evaluation corpora** hold no invisible character (0 in every file); the six evaluation
  reports are identical on the prototype.
- **Restoration.** `Hola Ana María Ló\u00adpez, tarjeta 4111 11\u200b11 1111 1111.` then
  `Ana María López otra vez` become `Hola [PERSON_1], tarjeta [CREDIT_CARD_1].` and
  `[PERSON_1] otra vez`, and the answer restores `Ana María Ló\u00adpez` and the card with their
  invisible characters. A Persian text with a zero-width non-joiner (`مریم\u200cنادری`) is forwarded
  unchanged.

## Decisions made while implementing

- **A boundary nobody sees.** The engine property, run with 20,000 examples, found a leak:
  `SSN: 078-05-112\u00ad0 4111 1111 1111 1111` became `SSN: 078-05-112[CREDIT_CARD_1]`. As
  written, the card rule finds `0 4111 1111 1111 1111` right after the soft hyphen (17 digits that
  pass the Luhn check); read without it, the `0` ends the SSN. The span of the text as written
  overlapped the SSN of the decoded form and won the overlap resolution, so most of the SSN was
  sent. The rule of slice 28, which drops a span of the text as written that cuts an escape
  sequence when a span of the decoded form overlaps it, now also drops one that starts or ends at
  either end of a removed run of invisible characters (`Decoded.touches_removed`, engine
  `_misread`). Without the ML layer the reproduction's numbers do not change; with it, none of
  the 828 requests is forwarded instead of 8: the ML layer reads the organisation whole in the
  decoded form, and the pieces it reads in the text as written (`Logística`, `S.L.`), which start
  or end at a soft hyphen, no longer beat it.
- **Removing can join an escape.** The property that compared the decoded form with the kept
  form without its invisible characters found a backslash, a soft hyphen and a backslash:
  removed, the soft hyphen joins two backslashes into an escape the next level decodes, as `%` +
  U+00AD + `40` joins into `%40`. A reader who does not see the character reads them joined too,
  so that stays; the property is restated as above and a test pins the joining.
- **Two more existing tests change**, the slice 29 properties listed above: any Unicode text may
  hold an invisible character, and `%a%64` decodes to `%ad` and then to a soft hyphen.
- **A phone number next to another number.** The engine property separates its values with a
  punctuation mark or a line break other than `) `, because a phone number followed by a space or
  by `) ` and another number reads as one number with it: on `main` too,
  `+34 612 345 678 4111 1111 1111 1111` and `+34 612 345 678) 12345678Z` forward the phone number
  (with a comma, they do not). That gap is not this slice's; it is noted in backlog §9.

## Dependencies to add

None.

## Files

| File | Action |
|---|---|
| `src/aliasgate/invisible.py` | create: the table, the character class, `holds_invisible`, `visible` |
| `src/aliasgate/escapes.py` | change: a run of invisible characters decodes to nothing; `keep_invisible`; widths of sequences |
| `src/aliasgate/engine.py` | change: surfaces keep the invisible characters |
| `src/aliasgate/mapping.py` | change: `normalize_key` removes them |
| `src/aliasgate/terms.py` | change: `term_body` ignores them |
| `src/aliasgate/audit.py` | change: docstrings of `_forms` and `_fold` |
| `tests/test_invisible.py`, `tests/proxy/test_app_invisible.py` | create |
| `tests/test_escapes.py`, `tests/test_engine.py`, `tests/test_mapping.py`, `tests/test_terms.py`, `tests/detectors/test_dictionary.py`, `tests/test_audit.py`, `tests/proxy/test_app_dashes.py` | change: new tests and the changed ones |
| `docs/architecture.md` | change: §1, §4.2, §4.3, §4.6, §8, §10 |
| `docs/usage.md` | change: §5, §6.1, §7, §9 |
| `docs/threat-model.md` | change: risks 1 and 9 |
| `docs/plan/README.md`, `docs/plan/backlog.md`, `README.md` | change: status, backlog §16 |
| `CHANGELOG.md` | change: `Unreleased` entries |

The detectors, the dialects, the restorers, the proxy, the configuration, the metrics, name
linking and the evaluation corpora do not change.

## Specification

Read architecture §4.6 and slice 28's and 29's specifications of the decoded form before
starting.

### Invisible characters (`invisible.py`)

A core module without dependencies:

```python
RANGES: Final[tuple[tuple[int, int], ...]]  # the 17 inclusive ranges of the table, in order
ANY_INVISIBLE: Final[str]  # a regular expression character class of every code point in RANGES

def holds_invisible(text: str) -> bool:
    """Whether the text holds an invisible character."""

def visible(text: str) -> str:
    """The text without its invisible characters."""
```

### Decoded form (`escapes.py`)

- `decode(text, *, json_only=False, keep_invisible=False)`. Unless `json_only` or
  `keep_invisible`, each level also matches `(?P<invisible>` + `ANY_INVISIBLE` + `+)`, the last
  alternative of its pattern, and decodes it to nothing. The docstrings of the module, `decode`
  and `Decoded` say so.
- `_Level` gets `widths: tuple[int, ...]`, the number of characters each sequence decoded to.
  `range_of(index)`: with `k` the last sequence decoded at or before `index`, the range of
  sequence `k` when `index < decoded_at[k] + widths[k]`, otherwise the one character at
  `ends[k] + index - decoded_at[k] - widths[k]`. `forward(position)` after a sequence returns
  `decoded_at[k] + widths[k] + position - ends[k]`.
- `_may_decode` is also true for a text that holds an invisible character, unless `json_only` or
  `keep_invisible`.
- `Decoded.touches_removed(position)`: whether a position of the text is at either end of a run
  of invisible characters that was removed, in any level (added while implementing).

### Engine (`engine.py`)

- `_detect` drops a span of the text as written that starts or ends inside a decoded sequence or
  at either end of a removed run (`_misread`), when a span of the decoded form overlaps it
  (added while implementing).
- `_decoded_surface` decodes the range with `keep_invisible=True`; its docstring and `_surface`'s
  say that the invisible characters are kept.
- Nothing else changes: `_decoded_or_none`, `_masked` and the audit's `_forms` call `decode`
  with its defaults, so the forms they make have the invisible characters removed.

### Keys (`mapping.py`) and terms (`terms.py`)

- `normalize_key(surface)`: invisible characters removed, then every hyphen and dash read as
  `-`, NFKC, case folding, whitespace runs collapsed to one space, stripped. The docstring says
  so.
- `term_body(surface)`: the tokens of `visible(surface)`; with none, the `ValueError` of today.
  The docstrings of `term_body` and `build_term_pattern` say that invisible characters are
  ignored.

### Audit (`audit.py`)

- The docstring of `_forms` says that the decoded form has the invisible characters removed, and
  `_fold`'s that the folded strings include the decoded forms, so a key's pattern needs no
  invisible character.

### Architecture (`docs/architecture.md`)

- §1, the core row: `invisible`.
- §4.2: the comment of `normalize_key` starts with "invisible characters removed"; one sentence:
  `López` and `Ló\u00adpez` are one entity, restored as the form seen first.
- §4.3 step 3: `build_term_pattern` ignores the invisible characters of the surface; the decoded
  form, which it searches too, holds none.
- §4.6: the decoded form also removes every run of invisible characters (`invisible.RANGES`,
  slice 31), and a text that holds one is not its own decoded form; the `decode` signature gets
  `keep_invisible`; surfaces keep them; the cost paragraph names the text with an emoji.
- §8, the audit row: the decoded forms have the invisible characters removed.
- §10, a new row. Decision: every default ignorable code point is removed in the decoded form;
  surfaces keep them and values restore as written; keys and term patterns ignore them (slice
  31). Rejected: all but the variation selectors and U+200D; the six characters of backlog §16;
  surfaces without them. Reason: Unicode's own list of what renders as nothing; a value must not
  get through because of a character nobody sees; the gateway should hand back what it was
  given, and in Persian, Indic scripts and Japanese names these characters are part of the word.

### Documentation

- `docs/usage.md` §5: a term matches a text that writes it with invisible characters inside, and
  its own invisible characters are ignored; the allow list's normalisation removes them; an alias
  that differs from its term only in them is an error.
- `docs/usage.md` §6.1, after the paragraph on hyphens: every value is also found with invisible
  characters inside it (soft hyphen, zero-width space, word joiner, byte order mark, direction
  marks, variation selectors, and the other default ignorable code points of Unicode), written
  as characters or as escapes and references (`&shy;`, `\u200b`); an invisible character in place
  of a space reads as no space.
- `docs/usage.md` §7: a bullet: a value with invisible characters inside is restored as written,
  and is one entity with the same value written without them.
- `docs/usage.md` §9: the audit finds a value with invisible characters inside.
- `docs/threat-model.md` risk 1: replace "a soft hyphen or another invisible character inside a
  value" with what this slice leaves: an invisible character in place of the space between the
  words of a dictionary term, and a value written in tag characters alone. Risk 9: "written
  plainly, with another hyphen or dash, with invisible characters, with JSON escapes, …".
- Backlog §16: a note on this slice, with the reproduction's numbers; still open: an email with a
  dash inside it, digits of other scripts, tag characters read as ASCII, an invisible character
  in place of a space.
- `CHANGELOG.md`, under `Unreleased`: `Fixed`, a value with an invisible character inside was
  forwarded (examples), the audit; `Changed`, one entity for a value written with and without
  them, restored as the form seen first, and an alias that differs from its term only in them is
  an error.

## Tests

Synthetic values only: the values of the reproduction, `example.org` and `example.com` emails.

### Changed by this slice

Decided with the maintainer (decision 2), and two more found while implementing (the last two).
Nothing else may change.

- `tests/proxy/test_app_dashes.py`: the soft hyphen rows recorded as forwarded shrink from every
  value but the phone number to the SSN (`078\u00ad05\u00ad1120` reads as a bare SSN with no keyword
  nearby), the person and the organisation (a soft hyphen in place of the hyphen of `Ana-María`
  and `Norte-Sur` reads as no hyphen). The 12 cases of the card, the IBAN, the DNI, the NIE, the
  CIF and the email, on both routes, move from
  `test_an_email_with_a_dash_inside_and_a_soft_hyphen_are_sent` to
  `test_a_value_joined_by_a_hyphen_or_a_dash_does_not_reach_the_upstream`, which also checks that
  the answer restores them as written. The comment above `FORWARDED` says why.
- `tests/test_mapping.py`: `test_a_key_keeps_the_soft_hyphen` becomes
  `test_a_key_drops_the_soft_hyphen`, `normalize_key("078\u00ad05") == "07805"`.
- `tests/test_terms.py`: `test_pattern_always_matches_its_own_stripped_surface` becomes
  `test_pattern_always_matches_its_own_visible_stripped_surface`: for a surface with a visible
  character other than whitespace, the pattern fully matches `visible(surface).strip()`.
- `tests/test_escapes.py`: `test_percent_encoding_and_html_references_decode_back_to_the_text`
  becomes `..._decode_back_to_the_visible_text`: its texts are any Unicode text, so they may hold
  an invisible character, which the decoded form no longer holds; it compares with
  `visible(text)`. It passed on the prototype only because its 300 examples drew none; a run of
  2,000 found it (decision 1).
- `tests/test_escapes.py`:
  `test_the_ranges_of_encoded_text_are_contiguous_and_decode_to_their_character` reads the form
  with `keep_invisible=True`, whose ranges it checks: its pieces build `%a%64`, which decodes to
  `%ad` and then to a soft hyphen, which the decoded form removes, leaving a gap between ranges. A
  run of 20,000 found it.

### New tests

`test_invisible.py`

- `RANGES` is sorted, its ranges are disjoint and not adjacent, and they hold 4,174 code points.
- Every `Cf` character of `unicodedata` is in `RANGES` but the 32 listed above; every other
  character in `RANGES` is `Cn`, has `VARIATION SELECTOR` in its name, or is one of U+034F,
  U+115F, U+1160, U+17B4, U+17B5, U+3164 and U+FFA0.
- `visible` removes each of the 15 characters of the reproduction, U+E0041 and U+E01EF, and keeps
  `-`, U+0020, U+00A0, U+2009, letters, digits, U+0600 and U+FFF9; `holds_invisible` agrees.
- `ANY_INVISIBLE` matches the first and the last code point of each range and none of the code
  points just outside them.
- property: `visible(text)` is `text` without the code points of `RANGES`, and
  `holds_invisible(text)` is whether they differ.

`test_escapes.py`

- `decode("Ló\u00adpez")` gives `López`, `changed`; `original` maps `López` to the whole range
  and `ó` to its own; `original` of `pez` starts after the soft hyphen.
- A run of three invisible characters is removed as one sequence; `inside_escape` is true for
  the positions between them and false at its ends.
- `Ló&shy;pez`, `Ló&#8203;pez`, `Ló\u200bpez` (JSON escape), `Ló%E2%80%8Bpez` and `Ló%C2%ADpez`
  decode to `López`, each range mapping back over the whole escape.
- `json_only=True` keeps the invisible characters; `keep_invisible=True` keeps them and still
  decodes `&eacute;`; neither changes a text that holds only invisible characters.
- A text that holds only an escape and an invisible character in either order decodes both.
- property: a text without `\`, `%` or `&` decodes to `visible(text)`, and every character of the
  decoded form maps back to an equal character.
- property: for texts built from letters, escapes, their pieces and invisible characters, the
  decoded form holds no invisible character, and every character of it maps back to a range
  whose decoded form, decoded on its own, is that character (changed while implementing).
- Removing an invisible character joins the pieces of an escape it stood inside:
  `ana%\u00ad40example.org` decodes to `ana@example.org`, and keeps the `%` with
  `keep_invisible=True`.
- `touches_removed` is true at both ends of a removed run, written as characters or as `&shy;`,
  and false inside it, elsewhere, and after a sequence that decodes to a character.

`test_mapping.py`

- `normalize_key` drops each of the 15 characters of the reproduction; `Ló\u00adpez` and `López`
  have the same key.

`test_terms.py`

- `build_term_pattern("Ló\u00adpez")` matches `López` and `lópez`, and not `Ló pez`.
- A surface made of invisible characters and whitespace only raises `ValueError`.

`detectors/test_dictionary.py`

- A term written with a soft hyphen matches the text written without it, with the term's type.
- An alias that differs from its term only in a zero-width space raises `ValueError` naming the
  entry; two entries that differ only in one, with one type, give one term; with two types,
  raise.

`test_engine.py`

- Each value of the reproduction with each of the 15 characters inside is replaced over its
  whole range, the character included, and the mapping restores the value as written.
- `Ló\u00adpez` in one text and `López` in another: one placeholder, restored as the form seen
  first.
- A placeholder written with a zero-width space inside becomes `[LITERAL_1]` and restores byte
  for byte.
- The allow list `Ana María López` drops a detection of `Ana María Ló\u00adpez`.
- A text whose only invisible characters stand outside every value is replaced as without them.
- `SSN: 078-05-112\u00ad0 4111 1111 1111 1111` becomes `SSN: [NATIONAL_ID_1] [CREDIT_CARD_1]`
  (added while implementing).
- property: a text built from the reproduction's values, words and separators that hold a
  punctuation mark or a line break, with
  invisible characters inserted at random positions (inside values, between them, at their
  edges), pseudonymises to a text whose `visible` form equals the pseudonymised text without
  them, with the same placeholders. Check that the generator reaches a character inside each
  value.

`test_audit.py`

- An entity `Ana María López` and an entity `4111 1111 1111 1111` are reported where a field the
  gateway does not read writes them with a zero-width space or a left-to-right mark inside; the
  same fields without them are not.

`tests/proxy/test_app_invisible.py`, both routes:

- Each row of the reproduction table for each value, as a tool result and pasted: the value does
  not reach the upstream in any form, and the answer restores it as written, except the person
  and the organisation in the two rows with an invisible character for each space or hyphen,
  which are recorded as forwarded.
- The audit: an unknown top-level `x_note` holding `Ana María Ló\u200bpez`, with
  `Ana María López` in the user message, is rejected with 500 `leak_audit_failed`.
- The ML rows, `ml`-marked: the ML-only person and the SSN of every row but the two above, with
  the ML layer on.

Mutation: in turn, drop the invisible alternative from the decoded form; give every sequence the
width 1; ignore `keep_invisible` in surfaces; drop `visible` from `normalize_key`; drop it from
`term_body`; drop `holds_invisible` from `_may_decode`; drop the range U+200B–U+200F, U+2060–
U+206F, U+FE00–U+FE0F or U+E0000–U+E0FFF; let `json_only` remove them. Confirm that a test fails
each time.

## Acceptance checklist

- [ ] Every row of the reproduction table is replaced on both routes, as a tool result and
      pasted, with and without ML, but the requests left on purpose (record the counts in the
      pull request).
- [ ] Every existing test passes, but the 14 listed under "Changed by this slice", which change
      as listed; `main`'s tests run against the new code fail exactly those.
- [ ] The six evaluation reports are identical to `main`'s.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, usage, threat model, plan README, backlog §16 and CHANGELOG are updated in
      the same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- An invisible character in place of the space between the words of a term
  (`Ana\u00adMaría\u00adLópez`), which reads as the words written together.
- A value written in tag characters alone, which some models read as the ASCII they mirror.
- The part of an email before a dash (not a hyphen) inside it.
- Digits of other scripts (full-width `０７８`), which the checksums reject.
- Fold-aware propagation (`STRASSE` for `Straße`, a decomposed `é`), base64, quoted-printable,
  `\x41`.
