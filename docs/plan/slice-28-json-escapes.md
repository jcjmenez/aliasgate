# Slice 28: values written with JSON escapes

## Goal

The gateway finds a value written with JSON string escapes inside a text. A tool result is often
a JSON document serialised into one string, and Python's `json.dumps` writes every non-ASCII
letter as `\uXXXX` and every line break as `\n` by default. Today the detectors read those
escapes as plain characters: `Jos\u00e9 P\u00e9rez` does not match the dictionary term
`José Pérez`, the `n` of a `\n` written right before a value sticks to it and breaks its word
boundary (`IBAN:\nES91 …`), and an email with escaped letters is replaced only from inside its
last escape on. The provider's model reads the escapes without effort, so the value leaks. The leak
audit has the same blind spot, so it does not stop such a request either.

After this slice the engine reads every text twice: as written, and with its JSON escapes
decoded. A value found in either form is replaced in the text as written, escapes included, and
gets the decoded surface, so `{"customer": "Jos\u00e9 P\u00e9rez"}` becomes
`{"customer": "[PERSON_1]"}` and the answer restores `José Pérez`. The leak audit also searches
the decoded form of every string. A text with no escape sequence is processed exactly as today.
Measured below: a reproduction through the gateway forwards a value, whole or in part, in 44 of
60 requests on v0.13.0, and in 18 of 72 with the ML layer; the prototype forwards none.

## Depends on

Slice 27 (v0.13.0 released). Every earlier slice is merged.

## Decisions taken with the maintainer before implementation (2026-12-01)

1. **Every JSON escape.** The decoded form decodes `\"`, `\\`, `\/`, `\b`, `\f`, `\n`, `\r`,
   `\t` and `\uXXXX` (with surrogate pairs joined into one character). Rejected: decoding only
   `\uXXXX`, `\"`, `\\` and `\/`, which leaves the 20 leaks of the reproduction where a value
   follows a `\n` or a `\t`.
2. **Both forms, for every detector.** Every detector runs on the text as written and, when the
   decoded form differs, on the decoded form too; the spans of both are joined in the
   coordinates of the text as written. Nothing found today is lost. Rejected: the decoded form
   only, whose regression Hypothesis found at once: in `Bob\bob` (as in the Windows path
   `C:\Users\bob`) `\b` decodes to a backspace and the second `bob` disappears. The audit
   rejects that request, so nothing leaks, but today the value is replaced. Also rejected: the
   ML layer on the decoded form only, which halves its cost on texts with escapes but can lose
   what it finds today in the text as written.
3. **Every level.** A JSON document inside a string field of another JSON document holds
   `\\u00e9` and `\\n`, which one level decodes to `\u00e9` and `\n`. The decoded form decodes
   level after level until a level decodes nothing. Rejected: one level, which leaves the 8
   leaks of nested documents. A cap of eight levels was added while writing this spec, after
   measuring the cost of a chain of levels (see below).
4. **The decoded surface.** An entity found through escapes gets the decoded text of its range
   as its surface, so the answer restores `José Pérez`, and the same value written plainly and
   with escapes is one entity with one placeholder. `LITERAL` entities keep the text as written,
   so that they restore byte for byte. Rejected: the surface as written, which restores
   `Jos\u00e9 P\u00e9rez` into the answer and gives the two forms of a value two placeholders.

## Decisions made while writing this spec

These follow from the decisions above or from the existing contracts. They are binding.

- **The decoded form.** One level replaces each escape sequence of decision 1 by its character
  and leaves everything else as it is: a backslash before any other character (`\x41`, `\a`,
  `\[`), an incomplete or non-hexadecimal `\u` (`\u12`, `\uZZZZ`), a trailing backslash, and a
  lone surrogate (`\ud83d` not followed by a low surrogate escape, or a low surrogate escape on
  its own), whose character a JSON string cannot carry on its own and which Python cannot
  encode to UTF-8. Each character of the decoded form comes from one range of the text: a
  whole escape sequence (2, 6 or 12 characters) or one character copied. The ranges follow one
  another and cover the text. The next level decodes the result the same way, while a level
  decodes anything and at most eight times; the ranges of the last level are composed back to
  the text as written. A text with no escape sequence that decodes is its own decoded form, and
  the engine processes it exactly as today.
- **Eight levels at most.** `\u005c` decodes to a backslash, so a chain such as
  `\u005cu005cu005c…u00e9` adds one level every five characters. Measured on the prototype
  without a cap, a chain of 3,000 levels (15,001 characters) took 980 ms to decode, and the cost
  grows with the square of the length, so a request of the allowed 10 MB could hold the gateway
  for hours. Real documents nest one or two levels. A value nested more than eight levels deep
  is detected in the eighth level's form; reading it would take the model the same nine
  decodings, and the threat model names it as a residual risk.
- **Where it applies.** In the engine, to every text of the batch, text slots and label slots
  alike. The dialects do not change: they keep parsing JSON bodies, tool-call arguments and
  tool inputs as today, and the strings they hand to the engine are what may hold escapes (a
  tool result or a user message holding a JSON document, a string field of a parsed document
  that itself holds one).
- **Detection.** For a text whose decoded form differs, every detector the text would get
  today (the literal detector, the detectors, and the contextual ones unless the text is a
  label) runs on both forms. The spans of the decoded form are moved to the ranges of the text
  as written that their characters came from. A span of the text as written that starts or
  ends strictly inside an escape sequence, and that a span of the decoded form overlaps, is
  dropped: it is an artefact of reading the escape as characters (`nana.ruiz@example.com` for
  `\nana.ruiz@example.com`). Then the allow list, the role-word and tool-name filter of
  contextual detectors (both by the decoded surface), URL absorption and overlap resolution run
  on all spans together, as today.
- **Surfaces and keys.** The surface of a span is the decoded form of its range of the text as
  written; the key is made from that surface. A `LITERAL` span's surface is its range as
  written, and its key is that exact text, as today. A placeholder written with escapes
  (`[PERSON\u005f1]`), which the literal detector finds in the decoded form, therefore becomes a
  `LITERAL` that restores to `[PERSON\u005f1]`; today it is forwarded unchanged, and a model that
  echoes `[PERSON_1]` gets it restored to the real value of `PERSON_1`.
- **Name linking and propagation** search both forms of each text. A match in the decoded form
  is moved to the range of the text as written; whether it starts with an upper-case letter,
  and its key, are read on its decoded surface. Matches are taken in the order of their ranges.
- **Replacement.** The whole range, escape sequences included, becomes the placeholder, which
  is ASCII and needs no escape inside any JSON string: `Hello,\nAna Ruiz` becomes
  `Hello,\n[PERSON_2]`, `Jos\u00e9 P\u00e9rez` becomes `[PERSON_1]`.
- **`analyze`** returns the ranges of the text as written, as today, so the evaluation harness
  is unchanged.
- **Leak audit.** Every string, key and number of the outbound body is searched as today and,
  when its decoded form differs, its decoded form too, both ways (term pattern and folded key).
  A value written with escapes in a field the gateway forwards unchanged (`x_note:
  "mar\u00eda.n\u00fa\u00f1ez@example.com"`) then rejects the request when the value is
  detected elsewhere.
- **Restoration** does not change. A placeholder restores to the decoded surface, so the round
  trip of a value written with escapes gives its decoded form (`José Pérez` for
  `Jos\u00e9 P\u00e9rez`), as `ACME` restores as `Acme` when `Acme` came first. A decoded
  surface may hold a `"`, a backslash or a line break where the text held its escape; restored
  into a structured output answer, that gives the invalid JSON described in backlog §10, as a
  plain value holding those characters does today.
- **Cost.** Detection runs twice on a text that holds an escape sequence, the ML layer
  included: pasted code and JSON documents with line breaks are such texts. The detection cache
  stores the decoded form under its own key, so a resent history is served from the cache.
  `detector_seconds` counts both runs. Decoding is linear in the length of the text per level.
- **Determinism and append stability** hold: the decoded form depends only on the text.
- **No text in errors or logs.** The new module raises nothing and logs nothing, and the repr
  of its result shows no text.

## Found while specifying (prototype of 2026-12-01, outside the repository, synthetic data)

Reproduction through the gateway, in process, with mocked upstreams, on both routes
(`gpt-4.1-mini`, `claude-sonnet-5-5`). A dictionary held `José Pérez` and `Ana Ruiz` (`PERSON`),
`Ibérica Logística S.L.` (`ORG`) and `Proyecto Águila` (`PROJECT`); the rules had their defaults.
Each value sat in a JSON document written with `json.dumps` (non-ASCII letters as `\uXXXX`), sent
once as a tool result (OpenAI `tool` message content, Anthropic `tool_result` content) and once
pasted into the user message. A value counted as forwarded when the upstream body, with its JSON
escapes decoded, still contained it, and in part when it contained a fragment that identifies it
(`mar\u00eda.n` of an email).

| Value, as the document holds it | v0.13.0 | v0.13.0 with ML | Prototype, with and without ML |
|---|---|---|---|
| Dictionary person, `Jos\u00e9 P\u00e9rez` | forwarded | replaced | replaced |
| Dictionary organisation, `Ib\u00e9rica Log\u00edstica S.L.` | forwarded | replaced | replaced |
| Dictionary project, `Proyecto \u00c1guila` | forwarded | replaced | replaced |
| Email, `mar\u00eda.n\u00fa\u00f1ez@example.com` | part forwarded | part forwarded | replaced |
| Dictionary person after a line break, `Hello,\nAna Ruiz will call.` | forwarded | replaced | replaced |
| Dictionary person after a tab, `id\tAna Ruiz` | forwarded | replaced | replaced |
| IBAN after a line break, `IBAN:\nES91 2100 0418 4502 0005 1332` | forwarded | forwarded | replaced |
| DNI after a tab, `dni\t12345678Z` | forwarded | forwarded | replaced |
| Phone after a line break, `Call:\n+34 612 345 678` | replaced | replaced | replaced |
| Email after a line break, `Mail:\nana.ruiz@example.com` | replaced with the `n` | replaced with the `n` | replaced |
| Dictionary person in escaped quotes, `Ask \"Ana Ruiz\" first.` | replaced | replaced | replaced |
| Nested document, `{\"customer\": \"Jos\\u00e9 P\\u00e9rez\"}` | forwarded | replaced | replaced |
| Nested document, `{\"note\": \"Hi\\nAna Ruiz\"}` | forwarded | replaced | replaced |
| The same document without escapes (control) | replaced | replaced | replaced |
| `Sr. P\u00e9rez` in a tool result, `José Pérez` in the user message | forwarded | replaced | replaced |
| The email in plain text in the user message, escaped in a tool result | part forwarded | part forwarded | replaced |
| ML person, `Luc\u00eda Fern\u00e1ndez called` | – | replaced | replaced |
| ML person after a line break, `Order 41.\nLaura Gomez called` | – | forwarded | replaced |
| ML address, `Calle Mayor 12, M\u00e1laga` | – | replaced | replaced |

Each row ran on both routes, and the first 14 both as a tool result and pasted: 60 requests
without ML (44 forwarding a value or part of one on v0.13.0, none rejected), 72 with ML (18
forwarding). The prototype forwards none and rejects none.

The engine's output for some of these documents (dictionary and rules, person and organisation
linking on, one batch with `Customer José Pérez asked.` first):

| Text | v0.13.0 | Prototype | Restored by the prototype |
|---|---|---|---|
| `{"customer": "Jos\u00e9 P\u00e9rez", "contact": "Sr. P\u00e9rez"}` | unchanged | `{"customer": "[PERSON_1]", "contact": "Sr. [PERSON_1_B]"}` | `{"customer": "José Pérez", "contact": "Sr. Pérez"}` |
| `{"note": "Mail:\nana.ruiz@example.com"}` | `{"note": "Mail:\[EMAIL_1]"}` | `{"note": "Mail:\n[EMAIL_1]"}` | the input |
| `{"email": "mar\u00eda.n\u00fa\u00f1ez@example.com"}` | `{"email": "mar\u00eda.n\u00fa\[EMAIL_2]"}` | `{"email": "[EMAIL_2]"}` | `{"email": "maría.núñez@example.com"}` |
| `{"note": "Hello,\nAna Ruiz will call. IBAN:\nES91 2100 0418 4502 0005 1332"}` | unchanged | `{"note": "Hello,\n[PERSON_2] will call. IBAN:\n[IBAN_1]"}` | the input |
| `{"payload": "{\"customer\": \"Jos\\u00e9 P\\u00e9rez\"}"}` | unchanged | `{"payload": "{\"customer\": \"[PERSON_1]\"}"}` | `{"payload": "{\"customer\": \"José Pérez\"}"}` |

Other findings:

- **The leak audit.** With `maría.núñez@example.com` and the IBAN in the user message, an
  unknown top-level field `x_note` (forwarded unchanged and searched by the audit) holding
  `mar\u00eda.n\u00fa\u00f1ez@example.com`, or `IBAN:\nES91 2100 0418 4502 0005 1332`, is
  forwarded by v0.13.0 and rejected with 500 `leak_audit_failed` by the prototype. The same
  field holding the plain email is rejected by both.
- **Placeholders written with escapes.** `{"note": "ask [PERSON\u005f1]"}` is forwarded
  unchanged by v0.13.0 and becomes `{"note": "ask [LITERAL_1]"}` with the prototype, restored
  to the input.
- **Windows paths** with the dictionary term `Bob`: `C:\Users\bob\notes` and
  `{"path": "C:\\Users\\bob"}` give `[PERSON_2]` for `bob` on both. With the decoded form only,
  the first stays unchanged (decision 2).
- **The existing suite.** Against the prototype, all 2843 tests pass unchanged. Two earlier
  prototype variants each failed one: the decoded form only failed the restoration property of
  `tests/eval/test_metrics.py` on `Bob\bob`, and decoded surfaces for `LITERAL` failed
  `test_backslashes_and_brackets_around_values_round_trip` on `\\[PERSON_1\]`.
- **The evaluation corpora** hold no text with an escape sequence (0 of every file), so the six
  evaluation reports cannot change.
- **Cost** (prototype, one level at a time in pure Python): a 268,000-character tool result of
  2,000 records written with escapes decodes in 12.7 ms; 194,000 characters without escapes are
  checked in 1.5 ms.

## Decisions made while implementing

- **Ranges stored per escape sequence.** The prototype kept two integers per character of the
  decoded form, which for a 10 MB request would take hundreds of megabytes. `Decoded` keeps,
  per level, only the sequences it decoded: each one's index in the decoded form and its range
  in the level before. A copied character's range follows from the last sequence before it, by
  bisection, and `original` and `inside_escape` walk the levels. Memory grows with the number of
  escapes, not with the text.
- **One expression, read left to right.** A surrogate pair, then any `\u` with four hex digits,
  then a one-letter escape, so `\\u00e9` reads as an escaped backslash followed by `u00e9`, as
  a JSON parser reads it. The letters are matched case-sensitively (`\N` and `\U` are not JSON
  escapes). A lone surrogate is skipped by the scan and copied with the text that follows it.
- **Filters after moving.** `_run` returns each span with whether its detector is contextual;
  the contextual filter and the allow list run after the decoded form's spans are moved, both
  on `_surface` of the text as written, so the two forms are filtered the same way.
- **The artefact check** compares a span that cuts an escape with every moved span. Moved spans
  may overlap each other (two detectors), so `_Bounds`, which assumes disjoint spans, does not
  fit; the check runs only for spans that cut an escape, which are few.
- **Texts without escapes cost what they did.** The first push failed CI on Python 3.12: the
  timing test `test_organisation_words_nobody_detected_are_searched_once_per_text` took 15.2 s
  against its 15 s limit, because step 2b and propagation built and sorted a list of matches
  and decoded a surface for each of the million entity and text pairs. A text without escapes
  now has `None` as its decoded form; propagation keeps the original loop over `finditer` for
  it, and name linking picks each text's search function once (`_occurrence` as before, or
  `_decoded_occurrence`). Measured under coverage, the two timing tests take 3.07 s and 2.20 s,
  against 3.04 s and 2.17 s on `main`.
- **Helpers.** `engine._surface` (decoded, or as written for a `LITERAL`),
  `engine._decoded_surface`, `engine._decoded_or_none`, `engine._matches` (both forms, moved,
  in order), `engine._overlap`, `engine._propagate` (one match of step 3), `engine._alone` (one
  match of step 2b), `_NameLinker._decoded_occurrence` and `audit._forms`.
- **Proxy tests in one new file.** `tests/proxy/test_app_escapes.py` runs every row of the
  reproduction on both routes, as a tool result and pasted, against an upstream that echoes the
  placeholders it receives, and judges what reached it with its own decoder of JSON escapes. The
  ML rows are an `ml`-marked test in the same file.
- **Tests added beyond the list**, mostly to kill mutants that survived the listed ones: a span
  that ends inside an escape; the contextual filter (`us\u0065r` is not a person) and the allow
  list read the decoded surface; a capitalised name word written with an escaped capital
  (`\u0042rown` after `Rose Brown`) is replaced; the audit still finds a value that decoding
  hides (`C:\Users\bob`); an escaped key, and escapes without an entity, in the audit; a chain
  of 3,000 levels decodes eight.
- **Measured** (2026-12-02, the reproduction of this file run against the implementation):
  0 of 60 requests forward a value without ML, 0 of 72 with ML, none rejected. The engine
  outputs of the second table match the prototype. The six evaluation reports are identical to
  `main`'s. `main`'s 2843 tests pass against the new code. The suite has 2972 tests (not `ml`)
  at 100% coverage, and the 14 `ml` tests pass offline.
- **Mutation:** 24 mutants, 24 killed: each item of the Tests section (with "skip the text as
  written" applied only to texts with escapes), plus decoded spans left unmoved, the contextual
  filter, the allow list and the propagation case check reading the text as written, the audit
  searching only the decoded form, one-letter escapes matched in any case, and three off-by-one
  or never-true mutants in the level arithmetic. Five needed the extra tests above.
- **Stress:** at 20,000 examples each, the two new properties of `test_escapes.py`, the new
  engine property and the existing round-trip, audit, restoration and invariant properties pass
  (56 tests).
- **Cost:** a 268,000-character tool result with escapes decodes in 7.2 ms, 194,000 characters
  without escapes are checked in 0.3 ms, and a `\u005c` chain of 1,000,001 characters (200,000
  levels) stops after eight in 3.2 ms.

## Dependencies to add

None.

## Files

| File | Action |
|---|---|
| `src/aliasgate/escapes.py` | create: `Decoded`, `decode`, `MAX_LEVELS` |
| `src/aliasgate/engine.py` | change: detection, surfaces, name linking and propagation on both forms; replacement and `analyze` in the coordinates of the text as written |
| `src/aliasgate/audit.py` | change: search the decoded form of every string too |
| `tests/test_escapes.py` | create |
| `tests/test_engine.py`, `tests/test_audit.py` | change: new tests only |
| `tests/proxy/test_app_escapes.py` | create: the reproduction through the gateway, both routes |
| `docs/architecture.md` | change: §1 (module table), §4.1, §4.3, new §4.6, §8, §10 |
| `docs/usage.md` | change: §6, §6.2, §7, §9 |
| `docs/threat-model.md` | change: risks 1 and 9 |
| `docs/plan/README.md`, `docs/plan/backlog.md`, `README.md` | change: status, backlog §16 |
| `CHANGELOG.md` | change: `Unreleased` entries |

The dialects, the detectors, the mapping, the restorers (`restore`, `StreamRestorer`), the
proxy, the configuration, the metrics and the evaluation corpora do not change.

## Specification

Read slice 03, architecture §3.3, §4 and §8, and slice 10 before starting.

### Decoded form (`escapes.py`, a core module)

```python
MAX_LEVELS: Final = 8

@dataclass(frozen=True, slots=True)
class Decoded:
    """A text with its JSON string escapes decoded, and the range of the text each character
    came from. Its repr shows no text."""

    text: str  # the decoded form; the text itself when nothing decoded

    @property
    def changed(self) -> bool:
        """Whether any escape sequence was decoded."""

    def original(self, start: int, end: int) -> tuple[int, int]:
        """The range of the text that the decoded form's [start, end) came from; an empty
        range maps to itself."""

    def inside_escape(self, position: int) -> bool:
        """Whether a position of the text lies strictly inside an escape sequence that was
        decoded."""

def decode(text: str) -> Decoded:
    """The decoded form of a text: its JSON string escapes decoded level after level, at most
    MAX_LEVELS times, while a level decodes anything."""
```

- One level decodes as the decisions above say; a high surrogate escape followed at once by a
  low surrogate escape decodes to one character from 12 characters.
- `original` composes the levels: a character of the last level comes from a range of the text
  as written. With `changed` False it returns its arguments.
- How the ranges are stored is free, but decoding is linear in the length of the text per
  level, and a text without a backslash costs one search.
- The fields that hold the ranges, and `text`, are excluded from the repr.

### Engine (`engine.py`)

The public interface does not change. Inside `_analyze`, each text gets `decode(text)`:

- **Step 1.** Each detector runs on the text and, when `changed`, on the decoded form; the
  decoded form's spans are moved with `original`. A span of the text as written whose `start` or
  `end` is `inside_escape` and that a moved span overlaps is dropped. The contextual filter and
  the allow list compare keys of decoded surfaces. URL absorption and overlap resolution are
  unchanged and see all spans.
- **Step 2.** A span's surface is `decode(text[start:end]).text`, except for `LITERAL`, whose
  surface is `text[start:end]`.
- **Step 2b.** A candidate's occurrences are its matches in both forms, moved, in order of
  range; the surface checked is the decoded surface of the range.
- **Step 3.** Each entity's matches are searched in both forms, moved and taken in order of
  range; `capitalised` is checked on the decoded surface.
- **Step 4** replaces the ranges of the text as written. `analyze` returns those ranges.

### Leak audit (`audit.py`)

`audit_outbound` searches, for every string, key and number it searches today, also
`decode(value).text` when `changed`. The signature does not change; the docstring says so.
`whole_fields` values are compared as today, by the key of the value.

### Architecture (`docs/architecture.md`)

- §1, the module table: `escapes.py` in the core.
- §4.1: one sentence that every text is analysed in two forms (§4.6) and that `analyze`
  returns ranges of the texts as given.
- §4.3: steps 1, 2, 2b and 3 refer to §4.6 where they search a text or take a surface.
- New §4.6 **Text written with JSON escapes**: the decoded form (escapes, levels, the cap and
  why, what stays as written), detection on both forms and the dropped artefact spans,
  surfaces (`LITERAL` excepted), name linking and propagation, replacement, cost, and that a
  text without escapes is processed as before.
- §8, the audit row: "every string value, key and number, and the decoded form of each that
  holds JSON escapes (§4.6)".
- §10, a new row. Decision: every text is read as written and with its JSON escapes decoded, up
  to eight levels; a value found in either form is replaced in the text as written and gets the
  decoded surface (slice 28). Rejected: the decoded form only; one level; decoding only texts
  that parse as JSON; restoring the form as written. Reason: the decoded form only loses what
  backslashes in paths and code hide (`C:\Users\bob`); nested documents need more than one
  level; a document cut into a string (a truncated tool result, JSON inside prose) does not
  parse; the decoded surface makes the plain and the escaped value one entity.

### Documentation

- `docs/usage.md` §6, after the layers paragraph: every text is also read with its JSON escapes
  decoded, so a tool result written by `json.dumps` (`Jos\u00e9 P\u00e9rez`, a line break
  written `\n` right before an IBAN) is detected; the whole escaped range is replaced; texts
  nested up to eight levels.
- `docs/usage.md` §6.2: a text holding escape sequences, such as pasted code or a JSON
  document, is read twice by the ML layer; the cache serves resent history.
- `docs/usage.md` §7: a value written with escapes comes back decoded in the answer
  (`José Pérez`).
- `docs/usage.md` §9: the leak audit also searches each string with its escapes decoded.
- `docs/threat-model.md` risk 1: values written with JSON string escapes are found (slice 28);
  still sent as written: other encodings (percent-encoding, HTML entities, base64, escapes of
  programming languages such as `\x41`, `\U0001F600` or `\N{...}`), and a value nested more than
  eight levels deep. Risk 9: the audit decodes JSON escapes in the fields it searches.
- Backlog §16: the last sentence of its first paragraph (the audit cannot see a JSON-escaped
  value) is removed. The note on this slice, added with this spec, stays: fold-aware
  propagation stays open, and other encodings join it.
- `CHANGELOG.md`, under `Unreleased`, `Fixed`: a value written with JSON string escapes inside
  a text, or right after a `\n` or `\t` written as two characters, was forwarded whole or in
  part; the engine now detects on the text and on its decoded form and replaces the whole
  range. The leak audit searches decoded forms too. A placeholder written with escapes becomes
  a literal.

## Tests

Synthetic values only: the dictionary terms and rule values of the reproduction, `example.com`
emails.

### Changed by this slice

None. Every existing test passes unchanged; a failing one is a contradiction to report, not an
expectation to edit.

### New tests

`test_escapes.py`

- Each escape of decision 1 decodes to its character, `\u00E9` and `\u00e9` alike.
- A surrogate pair decodes to one character; a lone high surrogate, a lone low surrogate and a
  high surrogate followed by a non-surrogate escape stay as written.
- `\x41`, `\a`, `\[`, `\u12`, `\uZZZZ` and a trailing backslash stay as written.
- A text without escapes: `text` is the text, `changed` is False, `original` returns its
  arguments.
- Two and three levels decode (`\\u00e9`, `\\\\u00e9`); a `\u005c` chain of nine levels stops
  after eight, leaving one level undecoded.
- `original` of each character of `a\u00e9\n` gives `(0, 1)`, `(1, 7)`, `(7, 9)`; across levels
  `\\u00e9` gives `(0, 7)`; an empty range maps to itself.
- `inside_escape` is True strictly inside a decoded sequence and False at its edges.
- The repr holds no character of the text.
- property: for any string without a backslash, `decode` of its `json.dumps` body
  (`ensure_ascii` True and False) gives it back, and so does `decode` of the body of the
  `json.dumps` of that body (two levels).
- property: for any string, the ranges of the decoded form's characters are increasing,
  contiguous, cover the text, and each one decodes to its character.

`test_engine.py`

- `{"customer": "Jos\u00e9 P\u00e9rez"}` with the dictionary term `José Pérez` becomes
  `{"customer": "[PERSON_1]"}` and restores to `{"customer": "José Pérez"}`.
- The plain value in one text and the escaped value in another give one entity.
- After `\n`: a dictionary term, an IBAN and a DNI are replaced without the escape; an email
  is replaced without the `n` (`Mail:\n[EMAIL_1]`).
- An email with escaped letters is replaced whole.
- A nested document (`\\u00e9`, `\\n`) is replaced as the second table says.
- A shorter form written with escapes (`Sr. P\u00e9rez`) is a variant of the person found in
  plain text (step 2b), and propagation replaces the escaped full name in another text.
- `[PERSON\u005f1]` becomes `[LITERAL_1]` and restores byte for byte.
- `C:\Users\bob\notes` and `Bob\bob` with the term `Bob` replace every `bob` (both forms).
- A text without escapes gives exactly today's spans and output (one test per detector kind).
- `analyze` returns ranges of the text as written for a span found in the decoded form.
- A detector that sees only the decoded form is still called on the text as written too (a
  recording fake detector), and a contextual detector is not called on either form of a label.
- property: for any batch of texts built from tokens that include `\`, `n`, `t`, `u00e9`, `"`
  and the words of a fake detector, no surface of a non-`LITERAL` entity whose key has at
  least three characters is found by its term pattern in an output text or in its decoded
  form, as `test_no_detected_surface_remains_in_the_output` checks for the output alone.

`test_audit.py`

- An entity written with `\u` escapes, or after a `\n`, in a field the gateway does not read is
  reported; the same field without the entity is not.
- A nested document in such a field is reported.

`tests/proxy/test_app_escapes.py`, both routes:

- Each row of the reproduction table: the value does not reach the upstream in any form, and
  the answer restores it.
- The audit row: `x_note` holding the escaped email is rejected with 500 `leak_audit_failed`.

Mutation: in turn, skip the decoded form for detection; skip the text as written; keep the
artefact spans; drop every span of the text as written that cuts an escape, overlapped or not;
take the surface as written; give `LITERAL` the decoded surface; skip the decoded form in name
linking, in propagation and in the audit; decode one level only; remove the level cap; decode a
lone surrogate. Confirm that a test fails each time.

## Acceptance checklist

- [ ] Every row of the reproduction table is replaced on both routes, as a tool result and
      pasted, with and without ML (record the counts in the pull request).
- [ ] The engine outputs of the second table match the prototype column.
- [ ] Every existing test passes unchanged; `main`'s tests run against the new code pass.
- [ ] The six evaluation reports are identical to `main`'s.
- [ ] A `\u005c` chain of 3,000 levels decodes in bounded time (eight levels).
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, usage, threat model, plan README, backlog §16 and CHANGELOG are updated in
      the same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- Other encodings: percent-encoding, HTML entities, base64, quoted-printable, and the escapes
  of programming languages that JSON does not define (`\x41`, `\U0001F600`, `\N{...}`).
- Fold-aware propagation (backlog §16): `STRASSE` for `Straße`, decomposed and full-width
  letters, which the audit still rejects.
- Restoring the form as written (decision 4) and restoring with JSON escaping where the answer
  is JSON (backlog §10).
- Searching the intermediate levels of a nested document: the text as written and the last
  level are searched.
- Decoding only texts that parse as JSON (decision rejected in §10).
