# Slice 48: a backslash before punctuation or a space

## Goal

Markdown writes a backslash before a punctuation character that it should not read as a mark, and
converters write more of them than Markdown needs: turndown, for instance, one before every `_`
(`vidal\_ortiz@example.org`). `ana.vidal\@example.org`, `078\-05\-1120` and `\(415\) 555\-2671`
are the same values to a reader of Markdown. A regular expression and LaTeX write them too, and a
shell writes one before a space (`/home/Ana\ María\ López`). The provider's model reads the value as
if the backslash were not there. The gateway decoded only the three JSON defines (`\"`, `\\`, `\/`), so it found no value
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
   detection in 2,646 third-party files. Rejected: only the punctuation Markdown defines.
2. **The value restores without its backslashes** (`vidal_ortiz@example.org`), as a value written
   with JSON escapes already restores decoded. It then works in a tool call and is one entity with
   the value written plainly. The cost: a password that really holds a backslash before a
   punctuation character comes back without it, and a tool that edits a file by its exact text
   does not match the escaped text. Rejected: the form as written, with which a tool would
   write to `vidal\_ortiz@example.org`.
3. **Four leaks found next to this one go to the backlog**, for the next slice: they come from
   word boundaries and from marks around a value, not from escapes (see "Out of scope").

## Decision taken with the maintainer after the security reviews (2026-12-22)

4. **A value that propagation finds and a longer value cuts is left as on `main`**, for a slice of its
   own (backlog §9): `[PROJECT_1] 1111 1111 1111` for `Lote 4111 1111 1111 1111`, with the card in
   another message. The second version of this slice replaced both as one value, in every text, because its
   design needed it. The second review found that matches that chain cost memory of quadratic size
   and that the numbers of earlier texts could change; the final design does not need it.

## Decisions made while writing this spec

These follow from the decisions above or from the existing contracts. They are binding.

- **Two readings of the batch, united.** A batch in which some text holds a backslash before
  punctuation or a space is read twice by the algorithm of `main` (steps 1 to 3 of architecture
  §4.3): as it is, and as it would be written without those backslashes. Every range that either
  replaces is replaced, and every entity of either is an entity of the result, so nothing that
  `main` replaces or refuses is lost, by construction. This is the third design; what the first two
  sent is in "Found by the security reviews".
- **Overlaps become the union.** Occurrences of the two readings that overlap become one over the
  range of them all: the one that covers it, or a new value of the type of the first in the order of
  the layers.
- **A placeholder that only the second reading gives never touches a value.** `[Tel\ 1]` without its
  backslash has the shape of a placeholder, which wins every overlap. It is left out where it
  overlaps anything of the first reading.
- **A value written with backslashes is two entities**: without them, which its occurrences get and
  restore (decision 2), and as written, which is only searched for. `see Zq7v\_Px3L\_old` holds the
  password of another text as a whole term only while its backslashes are there.
- **Numbers follow the texts**, those of the first reading first, so that a text added at the end
  changes no number of the others. They may skip some (`[EMAIL_1]`, then `[EMAIL_4]`).
- **A batch without such a backslash is processed exactly as before**: same output, same cost.
- **A backslash before an encoded character is not one before its `%` or `&`.** `\&ntilde;` and
  `\%C3%B1` decode to `\ñ`, a backslash before a letter, which stays; `\%40` and `\&amp;` still give `@`
  and `&`, one level later.
- **Only ASCII punctuation and the space (U+0020).** CommonMark defines the first; a backslash
  before a letter is a path, a regular expression's class or another language's escape; before a
  line break, Markdown reads a line break, and nothing is written in place of it.
- **`URL` surfaces lose the backslashes too.** They are not part of the URL, as its percent escapes
  are.
- **`decode` keeps its behaviour**; `decode(..., unescaped=True)` also removes the backslashes, and
  `decodings(text)` gives the forms. No existing expectation changes.
- **Object keys are read without their backslashes too.** The rules split most keys at the
  punctuation (`api\_key`), but not a name in capitals (`GITHUB\_TOKEN`).
- **A value that is none without its backslashes stays one as written, and restores so.** In
  `token: user\_id` only the backslash hides from the rules that `user_id` is a name. As an entity,
  `user_id` would refuse every request with a tool property of that name.
- **The grammar of a custom tool keeps its own unescaped reading** (slice 47): it also reads `\s`
  and a backslash before a character that is not ASCII, and is never changed.

## Found by the security reviews (2026-12-22, synthetic data)

**First version** (bed11bc): the spans of a third form were added to those of the other two before
overlaps were resolved. Four blockers and one concern, each reproduced on both trees: `main` replaced
or refused the value, and the branch sent it.

| Case | Text | Sent by bed11bc |
|---|---|---|
| a surface without its backslash, bounded by a kept one | `password: Zq7v\_Px3L`, then `see Zq7v\_Px3L\_old` | the password |
| a placeholder of the third form over a number | `[Tel\ 1] (415) 555-2671` | the phone number |
| the same, over an entity found by its context | `\[SSN\ 078051120\]`, then `Look up 078051120` | the SSN |
| an address of the third form over that entity | `SSN 078051120\@example.org`, then the same | the SSN |
| a term of the third form that cuts a card | `Lote\ 4111 1111 1111 1111`, term `Lote 4111` | 12 digits |
| a number of the third form that drags another into a term | `Lote 1\-(415) 555-2671`, term `Lote 1` | the phone number |
| an IP address merged with a card, no longer an entity | `4111\ 1111\ … 192.0.2.44`, then `192.0.2.44.51234` | the address |
| an address merged with another, no longer an entity | `a@example.org\_b@example.org`, and `a@…` in a field sent as it is | the address (`main` refused) |
| a model that gives a shorter name without the backslash | `Ana María López pidió foo\_bar` | `López` |

**Second version** (431df44): the third form was resolved on its own and joined to the other two
before names were linked and values propagated; the patterns of propagation and the audit accepted
backslashes; a match that a longer value cut joined it. Four blockers and four concerns, reproduced:

| Case | Text, with a secret in another text | Sent by 431df44 |
|---|---|---|
| a backslash before an encoded letter | `see Zq7v\ñx`, secret written `Zq7v\&ntilde;x` or with `%50` | the secret |
| a cut next to an invisible character, or one that cuts an escape | `<U+200B>Zq7v:Px3L\_x@example.org`, `x\nPx:3L7\_y@example.org` | the start of the secret |
| a placeholder of the third form over a propagated value | `Zq7v[ab\ 12]x` | the secret |
| a longer value of the third form blanked a boundary | `ref%20Zq7v:Px3L192.0.2.44\_x@example.org` | the start of the secret |
| a word of a name inside a longer value was no entity | `a López\_x@example.org`, and `López` in a field sent as it is | the word (`main` refused) |
| a run of backslashes in a secret | 60 of them, written `%2525…5C` | nothing: the pattern took exponential time |

The other concerns: a secret read as `string\` made every `string` of the request one, matches that
chain cost memory of quadratic size, and values joined by propagation changed the numbers of
earlier texts. All are tests now, and none can happen in the final design: its first reading is the
algorithm of `main`, and its patterns are those of `main`.

**Third version** (2889849), this design: no value that `main` replaces was sent. One blocker, a
refusal: every value found with backslashes became an entity without them too, also one that the
second reading rejects (`token: user\_id`, `Password: \*\*\*\*\*\*`, an allow-listed value), and the audit
then refused requests that `main` forwards. Three concerns, fixed too: a word searched only where it
is capitalised could keep the spelling of the second reading (`Groß Logistik` for `GROSS LOGISTIK`)
and be missed by the audit; the last search did not read the text as written, which the audit does;
and a value the union builds from two detected ones was numbered after all texts. Of its five nits,
four were fixed (a value restored in ASCII or, a `URL`, without its percent escapes; the type
`analyze` gives; names in capitals as keys; a tuple built again for each text) and one is in "Out of
scope" (`\&Ortiz;`).

The properties of the first two versions could not reach these cases: single texts, then batches
without secrets that hold a mark or a placeholder's shape. The final one draws batches with terms
with digits, texts shaped like placeholders, values found only by their context, secrets that hold
`:`, `[ab 12]` or a backslash, invisible characters, a model whose spans depend on the form, and a
value in a field nobody reads, words of names included.

**Fourth review** (c868869): no blocker. One concern, fixed: the surface of the text as written was
kept for every value and not only for a word searched where it is capitalised, so a later spelling
changed what an earlier text restores. Two nits, fixed: a value could restore in the case of
another occurrence, and the usage guide did not name the value that comes back as written.

**Fifth review** (a3474d4): no blocker. One concern, fixed: two texts that write one value in two ways,
with a `+` and with a space or with other percent escapes in a `URL`, shared a placeholder, so one of
them restored the other's. Each way is now an entity of its own. One nit, fixed: the restored case of
a bare name could change with a later text. A sixth review, of that fix, found one case where a text
added at the end changed the number of a propagated value; fixed.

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

These versions read the third form together with the others, and single texts could not show what the
security reviews found. The final version was compared with `main` on batches: one to three texts,
with everything the final property draws (above) and `URL` on in half of them. In 25,500 batches
no text loses a letter or a digit that `main` replaces, no value is sent in a field where `main`
refused it, and the branch replaces more in 31,416 texts. The leak audit refused the engine's own
output in 13 batches on `main` and 3 on the branch.

**Stability.** A text with a backslash added at the end of 7,200 batches changed an earlier text in 151
on the branch and in 149 on `main`: a value found in the new text is propagated to an earlier one,
as on `main` (backlog §14).

**False positives.** The rules on 2,646 third-party files that hold such a backslash (Python,
JavaScript, TypeScript, JSON, Markdown, shell; 44 million characters): 2,308 spans on `main`, 2,313 on
the branch, and 4 files that differ. The added ones are values: an OID with the shape of an IP
address in a regular expression, and addresses in the tests of URL parsers.

**Timing.** Decoding 200,000 characters of backslashes, `\.`, `\&amp;`, `\%5C` or table cells takes at
most 0.06 s on both; the engine with the rules 0.27 to 0.56 s (0.08 to 0.38 on `main`), linear. 100
chat messages take 23 ms written plainly on both, and 59 ms with a backslash in each (23 on `main`,
which left the values). Many distinct values in one text cost the square of their number, as on
`main` (backlog §11).

## External facts verified (2026-12-22)

- CommonMark's specification, "Backslash escapes": any ASCII punctuation character may be
  backslash-escaped, and a backslash before another character is a literal backslash.
- Pandoc's manual, extension `all_symbols_escapable`: any punctuation or space character after a
  backslash is read literally, a space as a no-break space.
- turndown's `escapeMarkdown`: a backslash before every `_`, `*`, `[`, `]`, backquote and backslash,
  and before a list or heading mark at the start of a line.

## Decisions made while implementing

None changes a decision taken with the maintainer or made while writing this spec. Recorded for
the pull request:

- **Versions.** What the security reviews found in each is above; the tests listed there fail on the
  version they were found in (one of them does not end on the second).
- **The generator reaches its case.** Of 2,000 batches of the final property, 1,760 are read twice and
  in 1,162 the second reading changes the output.

## Dependencies to add

None.

## Files

- `src/aliasgate/escapes.py`, `src/aliasgate/engine.py`, `src/aliasgate/audit.py`.
- `tools/leak_probe.py`: candidate `backslash-before-punctuation`.
- `tests/test_escapes.py`, `tests/test_engine.py`, `tests/test_audit.py`,
  `tests/proxy/test_app_backslashes.py` (new).
- `docs/architecture.md` (§4.6, §4.7 new, §8, §10), `docs/threat-model.md` (residual risks 1, 7 and 9),
  `docs/usage.md` (§6, §6.2, §7, §8), `docs/plan/backlog.md` (§9, §11), `docs/plan/README.md`,
  `README.md`, `CHANGELOG.md`.

## Specification

### Decoding (`escapes.py`)

- `decode(text, *, json_only=False, surface=False, unescaped=False) -> Decoded`: with `unescaped`,
  each level also replaces a backslash before a space or an ASCII punctuation character by that
  character, but for a `%` or an `&` that starts a sequence that decodes. The JSON escapes come first,
  so `\"`, `\\` and `\/` are what they were.
- `Decoded.unescaped: bool = False`: whether it was decoded so.
- `decodings(text) -> tuple[Decoded, ...]`: `decode(text)`, then `decode(text, unescaped=True)` when
  its text differs. The first may be unchanged.

### Engine (`engine.py`)

- `_read(batch, keys, allow_keys, known, ...) -> _Reading`: steps 1 to 3 of `main` on one reading of a
  batch, unchanged; `known` holds what was already detected in the texts that do not differ. A
  `_Reading` has the mapping, the entities each text created, what was detected and the
  occurrences.
- `_analyze` reads the batch as it is, and returns that result when no text has a form without
  backslashes (`_unescaped_or_none`). Otherwise it reads the batch of those forms too, with the allow
  list extended by its entries without backslashes, unites the two and searches again.
- `_unite(texts, forms, written, plain)`: one mapping and the occurrences of each text. `_Copies` copies
  the entities of a reading, text by text, with their families; `_joined` puts together the
  occurrences that overlap.
- `_search_again`: every entity in every form of each text that has any, with the occurrences
  blanked, until a pass finds nothing new.
- `_plain(value)`: a value without those backslashes, decoded as a surface is; `_without_backslashes`: an
  object key or an allow-list entry as the second reading reads it.

### Audit (`audit.py`)

- `_forms` gives a string and each of its `decodings` that differ from it.

### Documentation

- Architecture §4.7: the reading without backslashes and the union; §4.6: `decode` and `decodings`;
  §8: the audit; §10: a row.
- Threat model, residual risk 1: a backslash before punctuation is read; still sent are the
  leaks of "Out of scope". Risk 9: a value with backslashes in a field sent as it is.
- Usage §6, §6.2 (a second reading), §7 (restored without backslashes) and §8.
- Backlog §9: the item is marked as cut into slice 48, and the four leaks are added.
- `CHANGELOG.md`, `### Fixed` and `### Changed`.

## Tests

Synthetic values only. Secret-shaped values are assembled at run time.

### Changed by this slice

No expectation changes: the tests of `main` pass on the new code. Three checks of
`tests/test_engine.py` read more, which is stricter: that no detected surface remains in the output
(`test_no_detected_surface_remains_in_the_output_or_its_decoded_form`, the same for its fully decoded
form, and `_assert_no_detected_surface_left`) is searched in every form of it.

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
  `test_a_value_next_to_the_only_escape_of_a_text_is_searched_once_it_is_blanked`.
- What the security reviews found: `test_a_value_bounded_by_a_kept_backslash_is_propagated_to_a_later_text`,
  `test_a_placeholder_read_only_without_backslashes_does_not_take_a_number_found_before`,
  `test_a_value_covered_by_one_read_without_backslashes_stays_an_entity`,
  `test_two_addresses_joined_into_one_are_each_audited`,
  `test_a_term_read_without_a_backslash_does_not_cut_a_card_found_before`,
  `test_a_number_read_without_a_backslash_does_not_take_a_phone_number_into_a_term`,
  `test_two_terms_that_overlap_between_the_forms_are_both_covered`,
  `test_a_contextual_span_that_changes_without_backslashes_loses_no_word`,
  `test_a_propagated_value_that_a_longer_one_cuts_is_replaced_whole`,
  `test_a_value_the_text_as_written_replaces_is_never_cut` (six cases),
  `test_a_word_of_a_name_inside_a_longer_value_is_still_audited`,
  `test_a_value_with_a_long_run_of_backslashes_is_searched_in_linear_time`,
  `test_a_backslash_after_a_common_word_makes_no_entity_of_the_word`.
- What the third one found:
  `test_a_value_the_reading_without_backslashes_rejects_refuses_no_request` (four cases),
  `test_a_value_the_reading_without_backslashes_rejects_restores_as_written`,
  `test_a_word_searched_only_capitalised_keeps_the_surface_of_the_text_as_written`,
  `test_a_value_only_the_text_as_written_bounds_is_replaced_in_it`,
  `test_a_union_of_detected_values_is_numbered_with_its_text`,
  `test_a_value_only_the_reading_without_backslashes_finds_restores_in_its_own_form`,
  `test_a_key_written_with_a_backslash_names_a_secret`. What the fourth one found:
  `test_a_later_spelling_does_not_change_what_an_earlier_text_restores`,
  `test_a_value_restores_in_the_case_it_was_detected_in`.
- One for each mutant that survived the first mutation run:
  `test_a_value_written_with_backslashes_is_audited_as_written_too`,
  `test_the_last_search_does_not_look_for_placeholders`,
  `test_a_text_that_is_the_same_without_backslashes_is_detected_once`,
  `test_a_word_that_one_reading_detects_in_lower_case_is_audited_in_lower_case`,
  `test_a_placeholder_inside_a_union_does_not_give_its_type`,
  `test_the_last_search_reads_the_form_without_backslashes`,
  `test_the_last_search_goes_on_until_a_pass_finds_nothing_new`,
  and for the lines of the last fixes `test_a_plus_and_a_space_restore_each_as_its_text_writes_it`,
  `test_two_urls_that_differ_in_their_escapes_restore_each_as_written`,
  `test_a_name_the_model_finds_as_written_restores_without_its_backslashes`,
  `test_a_word_of_a_name_found_as_written_restores_without_its_backslashes`,
  `test_a_later_case_does_not_change_the_bare_name_an_earlier_text_restores`,
  `test_a_later_spelling_does_not_take_the_placeholder_of_a_propagated_value`.
- The union: `test_a_text_added_at_the_end_changes_no_number`,
  `test_a_batch_without_such_backslashes_is_read_once`,
  `test_a_value_only_one_reading_finds_is_replaced_where_only_the_other_reads_it`,
  `test_a_name_of_another_type_in_each_form_keeps_its_words_replaced`,
  `test_an_allow_list_entry_written_with_backslashes_allows_the_value_written_so`.
- Property `test_reading_without_backslashes_loses_nothing_the_other_forms_replace_or_refuse`: every
  letter and digit of a batch that one reading replaces is replaced, and a value in a field
  nobody reads that its audit refuses is refused.
- Property `test_values_written_with_backslashes_give_the_output_of_the_values_written_plainly`.

`tests/test_audit.py`: `test_an_entity_written_with_backslashes_in_an_unread_field_is_reported`,
`test_an_entity_that_only_a_kept_backslash_bounds_is_reported`.

`tests/proxy/test_app_backslashes.py`, on both routes:
`test_a_value_with_backslashes_does_not_reach_the_upstream_and_is_restored_without_them` (pasted and
as a tool result), `test_a_value_with_backslashes_in_a_field_sent_as_it_is_rejects_the_request`.

**Mutation** (`tools/mutants.py`):
- `escapes`: the space, the `_` or the `-` left out of the marks; the backslash also removed before a `%`
  or an `&` that starts a sequence; `decodings` returns the decoded form only; the unescaped form only;
  its early return ignores the backslash;
- `engine`, `_analyze`: only the reading as it is; only the one without backslashes; the second reading
  with the allow list as it is, or with the keys as they are; `known` left empty, or holding every text;
- `engine`, `_Copies`: no entity as written; the occurrences get the entity as written; the entity
  without backslashes made whatever the second reading says; the surface of the second reading
  taken from its form, or kept where the text as written has another; one entity for a value written
  in two ways; variants lose their family;
  the type of the family not checked; `capitalised` copied as it is; a placeholder taken from the
  reading and not from the text; the span keeps the type of its reading;
- `engine`, `_unite`: the entities of the second reading not copied; copied before those of the first;
  every placeholder of the second reading kept; the union of detected values numbered at the end;
- `engine`, `_joined`: overlaps keep the first occurrence only; the longest only; the union keeps its
  backslashes; a placeholder gives the type;
- `engine`, `_search_again`: never runs; one pass; the decoded form only; not the text as written;
  literals searched too;
- `audit._forms` gives the text and its last form only.

## Acceptance checklist

- [ ] `leak_probe.py backslash-before-punctuation` gives 112 leaked of 120 on `main` and 0 on the
      branch, controls 0.
- [ ] No other candidate leaks more than on `main`; no evaluation report gets worse.
- [ ] No existing expectation changes.
- [ ] The differential fuzz of batches finds no value that `main` replaces or refuses and the branch
      sends.
- [ ] A batch without such a backslash gives the output of `main`.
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
- **An IP address after a card number** (`4111 1111 1111 1111 192.0.2.44` sends `.0.2.44`): the first
  version of this slice merged the two, and lost the address as an entity.
- **A value that propagation finds and a longer value cuts** (decision 4).

Also out: escapes of programming languages (`\x41`, `\u{41}`, `\N{…}`), a backslash before a character
that is not ASCII, one before an `&` that only looks like a reference (`Vidal\&Ortiz;`),
quoted-printable and base64 (backlog §16).
