# Slice 36: values written with `+` for spaces in prose or a log line

## Goal

The gateway finds an IBAN, a card, a Spanish identifier, an international phone number, a US SSN
next to its keyword and a dictionary term written with `+` for their spaces outside a URL query or
a form body: in prose (`Wire it to ES91+2100+0418+4502+0005+1332 today.`), in the `key=value`
pairs of a log line (`level=info card=4111+1111+1111+1111 status=ok`, `tel=+34+612+345+678`,
`dni=12345678+Z`) and in code. Such a `+` comes from a value copied out of a form, a URL or a log
that writes form encoding. Slice 34 reads it as a space only inside a URL query or a form body,
since a `+` elsewhere is usually a `+`; so every value of the reproduction below is forwarded,
and all but the dictionary person with the ML layer too. Backlog §16 noted the gap after slice
34.

After this slice the rules for numbers also read a `+` between two ASCII letters or digits as a
space, in a reading of their own, and the patterns of dictionary terms, propagation and the leak
audit accept a `+` between the words of a term. The decoded form does not change, so a `+` in
base64, a PEM block or an email address stays as written, and a value written with `+` keeps it
in its surface and restores as written. Phone numbers read it only after a leading plus sign, and
a US SSN without hyphens still needs its keyword or its key.

Measured below: the leak probe's `plus-in-prose` candidate forwards the value in 48 of 48 requests
on `main` (slice 35), and in 40 of 48 with the ML layer; the prototype forwards none.

## Depends on

Slices 35 and 37 (merged, not yet released). Every earlier slice is merged. Slice 37 was cut from
this slice's security review and merged first (see "Decisions made while implementing"); this
slice was rebased on it.

## Decisions taken with the maintainer before implementation (2026-12-07)

1. **Phone numbers read a `+` between digits only after a leading plus sign.** A phone number
   found with each `+` between two digits read as a space counts only when it starts with a plus
   sign: `tel=+34+612+345+678` is found, `tel=612+345+678` and `612+345+678` stay as written.
   Rejected: every phone number, which takes 635 of 2,000 random sums of three three-digit
   numbers (`612+345+678`) and 1,119 of 2,000 sums of four for phone numbers, since Spanish and
   US numbers are dense and carry no check digit; no phone number at all, which leaves
   `+34+612+345+678`.
2. **The rules with a check digit read it in any text.** The IBAN, card, DNI, NIE and CIF rules
   read a `+` between two ASCII letters or digits as a space in prose, log lines and code alike.
   A sum of four four-digit numbers passes the Luhn check one time in ten and is then replaced as
   a card, as the same groups written with spaces already are. Rejected: only in the value of a
   `key=`, which leaves `Wire it to ES91+2100+…` in prose.
3. **A US SSN written with `+` is the form without hyphens.** `078+05+1120` reads as
   `078 05 1120`, which is an SSN only in a text that names an SSN keyword (slice 25) or as the
   value of a key that names one (slice 35); `Datos: 078+05+1120` stays as written. Rejected:
   reading the `+` as a hyphen, which would replace 89% of sums such as `123+45+6789` (the share
   of random nine-digit numbers grouped 3-2-4 that pass the plausibility check).
4. **Terms accept a `+` between their words in the dictionary, propagation and the audit.** One
   change of the shared term patterns (`terms.term_body`): `Ana+María+López` matches the term
   `Ana María López`, and the audit rejects such a form of a detected value in a field the
   gateway forwards unchanged. Rejected: the dictionary alone, which would forward that form in
   such a field.

## Decisions made while writing this spec

These follow from the decisions above or from the existing contracts. They are binding.

- **The decoded form does not change.** Slice 34 rejected reading every `+` between letters or
  digits as a space in the decoded form, because a span's surface is its range decoded and a PEM
  key would restore with spaces in place of its `+`. The rules and the term patterns read the `+`
  on their own, one character for one, so offsets and surfaces stay those of the text.
- **The rules' readings.** Two expressions of `detectors/rules.py`, compiled once:

  ```python
  # A + between two ASCII letters or digits: a space for the rules for numbers (slice 36).
  _PLUS_SPACE: Final = re.compile(r"(?<=[A-Za-z0-9])\+(?=[A-Za-z0-9])")
  # A + between two digits: a space for phone numbers that start with a plus sign.
  _PLUS_DIGIT_SPACE: Final = re.compile(r"(?<=[0-9])\+(?=[0-9])")
  ```

  The text with each `_PLUS_SPACE` match replaced by a space (after the hyphens and dashes are
  read as today) is one more reading of the rules for numbers, as the reading of dashes as spaces
  of slice 32 is, when it differs from the text: the IBAN, card, DNI, NIE and CIF rules, the SSN
  with hyphens, and the SSN without hyphens where a keyword or a key allows it. A value found in
  several readings is reported once. The text with each `_PLUS_DIGIT_SPACE` match replaced by a
  space is searched for phone numbers when it differs from the text, and a phone number found in
  it is kept only when its first character in the text is a plus sign (`+` or `＋`). A `+`
  between two letters does not trigger the phone search, so a text full of addresses such as
  `ana+billing@mail.example.com` costs one phone search, as today.
- **Surfaces and keys do not change.** A value written with `+` keeps it in its surface and its
  key (`mapping.normalize_key` does not read it), so it restores as written and has a placeholder
  of its own, as slice 34 decided for a value in a URL query: `ES91+2100+…` and `ES91 2100 …` in
  one request are two entities, while `ES91+2100+…` in a URL query and in prose are one.
- **Propagation.** It uses the term patterns, so the pattern of a detected value also matches the
  value written with `+` between its groups or words. Where no detector reports that form (a
  national phone number written with `+` in a request that also writes the number plainly), it is
  replaced by propagation with the plain value's placeholder and restores as the plain value, as
  any propagated occurrence restores as its entity's first surface.
- **The dictionary's fallback lookup.** `DictionaryDetector` finds a match's surface by key, and,
  when that misses, among the surfaces with the match's shape. A match written with `+` between
  its words misses the key, so the shape is the lengths of the pieces of the text between runs of
  whitespace and `+`, empty pieces dropped, on both sides: `Ana+María+López` has the shape of
  `Ana María López`, and `C+++Team` that of `C++ Team`.
- **Name linking does not change.** It splits a surface into words at whitespace, so a name
  detected only as `Ana+María+López` links none of its words (`López` alone elsewhere stays), as a
  name found in a URL query has since slice 34.
- **The audit** does not change: it searches with the term patterns, so it also finds the `+` form
  of a detected value, and the key of a value written with `+`.
- **What stays as written.** A phone number written with `+` that does not start with a plus
  sign, national or after an exit code (`tel=612+345+678`, `tel=0034+612+345+678`), unless the
  request also writes it plainly; an SSN written with `+` in a text without a keyword and not
  under a key that names one; a `+` with a space or a sign next to it (`4111 + 1111`); a `+` next to
  a letter or digit of another script or form, which the decoded form reads as ASCII only when it
  folds it (slice 33); the words of a name written only with `+` between them, for linking; and
  every rule but the rules for numbers (an email, a URL, a secret).
- **Cost.** The rules for numbers run once more on a text that holds a `+` between two letters or
  digits, and the phone search once more on a text that holds one between two digits. The
  costliest text of digit groups the rules know, `"1 " * 20_000` (slice 32), costs what it costs
  today; written as `"1+" * 20_000` it now costs about the same.
- **No text in errors or logs.** Nothing new raises or logs.

## Found while specifying (prototype of 2026-12-07, branch `proto-36`, synthetic data)

Reproduction through the gateway with the leak probe (`tools/leak_probe.py plus-in-prose`): the
default rules and a dictionary holding `Ana María López` (`PERSON`) and `Logística Norte Sur
S.L.` (`ORG`); six values written with `+` for their spaces, `Wire it to
ES91+2100+0418+4502+0005+1332 today.`, `level=info card=4111+1111+1111+1111 status=ok`,
`tel=+34+612+345+678`, `SSN 078+05+1120 on file.`, `dni=12345678+Z ok=1` and `Ask
Ana+María+López about it.`, each in eight places on both routes (pasted, as a tool result, as
OpenAI tool-call arguments and metadata, as an Anthropic tool input and input examples), with the
same texts written with spaces as controls. A value counted as forwarded when the upstream body,
read with escapes decoded, NFKC and with every whitespace, `+`, hyphen and dash removed, still
held a fragment that alone identifies it.

| Place | `main` | `main` with ML | Prototype | Prototype with ML |
|---|---|---|---|---|
| OpenAI user message | 6 of 6 | 5 of 6 | 0 | 0 |
| Anthropic user message | 6 | 5 | 0 | 0 |
| OpenAI tool result | 6 | 5 | 0 | 0 |
| Anthropic tool result | 6 | 5 | 0 | 0 |
| OpenAI tool-call arguments | 6 | 5 | 0 | 0 |
| OpenAI metadata | 6 | 5 | 0 | 0 |
| Anthropic tool input | 6 | 5 | 0 | 0 |
| Anthropic input examples | 6 | 5 | 0 | 0 |
| **Total** | **48 of 48** | **40 of 48** | **0** | **0** |

On `main` the ML layer finds the person in every place and nothing else; no control leaks on
either tree.

Other findings:

- **Sums** (2,000 random sums per shape, `Total: <sum> = ?`). Reading every `+` between digits
  for phone numbers takes 635 sums of three three-digit numbers and 1,119 of four for phone
  numbers (decision 1); with the plus-sign filter none of 16,000 sums of two to six groups of two
  to four digits is a phone number. Cards: 214 of 2,000 sums of four four-digit numbers and 558 of
  six (the card rule tries every window of 13 to 19 digits).
- **Base64.** 3,000 random base64 strings of 300 bytes give 5 IBANs on `main` and on the prototype
  alike, and nothing else.
- **The evaluation corpora** hold 86 `+` between two letters or digits, all of them in email
  addresses with a subaddress (`wcodina+news@example.…`), none between two digits; the six
  reports are expected to be identical (the verifier measures them).
- **The existing suite.** All tests pass on the prototype but the 13 listed under "Changed by this
  slice", which recorded this gap. A run of the property tests of the rules, the terms, the
  dictionary, the audit, the engine, the escapes, the mapping, the resolution, the stream and the
  proxy invariants at 2,000 examples each finds nothing more.
- **Restoration.** `Wire ES91+2100+… and ES91 2100 … today.` becomes `Wire [IBAN_1] and [IBAN_2]
  today.`, and `level=info card=4111+1111+1111+1111 status=ok tel=+34+612+345+678` becomes
  `level=info card=[CREDIT_CARD_1] status=ok tel=[PHONE_1]`; each restores as written. `C++`,
  `y=mx+b` and `user=ana+billing@mail.example.com` give what they give on `main`.
- **Linking.** `Ask Ana+María+López. Later López called.` keeps `López`; with `Ana María López`
  also written plainly, `López` becomes that entity's variant.
- **Cost**, rules only, 40,000 characters, best of three, `main` then prototype: addresses with a
  subaddress 0.10 s and 0.20 s (with one reading for numbers and phones, which this spec splits);
  log lines `tel=+34+612+345+678` 0.15 s and 0.29 s; sums `612+345+678` 0.36 s and 0.94 s;
  `"1+" * 20_000` 0.23 s and 2.04 s; `"1 " * 20_000` 1.80 s and 1.81 s; prose with `+` 0.01 s
  and 0.02 s.
- **The stress recipe.** The verifier's stress plugin (`.claude/agents/verifier.md`) patches
  `settings.__init__` only, so a property test without its own `@settings` kept the default 100
  examples. The runs above loaded a profile too:
  `settings.register_profile("stress", max_examples=2_000, deadline=None)` and
  `settings.load_profile("stress")`.

## Decisions made while implementing

None changes a decision taken with the maintainer. Recorded for the pull request:

- **An IBAN that takes the word after it, on `main` too.** `Datos: ES91 2100 0418 4502 0005 1332
  gracias` gives one IBAN that ends after `gracias`: the candidate with the word passes the mod-97
  check (one word in 97 does), and `iban_valid` checks the length range of all IBANs, not the
  length of a country's (24 for `ES`). The same holds for the `+` form. It replaces too much, and
  forwards something when the word starts another value (see the second security review below);
  this slice leaves it (backlog §9 notes it), and the engine tests of prose write a comma after
  the value.
- **The test names.** `test_a_value_written_with_plus_in_prose_is_sent`, which keeps only the
  national phone number and the SSN, is now
  `test_a_national_phone_number_or_an_ssn_without_keyword_written_with_plus_in_prose_is_sent`.
- **Tests added beyond the list**: an SSN written with `+` under its key in a log line
  (`ssn=078+05+1120`, which names the keyword) in the engine; a national phone number written with
  `+` and nothing else stays; a number written with `+` under a key that names no SSN
  (`order=078+05+1120`) is not an SSN.
- **Mutation: 8 of 10 killed, 2 equivalent.** The seven mutants of the paragraph above are
  killed but the two that drop a lookaround of `_PLUS_SPACE`, and so are two more: phone numbers
  that never search the `+` reading, and `_PLUS_DIGIT_SPACE` widened to letters, which survived
  until `test_an_international_phone_number_written_with_plus_right_after_a_letter_is_found`
  (`tel+34+612+345+678`: the widened reading turns the sign after the letter into a space, so the
  number no longer starts with a plus sign). The two lookaround mutants give the same spans on
  60,000 random texts of value pieces, `+`, spaces, hyphens, dots and brackets: every rule for
  numbers takes a separator only between two letters or digits, and its boundaries read a `+` and
  a space alike, so a `+` with a non-alphanumeric neighbour reads the same either way. The
  lookarounds keep the extra reading from running on such texts, such as every international
  phone number written with spaces. Run again after the rebase on slice 37: the same. The
  reading with dashes and `+` both as spaces, added after the second security review:
  2 of 2 killed, the reading dropped (by the rules and engine tests of a card joined by a dash)
  and the reading built from the text with dashes as `-` instead (by the rules test).
- **Found by the security review: the shape of a surface is read as its pattern reads it.**
  `_shape` first took the surface as written, while the pattern reads it without invisible
  characters and with other forms as ASCII; a match written with `+` misses the key lookup and
  takes the shape lookup, so a term with a soft hyphen or a ligature (`Ana María Ló\u00adpez`,
  `O\ufb01cina Norte`) written with `+` raised the "no term" error and the request was rejected
  with 500 `pseudonymization_failed`. `_shape` now reads both sides with `folded(visible(…))`; a
  test and the joiner property, with such words added, cover it.
- **Found by the security review, decided with the maintainer (2026-12-08): slice 37 first.** A
  dictionary span that overlaps an email or a secret wins the resolution, and the email or the
  secret is dropped whole (architecture §3.3), on `main` before slice 37: with `ACME` in the
  dictionary,
  `juan.perez@acme.example.com` is sent as `juan.perez@[ORG_1].example.com`, and a PEM key whose
  base64 holds `+ACME/` is sent but that word. The `+` joiner widens it: `project+falcon@…`, which
  `main` replaces whole, gives `[PROJECT_1]@ops.example.org`. Slice 37 has an email, a secret or
  an IBAN absorb a span of a higher layer that cuts it (not every span, as a URL does); this slice
  is rebased on it
  (2026-12-08), with a test that `write to project+falcon@ops.example.org` gives
  `write to [EMAIL_1]` in the engine, where the audit also finds the absorbed term written
  `Project+Falcon` in a field it does not read, and through the gateway on both routes, as a tool
  result and pasted. Both fail on the commit before the rebase
  (`write to [PROJECT_1]@ops.example.org`).
- **Cost in the worst case**, rules only, 40,000 characters, best of three: addresses with a
  subaddress 0.10 s (as on `main`, since a `+` between letters no longer triggers the phone
  search); log lines `tel=+34+612+345+678` 0.29 s; sums `612+345+678` 0.94 s; `"1+" * 20_000`
  2.04 s, as `"1 " * 20_000` (1.79 s), the costliest text of digit groups the rules know.
- **Found by the second security review, after the rebase; decided with the maintainer
  (2026-12-08).** No blocker; three concerns of classes that exist on `main`, and nits.
  - *A dash and a `+` in one text.* The `+` reading was built from the reading with dashes as
    `-`, so `612 345 678–4111+1111+1111+1111` sent the card, on `main` too: the card read as
    glued to the phone number by a hyphen, and the reading with dashes as spaces stopped it at the
    `+`. Fixed here: a text that holds both a dash and such a `+` is also read with both as
    spaces, for the rules for numbers. Tests: in the rules, a card and an SSN written with `+`
    joined to another number by a dash (the card after the dash, `Batch 2024–4111+…` and
    `SSN: 078+05+1120–5` fail without the reading; the card before an em dash and the SSN after
    an en dash already passed and stay as guards); in the engine, the card; and
    `"1–1+" * 5_000` among the linear-time cases of the card. Cost, as above:
    `"1–1+" * 10_000` 2.13 s (1.87 s before), as `"1+" * 20_000` (2.19 s in the same run).
  - *A longer number of the same layer that cuts an email or a secret wins* (concern 1):
    `ana@example.org.ES91+2100+…`, with no space after the dot, is sent as
    `ana@example.org.[IBAN_1]`, where `main` sent `[EMAIL_1]+2100+…`; with spaces `main` already
    sends `ana@example.org.[IBAN_1]`. In every case found the text leaked on `main` too, a value
    for another. Left for a later slice with the country length of an IBAN (backlog §9).
  - *An IBAN that takes the start of the value after it* (concern 2; the review's second pass
    corrected the first reading, which had it only with the ML layer). One word in 97 makes the
    candidate pass mod-97, and `iban_valid` checks no country length. Without ML, an email or a
    secret right after the IBAN is a rule span of the same layer: `… 1332 gracias@example.org`
    becomes `[IBAN_1]@example.org`, and a longer address wins and the IBAN is sent whole, on
    `main` too; with ML, the first word of a name (`… 1332 Ana López`) loses to the IBAN and the
    rest is sent. Written with `+`, `main` sent the IBAN and this slice sends the email's domain.
    Decided with the maintainer (2026-12-08): merge this slice and check the country length of
    an IBAN in the slice right after it (threat model risk 1, backlog §9).
  - *The audit finds the `+` form of a value detected plainly, not the plain form of a value
    detected only with `+`* (concern 3): `card=4111+1111+1111+1111` in a message and
    `4111 1111 1111 1111` in an unknown field sends the plain copy, as `main` sent both. Documented
    (threat model risk 9) and left for a later slice (backlog §16).
  - *Nits*, fixed in the docs: a phone number after an exit code written with `+`
    (`tel=0034+612+345+678`) stays as written, like a national one; the CHANGELOG names the US
    SSN; risk 1 says an SSN written with `+` under a key that names one is found; architecture
    §4.6 and usage §6 say that the term patterns accept any one `+` between words and that an
    email or a key in base64 keeps its `+`; the IBAN note says when it forwards something. From
    the second pass: architecture §10 gives the cost on a text with a dash too; usage §7 and §9
    say the audit finds the `+` form of a value detected plainly and not the reverse; usage §6
    says an email address and a private key keep their `+`, without promising more.

## Dependencies to add

None.

## Files

| File | Action |
|---|---|
| `src/aliasgate/detectors/rules.py` | change: the `+` readings |
| `src/aliasgate/terms.py` | change: a `+` between the tokens of a term |
| `src/aliasgate/detectors/dictionary.py` | change: `_shape` |
| `tests/detectors/test_rules.py`, `tests/test_terms.py`, `tests/detectors/test_dictionary.py`, `tests/test_engine.py`, `tests/test_audit.py`, `tests/proxy/test_app_plus.py` | change: new tests and the changed ones |
| `docs/architecture.md` | change: §3.2, §4.3 step 3, §4.6, §10 |
| `docs/usage.md` | change: §6 (dictionary terms, escapes and encodings, the forms of each rule) |
| `docs/threat-model.md` | change: risk 1 |
| `docs/plan/README.md`, `docs/plan/backlog.md`, `README.md` | change: status, backlog §16 |
| `CHANGELOG.md` | change: `Unreleased` entry |

Nothing else changes.

## Specification

Read architecture §3.2 (what the rules read), §4.3 step 3 (term patterns) and the `+` item of §4.6
before starting.

### Rules (`detectors/rules.py`)

- `_PLUS_SPACE` and `_PLUS_DIGIT_SPACE` as above, at module level, each with a comment saying what
  it reads and for which rules.
- `RuleDetector._detect`: after the hyphens and dashes are read, the reading with each
  `_PLUS_SPACE` match replaced by a space joins the readings of the rules for numbers, and the
  bare SSN search, when it differs from the text. The phone numbers of the text with each
  `_PLUS_DIGIT_SPACE` match replaced by a space, when it differs, join those of today when their
  first character in the text is a plus sign; each phone number is reported once, in order.
- The docstrings of `RuleDetector` and `detect` say that the rules for numbers also read a `+`
  between two letters or digits as a space, and phone numbers only between two digits and after a
  leading plus sign.

### Terms and dictionary (`terms.py`, `detectors/dictionary.py`)

- `term_body` joins the tokens with `(?:\s+|\+)`: any whitespace run or one `+`. The docstrings of
  `term_body` and `build_term_pattern` say so.
- `dictionary._shape` returns the lengths of the pieces of the text between runs of whitespace and
  `+`, empty pieces dropped, with a docstring that says why. The docstring of
  `DictionaryDetector` says that a `+` may stand between the words of a term.

### Architecture (`docs/architecture.md`)

- §3.2, after the paragraph on dashes: the rules for numbers also read a text that holds a `+`
  between two ASCII letters or digits with each such `+` as a space, one character for one, and
  report a value found in either reading once, so `ES91+2100+…`, `card=4111+1111+1111+1111` and
  `dni=12345678+Z` are found in prose and log lines (slice 36); phone numbers read only a `+`
  between two digits, and keep a number found so only when it starts with a plus sign
  (`tel=+34+612+345+678`), since sums such as `612+345+678` would often read as phone numbers; a
  US SSN written so is the form without hyphens (`SSN 078+05+1120`).
- §4.3 step 3: "join with `\s+`" becomes "join with `(?:\s+|\+)`, any whitespace run or one `+`
  (slice 36)".
- §4.6, the `+` item: the sentence on what stays adds that the decoded form keeps such a `+`, while
  the rules for numbers and the term patterns read it on their own (§3.2, §4.3), so the surface
  keeps it.
- §10, a new row. Decision: the rules for numbers also read a `+` between two letters or digits as
  a space, phone numbers only between two digits after a leading plus sign; term patterns accept a
  `+` between words; the decoded form, surfaces and keys do not change (slice 36). Rejected: the
  decoded form; every phone number; no phone number; only the value of a `key=`; the `+` as a
  hyphen for the SSN; the dictionary alone. Reason: the reproduction forwarded 48 of 48 requests
  (40 with ML), the prototype none; a `+` read in the decoded form changes surfaces and would
  break a PEM key; a sum of three or four three-digit groups often reads as a phone number (635
  and 1,119 of 2,000), while the check digits keep sums out of the other rules but one card in ten;
  an SSN read with hyphens would take 89% of sums grouped 3-2-4; the audit must find what
  detection finds. Cost: the rules for numbers run once more on a text with such a `+`, the phone
  search once more on a text with one between two digits.

### Documentation

- `docs/usage.md` §6, the paragraph on dictionary terms: "with any whitespace between its words"
  becomes "with any whitespace or one `+` between its words (`Ana+María+López`)".
- `docs/usage.md` §6, the paragraph on escapes and encodings: its last sentence no longer lists a
  `+` in prose, code or log lines; a new sentence says that outside a URL query, a form body or a
  percent-encoded text the rules for numbers still read a `+` between two letters or digits as a
  space (`Wire it to ES91+2100+…`, `card=4111+1111+1111+1111`), a phone number only after a plus
  sign (`tel=+34+612+345+678`), and dictionary terms accept one between their words; such a value
  restores with its `+`, with a placeholder of its own; a `+` in base64 or an email address is read
  as written, and so is a national phone number written with `+` (`612+345+678`), which a sum
  could be.
- `docs/usage.md` §6.1, the forms of each rule: the DNI, NIE and CIF, IBAN, card and US SSN items
  name the `+` form (`12345678+Z`, `ES91+2100+…`, `4111+1111+1111+1111`, `SSN 078+05+1120` next to
  its keyword), and the phone item `+34+612+345+678` but not `612+345+678`.
- `docs/threat-model.md` risk 1: "a value written with `+` for its spaces outside a URL query, a
  form body or a percent-encoded text (`Datos: 4111+1111+1111+1111`)" becomes "a national phone
  number written with `+` for its spaces outside a URL query, a form body or a percent-encoded text
  (`tel=612+345+678`), and a US SSN written so in a text that names no keyword".
- Backlog §16: a note on this slice, with the reproduction's numbers; still open: a national phone
  number written with `+` in prose or a log line, and an SSN written so without its keyword.
- `CHANGELOG.md`, under `Unreleased`: `Fixed`, a value written with `+` for its spaces in prose,
  in a log line or in code was forwarded (examples); the audit too.

## Tests

Synthetic values only: the values of the reproduction, the shared test data, `example.com` and
`example.org`.

### Changed by this slice

Decided with the maintainer (decisions 2 and 4). Nothing else may change.

- `tests/proxy/test_app_plus.py`: `test_a_value_written_with_plus_in_prose_is_sent` keeps only the
  national phone number (decision 1) and the SSN, whose prose names no keyword (decision 3); the
  other six values, the IBAN, the card, the international phone number, the DNI, the person and the
  organisation, move to a new test that they do not reach the upstream and restore with their `+`.
  The comment above `PROSE` says so.
- `tests/test_audit.py`:
  `test_an_iban_written_with_plus_in_a_query_in_an_unread_field_is_reported` becomes
  `test_an_iban_written_with_plus_in_a_query_or_in_prose_in_an_unread_field_is_reported`: the IBAN
  written with `+` in prose is reported too (1 instead of 0).

### New tests

`tests/detectors/test_rules.py`

- Each value written with `+` for its spaces is found over its whole range as written, in prose
  and in a log line: `ES91+2100+0418+4502+0005+1332`, `GB82+WEST+1234+5698+7654+32`,
  `4111+1111+1111+1111`, `5555+5555+5555+4444`, `12345678+Z`, `12.345.678+Z`, `X+1234567+L`,
  `B+58818501`, `+34+612+345+678`, `+1+415+555+2671`.
- A US SSN written with `+` is found with a keyword in the text (`SSN 078+05+1120`,
  `ssn=078+05+1120`) and through `detect_keyed` under `customer_ssn`, and not without
  (`Datos: 078+05+1120`).
- A national phone number written with `+` is not found (`tel=612+345+678`, `Total: 612+345+678`);
  `+34+612+345+678` is found from its plus sign.
- Invalid values written with `+` are not found: `4111+1111+1111+1112`,
  `ES91+2100+0418+4502+0005+1333`, `12345678+A`.
- A `+` with a space next to it stays (`4111 + 1111 + 1111 + 1111` gives no card);
  `ana+billing@mail.example.com` gives one email over the whole address and nothing else; `C++`,
  `y=mx+b` and `QUJD+ZGVm==` give nothing.
- property: for any value of the shared test data with spaces (an IBAN, a card, a DNI, a NIE, a
  CIF, an international phone number) and any choice, for each space, of a space or a `+`, the
  value is found over its whole range with its type.
- Linear time: `"1+" * 10_000`, `"612+345+678 " * 3_000` and `"+34+612+345+678 " * 2_500` join
  the cases of `test_the_phone_number_search_takes_linear_time`, and `"1+" * 10_000` those of
  `test_adversarial_input_is_scanned_in_linear_time` for the card.

`tests/test_terms.py`

- A term matches with `+` between its words (`Ana+María+López`, `Ana María+López`, in any case),
  and not with a `+` next to a space (`Ana +María`) or two of them (`Ana++María`).
- property: for any tokens and any choice, between two tokens, of a whitespace run or a `+`, the
  pattern of the tokens joined by spaces matches them joined that way (beside
  `test_pattern_matches_any_whitespace_between_tokens`).

`tests/detectors/test_dictionary.py`

- A term and an alias written with `+` between their words are found with their type and link,
  and so is a term with a `+` of its own written with another between its words (`C++ Team` as
  `C+++Team`).
- property: for any terms of the existing strategy and any choice of joiners between their words,
  the joined form of each term is found once, with its type.

`tests/test_engine.py`

- Each value of the reproduction written with `+` in prose or in a log line is replaced over its
  whole range and restores as written.
- A value written with `+` and the same value written with spaces in one request give two
  placeholders, each restored as written; written with `+` in a URL query and in prose, one.
- A national phone number written with `+` is replaced by propagation when the request also
  writes it with spaces, and restores as written with spaces.
- `Ask Ana+María+López. Later López called.` keeps `López` (linking does not change).

`tests/test_audit.py`

- A person term written with `+` between its words in a field the gateway does not read is
  reported when the person is detected.

`tests/proxy/test_app_plus.py`, both routes:

- Prose and a log line (`level=info <key>=<value with +> status=ok`): each value but the national
  phone number, and in prose the SSN, does not reach the upstream in any form, and the answer
  restores it with its `+`, as a tool result and pasted.
- The audit: an unknown top-level `x_note` holding the IBAN written with `+` in prose, with the
  IBAN in the user message, is rejected with 500 `leak_audit_failed`.
- `ml`-marked, with the ML layer on: each value of the two places above does not reach the
  upstream (the SSN next to its keyword in prose is the leak probe's, which runs with `--ml`).

Mutation: in turn, drop the `+` reading of the rules for numbers; let phone numbers keep a number
found in the `+` reading without the plus-sign filter; let `_PLUS_SPACE` take a `+` with a letter
or digit on one side only (drop either lookaround); drop the `+` alternative of the term joiner;
let the joiner take a `+` with spaces around it (`\s*\+\s*`); let `_shape` split at whitespace only;
read the `+` as `-` for the SSN rule; drop the reading with dashes and `+` both as spaces (added
after the second security review). Confirm that a test fails each time.

## Acceptance checklist

- [ ] The leak probe's `plus-in-prose` candidate forwards no value on both routes, with and without
      ML (record the counts in the pull request).
- [ ] Every existing test passes, but the ones listed under "Changed by this slice", which change
      as listed; `main`'s tests run against the new code fail exactly those.
- [ ] The six evaluation reports are identical to `main`'s.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, usage, threat model, plan README, backlog §16 and CHANGELOG are updated in
      the same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- A phone number written with `+` for its spaces that does not start with a plus sign, national or
  after an exit code (decision 1).
- A US SSN written with `+` in a text that names no keyword, under a key that names none
  (decision 3).
- Reading a `+` as a space in the decoded form, or one entity for a value written with `+` and
  plainly (slice 34, decision 2).
- Linking the words of a name written only with `+` between them.
