# Slice 49: Markdown's marks of emphasis and code

## Goal

Models and READMEs write values between Markdown's marks. The gateway found what stands between `*`,
but not between `_`: a `_` is a word character for the boundaries of a term, so
`_Ana María López_` held no dictionary term, and it is a character of an email address's local part
and of no domain, so `_ana.vidal@example.org_` held no address. A password was lost when marks
stood between its name and the value: `**Password:** …`, `**Password**: …`, `` `password`: `…` ``
(backlog §9, found while measuring slice 48).

After this slice a run of `_` at the edge of a word is no part of the word, a `_` ends an email
address, and a field that names a secret is also read without the marks around its name and its
value. The new probe candidates `markdown-emphasis` and `secret-with-markdown-marks` sent the value
in 104 of 104 requests each on `main`, and send it in none after the slice.

## Depends on

Slice 48 (merged). No open pull request.

## Decisions taken with the maintainer before implementation (2026-12-27)

The maintainer chose this item over the names of schema properties (114 probe requests), a
propagated value that a longer one cuts, and the robustness items of backlog §11. Release 0.22.0
comes after this slice (after slice 50, since the security review: see below).

1. **A key's name of two words is read too** (`API key: …`, `Secret key: …`, `Private key: …`).
   `main` misses it without marks as well, and `**API key**: …` is how models write it. In 15,473
   third-party documents it adds four spans, all the same example key of AWS. Rejected: the marks
   alone.
2. **Tables get a slice of their own.** A password in the cell after its name, or under a column
   that it names, is found by rows and columns, not by marks, and the same work serves CSV. The
   probe candidate `secret-in-a-markdown-table` (24 of 24 requests) stays open.
3. **A `_` bounds a word on one side alone.** `_Ana María López and Juan_` opens before one name
   and closes after the other, so asking for a mark on both sides would send both. Three existing
   expectations change (below). A term inside an identifier (`cliente_quintanova_id`) is still none.
4. **A value between backquotes that is letters only, or holds a space, is read as an unquoted one**:
   not replaced. `` `token`: `string` `` is documentation, and `` KEY=`openssl rand -hex 16` `` a
   command. A stated residual risk (threat model, 1).

## Decisions made while writing this spec

These follow from the decisions above or from the existing contracts. They are binding.

- **One to three `_`, or more.** Markdown's emphasis is a run of one to three. Before a run of up to
  three `_` that touches a word there must be no letter or digit; four or more are a line to fill in
  (`Name: ______Ana María López______`) and always bound a word. The same holds after a word.
- **The fields are read twice, and nothing `main` finds is lost.** The fields of a text are read as on
  `main`, and again in the text with its marks written as spaces, one character for one, and with the
  names of two words. The second reading only adds values, but for the next point.
- **The marks around an unquoted value are no part of it.** `password: **x**` gave the secret `**x**`,
  so `x` alone elsewhere was sent, and a tool call that used the placeholder got the stars. The
  secret is now `x`; the stars stay in the text, which restores as written. A value between quotes
  counts as written (slice 43, decision 2), and so do an ODBC value between braces and an XML value.
- **What a mark is.** A run of one to three `*`, `_` or backquotes that opens and closes on one line:
  the first is followed by no space and follows no letter or digit; the last follows no space and is
  followed by no letter or digit; each closes the last one open that is the same. So `DB_PASSWORD`,
  `2*3*4` and a masked `password=*** user=ana` hold none. Marks between two backquotes are
  characters, as Markdown reads them.
- **A `*` or a `_` right after `=` or `:` opens nothing.** There it may be a character of the value
  (`Password=*a1*;` in a connection string, one secret as on `main`) or a mask
  (`user=***, password=*** host=db1`, where nothing is a secret). Markdown has a space there.
- **A value between backquotes ends at the last one**: `` **Password:** `G7#k&2m,Qx` `` is one value,
  though an unquoted one ends at `&` and `,`.
- **An address after an address.** Since a `_` now ends an address, another may start right after it:
  `quilezana@example.org_ana.vidal@example.org` is two. `main` read it as
  `example.org_ana.vidal@example.org` and sent the first local part.
- **An address loses the `_` that opens an emphasis** (`_ana.vidal@example.org, and more_`), so that
  it is one entity with the same address elsewhere. One that opens nothing stays, as on `main`:
  `_ana@example.org` is a valid address.
- **IPv6 addresses get the boundaries of a term.** `_2001:db8::1_` was sent. The other rules for
  numbers already read a `_` as a boundary.
- **The search for a term checks its first character first.** The new boundaries make a search about 1.8
  times slower; the check, which the term implies, makes it faster than on `main`.

## Found while specifying (2026-12-27)

Synthetic data, through the gateway with a mocked upstream (`tools/leak_probe.py`):

| Candidate | `main` | `main`, ML | Prototype |
|---|---|---|---|
| `markdown-emphasis` (13 forms, 8 places) | 104 of 104 | 56 of 104 | 0 |
| `secret-with-markdown-marks` (13 forms, 8 places) | 104 of 104 | 104 of 104 | 0 |
| `secret-in-a-markdown-table` (3 forms, 8 places) | 24 of 24 | 24 of 24 | 24 |

The prototype gives the same with the ML layer, and no control leaks.

**False positives.** The rules for emails, IP addresses and secrets on 15,473 third-party documents
(Markdown, reStructuredText, text; 45 million characters) and 18,790 source files (210 million), with
the final code: no email or IP address more or less, no secret less, and six more: the example key of
AWS (`AWS Secret Access Key: …`) in four copies of one page, and two JavaScript templates
(`` password: `secret${i}` ``).

**Prototype.** The properties of the test suite at 2,000 examples found that the second reading must
not read XML again: `<password>__01__</password>` holds `__01__`, as written.

**Timing.** 200,000 characters of marks, open or closed, take at most 0.11 s in the rules (0.05 on
`main`), linear. 100 chat messages with marks take 53 ms, 44 on `main`.

Neighbours, sent by `main` and by the prototype, that go to the backlog: HTML's marks
(`<b>Password:</b> …`, `<strong>Password</strong>: …`, `<td>Password</td><td>…</td>`), a term whose words
have marks between them (`**Ana** María López`), and a value on the line after its name.

## External facts verified (2026-12-27)

- CommonMark's specification, "Emphasis and strong emphasis" and "Code spans": one or two `*` or `_`
  open and close emphasis, three both kinds at once; a run that opens is not followed by whitespace,
  one that closes does not follow it; a `_` inside a word opens and closes nothing; inside a code
  span no other mark is read; a code span closes at a run of as many backquotes as opened it.

## Decisions made while implementing

None changes a decision taken with the maintainer. Recorded for the pull request:

- **A value that a `_` joins to a replaced one.** In `12345678Z_Quintanova` the name reads as a word of
  an identifier, but once the number is replaced it stands alone (`[NATIONAL_ID_1]_Quintanova`).
  `main` sent it and its audit did not see it; with the new boundaries the audit refused the request
  when the name was an entity. A text where a `_` touches a detected value is now also searched with
  the detected values masked, as slice 39 does for texts with escapes, so propagation and name
  linking replace it. A dictionary term that the request holds nowhere else is still sent there, as on
  `main` (backlog §9). Found by the differential fuzz: 25 of 12,000 batches refused, 8 on `main`.
- **An unquoted word of letters of any script is prose for the second reading.** The first one takes a
  word with a letter outside ASCII for a password (`Password: Contraseña …`). Taking it after a marked
  name too would replace prose, and would cut a name that only propagation finds
  (`**Token:** Muñoz García`), which `main` replaced whole.
- **A mark that closes inside an address is a character of it**: `_a_b_@example.org` stays whole.

### Found by the security review (2026-12-27)

No blocker, five concerns and six notes, each reproduced on `main` and on the branch. Fixed, each with
a test:

- **A property `max_` refused every request that names Max Müller.** The audit reads `max` in it with
  the new boundaries, while slice 24 protects identifiers by their whole key. An identifier now also
  counts without the `_` at its edges. An entity detected as `Meta` itself still refuses a property
  `_meta`, as it refused `meta` on `main` (usage §6.2).
- **A `_` beside a propagated value** (`Zq7v!_Zq7v!`, with the password known from another text): only
  the last one was replaced, and the audit refused the request. The masked search now also runs beside
  the occurrences that propagation adds.
- **That search took quadratic time on a chain** of such values, one per pass. A text without escapes
  now gets eight passes at most; the audit refuses what a longer chain leaves. Texts with escapes keep
  the loop of slice 39, which has had the same cost since then (backlog §11).
- **A quoted value after a marked name** lost the marks inside its quotes, against the slice's own rule.
  The second reading now takes quoted and braced values from the text as written.
- Two tests of slice 48 no longer proved what their names say, since a `_` with nothing after it now
  bounds a word: each has a second case (`\nQuintanova\_x`).

Left as it is, by decision of the maintainer (2026-12-27):

- **An identifier without the `_` at its edges** costs what slice 24 accepted for the identifier itself:
  with a property `_alicia`, a lower-case `alicia` in a text is sent, where `main` replaced it. The
  alternative refuses every request that has such a property and names the person. Decided: as slice 24.
- **A longer value that a marked term or secret cuts.** With the term `Quintanova` and a person
  `Quintanova Ruiz` found by the ML layer, `main` replaced `_Quintanova Ruiz_` whole and the branch sends
  `Ruiz`; `_Lote 4111 1111 1111 1111_` with the term `Lote 4111` sent `Lote` and now sends the end of the
  card; `**Master key:** 4B Calle Mayor, Madrid` was one address and now gives the secret `4B` and sends the
  rest. The same texts without marks do this on `main` (threat model, risk 1). Decided: this slice goes
  first, and slice 50 fixes the cause, with and without marks, together with the propagated value that a
  longer one cuts (backlog §9). Release 0.22.0 waits for slice 50.

## Dependencies to add

None.

## Files

- `src/aliasgate/terms.py`, `src/aliasgate/detectors/rules.py`, `src/aliasgate/engine.py`.
- `tools/leak_probe.py`: the three candidates.
- `tests/test_terms.py`, `tests/test_engine.py`, `tests/test_audit.py`,
  `tests/detectors/test_dictionary.py`, `tests/detectors/test_rules.py`,
  `tests/proxy/test_app_markdown.py` (new).
- `docs/architecture.md` (§3.2, §4.3, §10), `docs/threat-model.md` (residual risk 1), `docs/usage.md`
  (§5, §6), `docs/plan/backlog.md` (§9), `docs/plan/README.md`, `README.md`, `CHANGELOG.md`.

## Specification

### Boundaries (`terms.py`)

- `WORD_START`, `WORD_END`: no letter or digit right before (after) the word, nor before (after) a run of
  one to three `_` that touches it.
- `TERM_START = WORD_START`; `TERM_END` is `WORD_END` and, as before, no apostrophe and `t` that ends a
  word. The dictionary, propagation, name linking and both searches of the audit share them.
- `build_term_pattern` starts with a lookahead for the first character of the term.

### Rules (`detectors/rules.py`)

- `_without_marks(text) -> tuple[str, Mapping[int, int]]`: the text with each pair of marks written as
  spaces, one character for one, and the start and end of what each pair of backquotes holds. One
  pass over the runs of marks.
- `EMAIL`: a `_` after the domain ends the address. `_scan_addresses` yields each address without the
  marks before it, and the addresses that start at the `_` that ends another.
- `IP_ADDRESS`, version 6: between `WORD_START` and `WORD_END`, and as before next to no colon.
- `_scan_named_secrets(text, plain, code)`: the fields of `text` as on `main`, its XML elements, and
  the fields of `plain` with the names of two words: `api`, `access`, `secret`, `private`,
  `signing`, `encryption` or `master`, spaces or tabs, and `key`, in any case. An unquoted value
  written between marks is replaced by the value inside them; any other value of the second reading
  is added unless it lies inside one of the first or is an unquoted word of letters, not all ASCII.

### Engine (`engine.py`)

- `_read`: name linking and propagation search the masked form of a text also when a `_` stands right
  before or after one of its detected values (`_beside_underscore`), and propagation again beside the
  occurrences it adds, in at most `_UNDERSCORE_PASSES` passes.
- `_analyze`: an identifier also counts without the `_` at its edges.

### Documentation

- Architecture §3.2 (the marks, the names of two words, the addresses), §4.3 step 3 (the boundaries),
  §10: a row.
- Threat model, residual risk 1: emphasis and marked names are read; still sent are tables, HTML's
  marks, a term with marks between its words, and what decision 4 leaves.
- Usage §5 (how a term matches) and §6 (addresses, secrets).
- Backlog §9: the two items are marked as cut into slice 49, and the neighbours are added.
- `CHANGELOG.md`, `### Fixed`.

## Tests

Synthetic values only. Secret-shaped values are assembled at run time.

### Changed by this slice

Approved by the maintainer (decision 3):

- `tests/test_terms.py`, `test_pattern_does_not_match_inside_a_longer_word`: `_Juan Pérez` is no longer
  inside a longer word; `x_Juan Pérez` and `Juan Pérez_x` take its place.
- `tests/test_terms.py`, `test_the_shared_boundaries_are_the_ones_build_term_pattern_uses`: it pins the
  text of the two boundaries and of the pattern.
- `tests/test_engine.py`, `test_two_addresses_that_only_a_backslash_separates_are_both_replaced`: without
  the backslash the two addresses read as two, not as one with a longer local part, so the text gives
  two placeholders and restores as written. Both are still replaced.

Two tests of slice 48 get a second case each and keep the first
(`test_a_value_bounded_only_by_a_backslash_that_is_kept_is_still_replaced`,
`test_an_entity_that_only_a_kept_backslash_bounds_is_reported`).

### New tests

`tests/test_terms.py`

- `test_a_run_of_underscores_at_the_edge_of_a_word_bounds_a_term` (one to six, before, after, both).
- `test_an_underscore_inside_an_identifier_bounds_no_term`.
- `test_a_line_to_fill_in_bounds_a_term_whatever_is_on_its_other_side`.
- Property `test_the_first_character_check_changes_no_match`: the pattern finds what the same pattern
  without the lookahead finds.

`tests/detectors/test_dictionary.py`: `test_a_term_between_the_marks_of_emphasis_is_found`.

`tests/detectors/test_rules.py`

- `test_an_address_between_the_marks_of_emphasis_is_found_without_them`,
  `test_an_underscore_ends_an_address`, `test_an_address_may_start_at_the_underscore_that_ends_another`,
  `test_an_underscore_that_opens_no_emphasis_stays_in_the_address`,
  `test_an_address_of_marks_only_is_found_whole`,
  `test_an_ipv6_address_between_the_marks_of_emphasis_is_found`,
  `test_an_identifier_with_colons_is_no_ipv6_address`.
- `test_a_secret_whose_name_or_value_has_marks_is_found` (one case per form),
  `test_the_marks_around_an_unquoted_value_are_no_part_of_the_secret`,
  `test_a_quoted_or_braced_value_keeps_its_marks`, `test_a_value_in_xml_keeps_its_marks`,
  `test_a_value_between_backquotes_ends_at_the_last_one`,
  `test_a_value_between_backquotes_that_reads_as_code_is_no_secret`,
  `test_marks_inside_code_are_characters`, `test_a_masked_value_hides_no_field`,
  `test_marks_that_do_not_pair_are_characters`,
  `test_other_marks_around_a_marked_name_do_not_hide_its_value` (found by the mutation check),
  `test_a_quoted_value_after_a_marked_name_counts_as_written`,
  `test_a_star_right_after_the_separator_is_a_character_of_the_value`, `test_a_key_named_in_two_words_is_a_secret`,
  `test_other_words_before_key_name_no_secret`,
  `test_a_field_after_a_name_of_two_words_is_still_found`,
  `test_a_value_that_reads_as_code_without_its_marks_keeps_them`,
  `test_a_word_of_letters_of_any_script_after_a_marked_name_is_no_secret`,
  `test_credentials_of_letters_after_a_marked_authorization_name_are_a_secret`.
- Property `test_the_reading_without_marks_loses_no_secret`: every letter and digit of a value found
  by the fields as written is in a secret of the text.
- Property `test_a_password_between_any_marks_is_one_secret`; property
  `test_the_text_without_marks_keeps_every_offset`.
- `test_marks_are_read_in_linear_time`.

`tests/test_engine.py`

- `test_a_value_between_marks_is_replaced_and_restored_as_written`,
  `test_a_value_between_marks_is_one_entity_with_the_value_written_plainly`,
  `test_a_value_that_an_underscore_joins_to_a_replaced_one_is_replaced_too`,
  `test_a_word_of_an_identifier_next_to_no_replaced_value_stays`,
  `test_values_that_underscores_join_to_a_propagated_one_are_replaced_too`,
  `test_a_long_chain_joined_by_underscores_takes_linear_time_and_is_refused`,
  `test_an_identifier_with_underscores_at_its_edges_is_never_a_lower_case_form`,
  `test_a_long_chain_of_values_glued_in_a_text_with_an_escape_is_replaced_whole` (passes on `main`).

`tests/test_audit.py`: `test_an_entity_between_underscores_in_an_unread_field_is_reported`,
`test_an_entity_inside_an_identifier_is_not_reported`.

`tests/proxy/test_app_markdown.py`, on both routes:
`test_a_value_between_marks_does_not_reach_the_upstream_and_is_restored` (pasted and as a tool result),
`test_a_term_between_marks_in_a_field_sent_as_it_is_rejects_the_request`.

**Mutation** (`tools/mutants.py`):

- `terms`: each of the four lookbehinds of `WORD_START` removed; `WORD_END` with up to two `_`; without its
  `_`; the lookahead of the first character for another character;
- `rules`, `_without_marks`: runs of four read as marks; a line break does not close; an opening run
  after a letter; one after `=`; one before a space; a closing run after a space; one before a
  letter; marks inside code kept as pairs; the code spans not recorded; a pair left open after it
  closes;
- `rules`, addresses: the `_` that opens an emphasis kept; every `_` before an address removed; the next
  address not read; its `_` kept;
- `rules`, IPv6: the colon left out of either boundary;
- `rules`, secrets: the second reading left out; without the names of two words; only when the text
  holds marks; the value with its marks kept; the value inside a quoted one put in its place; a value
  inside another added; the value between backquotes cut at `&`; one with a space read whole; the
  punctuation at its end removed; a word of letters outside ASCII added; one between quotes left out;
- `engine`: the masked form not searched beside a `_`; only when the `_` stands after the value; only
  before it.

## Acceptance checklist

- [ ] `leak_probe.py markdown-emphasis secret-with-markdown-marks` gives 104 leaked of 104 each on
      `main` and 0 on the branch, controls 0.
- [ ] No other candidate leaks more than on `main`; no evaluation report gets worse.
- [ ] Only the three expectations above change.
- [ ] A differential fuzz of batches finds no value that `main` replaces or refuses and the branch
      sends.
- [ ] The adversarial inputs run in linear time.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, threat model, usage, backlog, plan README, README and CHANGELOG are updated in
      the same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- **Tables** (decision 2), Markdown's and CSV's: the next slice.
- **HTML's marks**: `<b>Password:</b> …`, `<strong>Password</strong>: …`, `<td>Password</td><td>…</td>`.
- **A term with marks between its words** (`**Ana** María López`, `**Logística Norte Sur** S.L.`): the
  pattern of a term, its key and its surface would have to read them.
- **A value on the line after its name**, or after a note in parentheses (`Password (admin): …`).
- **A term that a `_` joins to a value of the rules** and that the request holds nowhere else
  (`12345678Z_Ana María López.pdf`), and the `_` that the ML layer keeps in a value it finds
  (backlog §9).
- **A term inside an identifier** (`cliente_quintanova_id`): a placeholder there breaks the code, and a
  tool so named could no longer be sent.
- The other leaks that slice 48 left in backlog §9.
