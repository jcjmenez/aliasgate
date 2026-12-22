# Slice 48: a backslash before punctuation or a space

## Goal

Markdown writes a backslash before a punctuation character that it should not read as a mark, and
converters write more of them than Markdown needs: turndown, for instance, one before every `_`
(`vidal\_ortiz@example.org`). `ana.vidal\@example.org`, `078\-05\-1120` and `\(415\) 555\-2671`
are the same values to a reader of Markdown. A regular expression and LaTeX write them too, and a
shell writes one before a space (`/home/Ana\ María\ López`). The provider's model reads the value as if the backslash were
not there. The gateway decoded only the three JSON defines (`\"`, `\\`, `\/`), so it found no value
written so, or found a part of it, in any text and under any key; the leak audit did not find it
either (backlog §9, "Markdown escapes"; found while fixing the blocker of slice 47).

After this slice every text, every object key and every string the leak audit searches is also
read without a backslash before ASCII punctuation or a space. The new probe candidate
`backslash-before-punctuation` sent the value in 112 of 120 requests on `main`, and in none after it.

## Depends on

Slice 47 (merged). No open pull request.

## Decisions taken with the maintainer before implementation (2026-12-22)

The maintainer chose this item over the schema property's name (114 probe requests), the
robustness items of backlog §11 and a release, as the leak most likely in real use.

1. **A backslash before a space is read too.** Shells write paths so, and pandoc a no-break space.
   It is the same mechanism with one more character: it closes 8 of 8 requests and adds no
   detection in 2,668 third-party files. Rejected: only the punctuation Markdown defines.
2. **The value restores without its backslashes** (`vidal_ortiz@example.org`), as a value written
   with JSON escapes already restores decoded. It then works in a tool call and is one entity with
   the value written plainly. The cost: a password that really holds a backslash before a
   punctuation character comes back without it, and a tool that edits a file by its exact text
   does not match the escaped text. Rejected: the form as written, with which a tool would
   write to `vidal\_ortiz@example.org`.
3. **Four leaks found next to this one go to the backlog**, for the next slice: they come from
   word boundaries and from marks around a value, not from escapes (see "Out of scope").

## Decisions made while writing this spec

These follow from the decisions above or from the existing contracts. They are binding.

- **A third form, not another decoded form.** A text is read as written, decoded as before, and
  decoded without those backslashes too. The first prototype removed them in the one decoded form,
  and sent values that `main` replaces: 621 of 80,000 generated texts. In `\nQuintanova\_` the line
  break is decoded and the `_` becomes a letter of the word before it, so neither form has the
  word alone, while the form that keeps the backslash has.
- **The third form only adds spans.** On the decoded form, a span of the text as written that cuts
  an escape, and that a span of the decoded form overlaps, is dropped (slice 28): it read the
  escape as characters. A span that cuts a backslash from its punctuation read nothing wrong, and
  dropping it lost values: a password up to `\(` that the third form reads as a call. So no span
  is dropped for the third form.
- **Two of its spans are not added**, because they would take another value with them:
  - a placeholder already found is not read again with the backslash before it: `[EMAIL_1]` in
    `password=…\[EMAIL_1]` would become `\[EMAIL_1]`, overlap the password and win;
  - a number of the rules that overlaps a placeholder: `1] (415) 555-2671` is a phone number with
    its country code to `phonenumbers`, it would merge with the number the other forms find
    (slice 32), and the placeholder would then win over both.
- **Email addresses of the rules that overlap become one**, as numbers and secrets do. Two forms
  can read two addresses that overlap: in `a@example.org\_b@example.org` the third form reads one
  whose local part is `example.org_b`. The longest would win and the rest of the other would be sent.
- **An IP address joins the numbers it overlaps** (slice 32). `4111 1111 1111 1111 192.0.2.44`
  sent `.0.2.44` on `main`: `1111 1111 1111 192` passes the Luhn check too, so the card reaches into
  the address and wins over it. Read without backslashes, a card written `4111\ 1111\ …` would do
  the same to an address that is replaced today. Merged, both are one placeholder.
- **The third form is read only when it differs** from the decoded one, so a text without
  a backslash before punctuation or a space costs what it did, and a text with both costs three
  readings, the ML layer's included (each cached).
- **Only ASCII punctuation and the space (U+0020).** CommonMark defines the first; a backslash
  before a letter is a path, a regular expression's class or another language's escape; before a
  line break, Markdown reads a line break, and nothing is written in place of it.
- **`URL` surfaces lose the backslashes too.** They are not part of the URL, as its percent escapes
  are.
- **`decode` keeps its behaviour**; `decode(..., unescaped=True)` also removes the backslashes, and
  `decodings(text)` gives the forms. No existing expectation changes.
- **The grammar of a custom tool keeps its own unescaped reading** (slice 47): it also reads `\s`
  and a backslash before a character that is not ASCII, and is never changed.

## Found while specifying (2026-12-22, synthetic data)

**Leak probe.** `backslash-before-punctuation`, 15 forms in 8 places: 112 of 120 on `main`, 0 on
the prototype (`proto-48`); 0 of 112 controls on both.

**Differential fuzz.** Texts of one to three synthetic values, written with backslashes, JSON
escapes or percent escapes, joined by 27 separators, through the engine with the probe's
settings, on `main` and on the prototype; a value counts when a reader can still recover it from
the output.

| Prototype | Texts | `main` | Prototype | Sent only by the prototype |
|---|---|---|---|---|
| the backslash removed in the decoded form | 80,000 | 53,945 | 16,074 | 621 |
| a third form, dropping spans that cut an escape | 80,000 | 53,945 | 15,574 | 122 |
| a third form that only adds | 80,000 | 53,945 | 15,482 | 22 |
| without its numbers over a placeholder | 80,000 | 53,945 | 15,463 | 3 |
| the blanked text always searched | 80,000 | 53,945 | 15,457 | 0 |
| the same, other seeds | 60,000 | 40,308 | 11,790 | 2 |
| overlapping email addresses merged | 140,000 | 94,253 | 27,230 | 0 |
| IP addresses merged with numbers | 140,000 | 94,253 | 27,234 | 0 |

What both still send is a value glued to a letter or a digit by a separator. The leak audit
rejected 3 of the 60,000 texts on `main` and none on the prototype.

**Properties.** At 20,000 examples the property that the third form never leaves out a replaced
letter or digit found the IP address above, which 2,000 examples and the fuzz had not. With it
merged, every new property passes at 20,000.

**False positives.** The rules on 2,668 third-party files that hold such a backslash (Python,
JavaScript, TypeScript, JSON, Markdown, shell; 44 million characters): 3,361 spans on `main`, 3,372 on
the prototype. The added ones are values: an OID with the shape of an IP address in a regular
expression, and addresses in the tests of URL parsers. Merging IP addresses changes one file, a test
of IPv6 addresses.

**Timing.** Decoding 200,000 characters of backslashes, `\.`, `\&amp;`, `\%5C` or table cells takes at
most 0.06 s on both; the engine with the rules 0.28 to 0.58 s (0.08 to 0.38 on `main`), linear.

## External facts verified (2026-12-22)

- CommonMark's specification, "Backslash escapes": any ASCII punctuation character may be
  backslash-escaped, and a backslash before another character is a literal backslash.
- Pandoc's manual, extension `all_symbols_escapable`: any punctuation or space character after a
  backslash is read literally, a space as a no-break space.
- turndown's `escapeMarkdown`: a backslash before every `_`, `*`, `[`, `]`, backquote and backslash,
  and before a list or heading mark at the start of a line.

## Dependencies to add

None.

## Files

- `src/aliasgate/escapes.py`, `src/aliasgate/engine.py`, `src/aliasgate/audit.py`,
  `src/aliasgate/detectors/rules.py`.
- `tools/leak_probe.py`: candidate `backslash-before-punctuation`.
- `tests/test_escapes.py`, `tests/test_engine.py`, `tests/test_audit.py`,
  `tests/detectors/test_rules.py`, `tests/proxy/test_app_backslashes.py` (new).
- `docs/architecture.md` (§3.3, §4.3, §4.6, §8, §10), `docs/threat-model.md` (residual risks 1 and 9),
  `docs/usage.md` (§6, §6.2, §7, §8), `docs/plan/backlog.md` (§9), `docs/plan/README.md`,
  `README.md`, `CHANGELOG.md`.

## Specification

### Decoding (`escapes.py`)

- `decode(text, *, json_only=False, surface=False, unescaped=False) -> Decoded`: with `unescaped`,
  each level also replaces a backslash before a space or an ASCII punctuation character by that
  character. The JSON escapes come first, so `\"`, `\\` and `\/` are what they were.
- `Decoded.unescaped: bool = False`: whether it was decoded so.
- `decodings(text) -> tuple[Decoded, ...]`: `decode(text)`, then `decode(text, unescaped=True)` when
  its text differs. The first may be unchanged.

### Engine (`engine.py`)

- The forms of a text are those of `decodings` that differ from it; none when nothing decodes.
- Detection runs on the text and on each form. For the decoded form, spans are moved and dropped
  as before. For the unescaped form, `_added` gives the moved spans that join those found.
- Overlapping `EMAIL` spans of the rules are merged, after numbers and secrets, and `IP_ADDRESS`
  joins the types of `_RULE_NUMBERS`.
- `_surface` decodes with `unescaped=True`, for a `URL` with `json_only=True` too. A `LITERAL` keeps
  its range as written.
- Name linking, propagation and the search with the occurrences blanked read every form; the
  blanked text is searched even when it holds nothing left to decode, as before.

### Audit and rules

- `audit._forms` gives a string and each of its `decodings` that differ.
- `rules._key_names` gives each reading of a key once: decoded, unescaped, as written.

### Documentation

- Architecture §4.6: the third form, what it adds and what it does not; §3.3: the merges of
  email addresses and IP addresses; §8: the audit; §10: a row.
- Threat model, residual risk 1: a backslash before punctuation is read; still sent are the four
  leaks of "Out of scope". Risk 9: a value with backslashes in a field sent as it is.
- Usage §6, §6.2 (three readings), §7 (restored without backslashes) and §8.
- Backlog §9: the item is marked as cut into slice 48, and the four leaks are added.
- `CHANGELOG.md`, `### Fixed` and `### Changed`.

## Tests

Synthetic values only. Secret-shaped values are assembled at run time.

### Changed by this slice

No expectation changes: the tests of `main` pass on the new code. Four tests read more:

- `test_no_detected_surface_remains_in_the_output_or_its_decoded_form`,
  `test_no_detected_surface_remains_in_the_output_or_its_fully_decoded_form` and
  `_assert_no_detected_surface_left` (`tests/test_engine.py`) search every form of the output,
  which is stricter.
- `test_detect_keyed_holds_every_span_of_detect_and_no_more_under_other_keys`
  (`tests/detectors/test_rules.py`): "a key that names nothing" is read in every form, since the
  rules now read three (slice 46 did the same for two).
- The type of `_masked` in two tests that count its calls.

### New tests

`tests/test_escapes.py`

- `test_a_backslash_before_punctuation_or_a_space_is_removed_when_asked`, over the 33 characters.
- `test_a_backslash_before_anything_else_stays_as_written`.
- `test_a_backslash_before_punctuation_decodes_with_the_other_kinds` (nested, `%5C_`, `&#92;_`).
- `test_a_removed_backslash_is_in_the_range_of_the_character_after_it`,
  `test_json_only_and_surface_remove_the_backslash_too_when_asked`,
  `test_decodings_give_the_form_with_its_backslashes_then_the_one_without_them`.
- Property `test_a_text_with_backslashes_before_its_punctuation_reads_as_without_them`; property
  `test_the_ranges_without_backslashes_are_in_order_and_cover_every_visible_character`.
- `test_reading_backslashes_takes_linear_time`.

`tests/test_engine.py`

- `test_a_value_written_with_backslashes_is_replaced_whole_and_restored_without_them`, over 12 values;
  `test_a_secret_under_a_name_written_with_backslashes_is_replaced`;
  `test_propagation_and_name_linking_find_a_value_written_with_backslashes`;
  `test_an_allow_list_entry_drops_a_value_written_with_backslashes`;
  `test_a_url_written_with_backslashes_comes_back_without_them`;
  `test_a_text_is_detected_once_in_each_form_that_differs`.
- What the fuzz found: `test_a_value_bounded_only_by_a_backslash_that_is_kept_is_still_replaced`,
  `test_a_secret_next_to_a_placeholder_written_with_a_backslash_is_still_replaced`,
  `test_a_phone_number_after_a_placeholder_is_still_replaced`,
  `test_a_placeholder_read_only_without_its_backslashes_is_a_literal_restored_as_written`,
  `test_two_addresses_that_only_a_backslash_separates_are_both_replaced`,
  `test_an_ip_address_that_a_card_candidate_cuts_is_replaced_with_the_card`,
  `test_a_value_next_to_the_only_escape_of_a_text_is_searched_once_it_is_blanked`.
- Property `test_the_form_without_backslashes_never_leaves_out_a_replaced_letter_or_digit`: every
  letter and digit replaced without the third form is replaced with it.
- Property `test_values_written_with_backslashes_give_the_output_of_the_values_written_plainly`.

`tests/test_audit.py`: `test_an_entity_written_with_backslashes_in_an_unread_field_is_reported`,
`test_an_entity_that_only_a_kept_backslash_bounds_is_reported`.

`tests/detectors/test_rules.py`: `test_a_key_written_with_a_backslash_names_what_the_plain_key_names`,
`test_a_key_is_read_once_in_each_form_that_differs`.

`tests/proxy/test_app_backslashes.py`, on both routes:
`test_a_value_with_backslashes_does_not_reach_the_upstream_and_is_restored_without_them` (pasted and
as a tool result), `test_a_value_with_backslashes_in_a_field_sent_as_it_is_rejects_the_request`.

**Mutation** (`tools/mutants.py`):
- `escapes`: the space, the `_` or the `-` left out of the marks; `decodings` returns the decoded form
  only; returns the unescaped form only; its early return ignores the backslash;
- `engine`: the unescaped form drops the spans that cut an escape; `_added` keeps every
  placeholder; keeps every number; looks only at the placeholders found before; emails are not
  merged; IP addresses do not join the numbers; `_surface` keeps the backslashes, for a URL and for the rest; `_masked` gives only the forms
  that differ;
- `audit._forms` searches the text and its last form only; `_key_names` reads the decoded form only.

## Acceptance checklist

- [ ] `leak_probe.py backslash-before-punctuation` gives 112 leaked of 120 on `main` and 0 on the
      branch, controls 0.
- [ ] No other candidate leaks more than on `main`; no evaluation report gets worse.
- [ ] No existing expectation changes.
- [ ] The differential fuzz finds no value that only the branch sends.
- [ ] The adversarial inputs run in linear time.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, threat model, usage, backlog, plan README, README and CHANGELOG are updated in
      the same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

Found while measuring, on `main` and older than this slice; in backlog §9 for the next slice:

- **Markdown emphasis with `_`**: `_Ana María López_`, `_Logística Norte Sur S.L._` and
  `_ana.vidal@example.org_` are sent, 12 of 12 requests; numbers and `**…**` are replaced.
- **A secret after a name with marks**: `**Password:** …`, `**Password**: …` and `` password: `…` ``
  are sent, 12 of 12 requests.
- **An address with `%2B` in a URL query** (`?to=ana.vidal%2Bcrm%40example.org`): the `+` the escape
  stands for is read as a space in the next level, and `ana.vidal` is sent, 4 of 4 requests.
- **A US phone number in parentheses after a placeholder** (`[EMAIL_1] (415) 555-2671`): the rule
  reads the `1` as its country code, and the number loses to the placeholder.

Also out: escapes of programming languages (`\x41`, `\u{41}`, `\N{…}`), a backslash before a character
that is not ASCII, quoted-printable and base64 (backlog §16).
