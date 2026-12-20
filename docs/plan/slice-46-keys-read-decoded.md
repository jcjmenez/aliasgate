# Slice 46: an object key read as a text is read

## Goal

The rules find a bare US SSN under an object key that names an SSN (slice 35) and a password, a
key or a token under an object key that names a secret (slice 43). They read the key as the
request writes it, while every text has been read decoded since slices 28, 29, 31 and 33. So a
key that the provider's model reads as `ssn` or `password` named nothing when it was written
with an escape or in another form, and the value under it was sent, in tool-call arguments,
tool inputs, input examples and metadata (backlog §9, "A key read as written", found by the
audit of 2026-12-12):
- **an invisible character inside the key**: `s` U+200B `sn`, `s` U+00AD `sn`, or one written
  percent-encoded (`s%E2%80%8Bsn`);
- **letters in another form**: full-width (`ｓｓｎ`, `ｐａｓｓｗｏｒｄ`) or mathematical bold;
- **an escape that the request's own JSON does not decode**: a percent escape (`api%5Fkey`,
  `%73sn`), an HTML character reference (`api&#95;key`) or a JSON escape written inside the key
  (`\u0073sn` as six characters).

After this slice the rules read a key the way the engine reads a text (architecture §4.6): a key
names an SSN or a secret when it does as written or decoded. Before it, every SSN of the new
candidate `ssn-key-in-another-form` (480 of 480) and 378 of the 504 requests of
`secret-key-in-another-form` reached the provider on `main` (slice 45), with or without the ML
layer (480 and 252 with it).

## Depends on

Slice 45 (merged). No pull request is open.

## Decisions taken with the maintainer before implementation (2026-12-20)

The maintainer chose this item over the other open findings of the audit (the fields still
forwarded, the robustness items, the leftovers of slices 44 and 45) because it leaks with the
default settings and reuses the reading of texts that slices 28 to 33 built.

1. **Only the keyed path reads the key decoded.** `RuleDetector` reads the key it is given in two
   forms, as written and as `escapes.decode` reads a text; `names_ssn`, `names_secret` and the
   scans of names inside a text or an XML element stay as they are, since a text is already read
   in its decoded form. The property
   `test_detect_keyed_holds_every_span_of_detect_and_no_more_under_other_keys` takes "a key that
   names nothing" from both readings of the key ("Changed by this slice"). Rejected: having
   `names_ssn` and `names_secret` read both forms, which leaves the property's text unchanged
   but decodes every field name of every text a second time and widens the filter of another
   property (`_placeholder_free`).
2. **The cost is accepted and recorded.** Reading the key costs about 2% with realistic keys
   (40.4 to 41.2 µs a call, "Found while specifying"), and up to six times as much with a key of
   100 KB in another form over 200 values. That case already costs the length of the key times
   the number of values on `main`, since `names_ssn` and `names_secret` run for each value; it
   goes to backlog §11 with its numbers. Rejected: reading each distinct key once per request in
   this slice, which changes the `KeyedDetector` contract (architecture §3.1).
3. **The forms are those of §4.6**, exactly what a text is read in: JSON escapes, percent
   escapes, HTML character references, invisible characters, and the characters `forms.FOLDS`
   reads as ASCII (full-width forms, mathematical letters and digits, letterlike letters,
   ligatures). Superscript and circled letters and letters of other scripts that look Latin
   stay as written, as in a text. Rejected: NFKC on keys as well, which would read keys and
   texts differently.

## Decisions made while writing this spec

These follow from the decisions above or from the existing contracts. They are binding.

- **A key names a value when either reading does.** Removing an invisible character can join
  two words: `ssn` U+200B `number` names an SSN as written (its words are `ssn` and `number`),
  and `ssnnumber`, its decoded form, names none. Reading only the decoded form would send a value
  under such a key that only its decoded form lets the rules read (`078` U+200B `051120`).
- **The decoded name is the one a secret is read under.** When the decoded key names a secret, it
  is the name `_keyed_secret` gets, as the provider's model reads it: under `Ａｕｔｈｏｒｉｚａｔｉｏｎ`
  only the credentials after the scheme word are replaced, and a value that repeats the key
  as read is the key's name, not a secret. The key as written is used only when its decoded
  form names none.
- **The key is decoded as a text is**: `escapes.decode(key)` with its defaults, up to
  `MAX_LEVELS` levels. The request's own JSON decoded one level already, so a JSON escape inside
  a key is a second level, as in a text (`"s\\u0073n"` in the body).
- **The contract of `KeyedDetector` stays** (architecture §3.1): it gets the key as the dialect
  reports it, as the request writes it; reading it is the detector's job. The engine passes the
  same key on both forms of the text, as before.
- **`detectors.rules` imports `escapes`.** Both are core modules (architecture §1), and
  `escapes` imports only `forms` and `invisible`: no cycle.
- **The key itself is unchanged.** It is a label slot (slice 21), replaced only where it holds a
  detected value; a key in another form is forwarded as written, as any other key.

## Found while specifying (2026-12-20, synthetic data)

**Rules.** On `main`, `RuleDetector.detect_keyed` found no bare SSN under `s` U+200B `sn`,
`s` U+00AD `sn` and `ｓｓｎ`, and no secret under `ｐａｓｓｗｏｒｄ` and `api%5Fkey`. Under
`pass` U+200B `word` the secret was found: `names_secret` joins the words of a name, so an
invisible character inside a secret's name never mattered; `names_ssn` reads the words one by
one, so it does for an SSN.

**Leak probe.** Two new candidates (see "Specification"), on `main` and on the prototype
(`proto-46`):

| Candidate | `main` | `main`, ML | Prototype | Controls |
|---|---|---|---|---|
| `ssn-key-in-another-form` | 480 of 480 | 480 of 480 | 0 of 480 | 0 of 168 |
| `secret-key-in-another-form` | 378 of 504 | 252 of 504 | 0 of 504 | 0 of 168 |

The 126 secrets found on `main` are those under the six keys with an invisible character written
as such. Every other candidate gives the same counts on the prototype as on `main`, controls
included.

**False positives.** Every key of every JSON file under 5 MB in two corpora of third-party files,
read as written and decoded:
- `.venv/lib` and `/opt/homebrew/lib/node_modules`: 1,668 files, 265,701 keys, 15,725 distinct;
  1 distinct key reads differently decoded;
- `/Applications`, `/System/Library`, `/usr/share` and `/opt/homebrew` of a macOS machine,
  vendor files only: 12,965 files, 9,864,111 keys, 492,323 distinct; 1,017 distinct keys read
  differently decoded.

None of those keys names an SSN or a secret decoded and not as written.

**Properties.** The two properties of keys
(`test_detect_keyed_holds_every_span_of_detect_and_no_more_under_other_keys` and
`test_keys_that_name_no_ssn_give_the_output_without_keys`) pass at 2,000 examples on the
prototype, and no existing test fails on it (7,533 passed). The first one's generator draws keys
of up to 12 characters, which never read differently decoded: it passes by chance, so its
condition and its keys change ("Changed by this slice").

**Timing.** `detect_keyed` on a nine-digit value, 12,000 calls under six realistic keys: 40.4 µs
a call on `main`, 41.2 on the prototype (best of five). With one key of 100 KB over 200 values,
in seconds:

| Key | `main` | Prototype |
|---|---|---|
| 100,000 letters | 0.18 | 1.19 |
| `%25` repeated | 1.61 | 5.00 |
| `\u005c` repeated (written as six characters) | 1.76 | 2.25 |
| full-width letters | 1.38 | 8.88 |
| letters with an invisible character between them | 2.27 | 6.25 |

Each call reads the whole key once more; the cost already grows with the length of the key times
the number of values on `main` (decision 2).

## External facts verified (2026-12-20)

None needed: the slice uses no provider shape or library API beyond those the code uses already.

## Decisions made while implementing

None changes a decision taken with the maintainer or made while writing this spec. Recorded for
the pull request:

- **The timing inputs are a test of their own**, `test_a_long_key_is_read_in_linear_time`:
  `test_adversarial_input_is_scanned_in_linear_time` calls `detect`, which takes no key. Its keys
  are of a million characters (full-width letters, `%25` repeated, `\u005c` repeated, letters with
  an invisible character between them).
- **More tests than listed**: `test_a_path_under_a_pwd_key_in_another_form_is_no_secret` (under
  `pwd` a path is no secret, which only the decoded name tells) and, in `tests/test_engine.py`,
  `test_a_key_that_names_an_ssn_only_as_written_reads_a_value_found_only_decoded`; the
  `Authorization` test also has the key in bold letters.
- **The generators reach their case.** Counted with a probe `@given` at 2,000 examples: 433 keys
  of the changed property's generator, and 939 of the new property's, name an SSN or a secret
  only decoded.
- **No other expectation changes**: the tests of `main` pass on the new code (7,533 passed).

## Dependencies to add

None.

## Files

- `src/aliasgate/detectors/rules.py`: `_key_names` (new), `RuleDetector._detect`, the
  docstrings of `RuleDetector` and `detect_keyed`.
- `tools/leak_probe.py`: candidates `ssn-key-in-another-form` and `secret-key-in-another-form`,
  `_key_forms`.
- `tests/detectors/test_rules.py`, `tests/test_engine.py`,
  `tests/proxy/test_app_keys_read_decoded.py` (new).
- `docs/architecture.md` (§3.2, §4.1, §10), `docs/threat-model.md` (residual risk 1),
  `docs/usage.md` (§6.1), `docs/plan/backlog.md` (§9, §11), `docs/plan/README.md`, `README.md`,
  `CHANGELOG.md`.

## Specification

### Rules (`detectors/rules.py`)

- `_key_names(key) -> tuple[str, ...]`: the key decoded (`escapes.decode(key).text`), then as
  written; the key alone when both are the same.
- `RuleDetector._detect(text, key)`:
  - the value is a `SECRET` under the first of `_key_names(key)` that names a secret
    (`names_secret`), and `_keyed_secret` reads it under that name;
  - a bare SSN is read when any of `_key_names(key)` names an SSN (`names_ssn`);
  - without a key, nothing changes.
- The docstrings of `RuleDetector` and `detect_keyed` say that a key names a value when it does
  as written or decoded.

### Leak probe (`tools/leak_probe.py`)

`_key_forms(key, split)` writes a key in eight forms: an invisible character (U+200B, U+00AD)
before its character at `split`, all of it full-width, its letters in mathematical bold, that
character as a percent escape, an HTML character reference or a JSON escape written as six
characters, and a percent-encoded U+200B before it.

- `ssn-key-in-another-form`: object places, shapes flat and nested, the forms of `ssn` (split 1),
  `customer_ssn` (10) and `socialSecurityNumber` (3); the values of `ssn-under-a-key` (bare,
  spaced, a JSON number), control: the SSN with hyphens.
- `secret-key-in-another-form`: object places, shapes flat and nested, the forms of `password`
  (4), `api_key` (3) and `client_secret` (9); values a password, letters only and 40
  hexadecimal digits, control: an `sk-` token.

### Architecture (`docs/architecture.md`)

- §3.2, the paragraph on bare SSNs and the one on named secrets: a key names an SSN or a secret
  when it does as written or read as §4.6 reads a text, and a secret is read under the decoded
  key.
- §4.1, the paragraph on `keys`: the detector reads the key as written and decoded.
- §10, a row for slice 46: the decision, the alternatives rejected and the reasons.

### Threat model (`docs/threat-model.md`)

Residual risk 1: a bare SSN or a named secret under a key is found also when the key is written
with an escape, an invisible character or letters in another form; still sent, one under a key
written with superscript or circled letters or letters of another script that look Latin.

### Documentation

- `docs/usage.md` §6.1, the paragraph on other forms of digits and letters: an object key is
  read the same way.
- `docs/plan/backlog.md` §9: the item "A key read as written" is marked as cut into slice 46,
  with the numbers; §11: the cost of a long key over many values.
- `CHANGELOG.md` under `## [Unreleased]`, `### Fixed`: a bare SSN or a secret under an object
  key written with an invisible character, full-width or bold letters or an escape reached the
  provider.

## Tests

Synthetic values only. Secret-shaped values are assembled at run time (plan README, "Secrets");
invisible and other characters are built with `chr` and the helpers of `tests/test_forms.py`.

### Changed by this slice

- `test_detect_keyed_holds_every_span_of_detect_and_no_more_under_other_keys`
  (`tests/detectors/test_rules.py`), approved by the maintainer on 2026-12-20 (decision 1): its
  condition reads "a key that names no SSN and no secret" from both readings of the key, as
  written and decoded, since the rules now read both; and its keys also draw the forms of the
  listed keys, so that the property reaches keys that read differently decoded. Before this
  slice, a key such as `%73sn` named nothing by its condition and the property asked for the
  spans of `detect` under it.

### New tests

`tests/detectors/test_rules.py`

- `test_a_key_in_another_form_names_an_ssn`, parametrised over the forms of `ssn`,
  `customer_ssn`, `SSN` and `socialSecurityNumber`, a percent-encoded U+200B, a percent escape
  of a percent sign (`%2573sn`) and an HTML reference written escaped (`&amp;#115;sn`).
- `test_a_key_in_another_form_names_a_secret`, parametrised over the forms of `password`,
  `api_key`, `client_secret`, `pwd` and `GITHUB_TOKEN`: the value is one `SECRET`.
- `test_an_authorization_key_in_another_form_gives_the_credentials_without_the_scheme`:
  full-width and with a percent escape, `Token` and 20 letters; the scheme word stays.
- `test_a_key_that_names_an_ssn_only_as_written_still_names_one`: `ssn` U+200B `number`, with
  the value plain and with an invisible character inside it read through the engine.
- `test_a_value_that_repeats_its_key_read_decoded_is_no_secret`: `xPass` U+200B `word` with the
  value `xPassword`.
- `test_a_key_in_another_form_that_names_nothing_gives_the_spans_of_detect`: the forms of `note`,
  `order_id`, `tin` and `tax_id`.
- Property `test_a_key_in_any_form_names_at_least_what_it_names_written_plainly`: a key of the
  lists of this file, written in one of the forms at a drawn position, gives every span the
  key written plainly gives, for a bare SSN, a password and letters; its generator is checked to
  reach keys that name an SSN or a secret.
- `test_a_long_key_is_read_in_linear_time`: `detect_keyed` under a key of a million
  characters, full-width letters, `%25` repeated and `\u005c` repeated (see "Decisions
  made while implementing").

`tests/test_engine.py`

- `test_a_bare_ssn_under_a_key_in_another_form_is_replaced_wherever_it_appears`: the SSN under
  `ｓｓｎ` and in a message that names no keyword get one placeholder.

`tests/proxy/test_app_keys_read_decoded.py`

- `test_a_bare_ssn_under_a_key_in_another_form_does_not_reach_the_upstream`, on both routes,
  as tool-call arguments and as a tool input: the key reaches the provider as written, the SSN
  does not.
- `test_a_secret_under_a_key_in_another_form_does_not_reach_the_upstream_and_is_restored`, on
  both routes: the answer that echoes the placeholder gives the password back.

**Mutation** (`tools/mutants.py`):
- `_key_names` returns the key as written only; returns the decoded key only; returns the two
  readings the other way round;
- `escapes.decode` called with `json_only=True`; with `surface=True`;
- the SSN check reads the key as written only;
- `_keyed_secret` gets the key as written whatever reading named the secret.

## Acceptance checklist

- [ ] `leak_probe.py ssn-key-in-another-form secret-key-in-another-form` gives 480 and 378
      leaked on `main` and 0 and 0 on the branch, controls 0.
- [ ] Every other candidate's counts and the six evaluation reports are identical to `main`'s.
- [ ] The only existing expectation that changes is the one listed in "Changed by this slice".
- [ ] The adversarial inputs run in linear time.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, threat model, usage, backlog, plan README, README and CHANGELOG are updated
      in the same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- Keys written with superscript or circled letters, or with letters of another script that look
  Latin (decision 3); the `latin-looking-letters` and `superscript-circled-digits` candidates.
- Reading each distinct key once per request, and the cost of a long key over many values
  (decision 2, backlog §11).
- A value under an object named like an SSN (`{"ssn": {"value": "078051120"}}`), a key that
  names no SSN (`tin`), and the values of a tool schema (backlog §9 and §10).
- The other audit findings of backlog §10-§11: keys inside schema values, the query string, a
  custom tool's grammar, Anthropic `metadata` and the robustness items.
