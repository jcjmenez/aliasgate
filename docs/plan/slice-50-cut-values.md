# Slice 50: a value that another one cuts

## Goal

Two detected values can share a part of a text. One of them wins the overlap (architecture §3.3), the
other is dropped whole, and the part of it that the winner does not cover is sent. With `Quintanova`
in the dictionary, `Quintanova Ruiz`, a person for the ML layer, is sent as `[ORG_1] Ruiz`;
`master_key: 4B Calle Mayor, Madrid` sends all of the address but `4B`; `Lote 4111 1111 1111 1111`,
with the term `Lote 4111`, sends twelve digits of the card. Propagation does the same: a match of a
known value that overlaps a replaced range is skipped, so with the password `Zq7v:Px3L` in one
message, `Zq7v:Px3L.x@example.org` in another is sent as `Zq7v:[EMAIL_1]` (backlog §9, "A longer value
that a term or a secret cuts" and "A propagated value that a longer one cuts").

Slices 32, 37, 38 and 43 closed this for pairs of types. After this slice it holds for every
detector and for propagation: no letter or digit of a value that was found is sent because another
value overlaps it. The new probe candidate `value-cut-by-another` sent the value in 48 of 48 requests
on `main`, and in none after it.

## Depends on

Slice 49 (merged). No open pull request.

## Decisions taken with the maintainer before implementation (2026-12-27 and 2026-12-29)

On 2026-12-27 the maintainer chose this item, both parts of it, over a release of slices 46 to 49. On
2026-12-29, with the numbers of the prototype:

1. **The whole is one value.** The values that overlap and would leave a rest become one value over
   the range of them all. What was found inside it stays an entity, so `Quintanova` alone is still
   replaced wherever else it is written. Rejected: the rest as an entity of its own
   (`[ORG_1] [PERSON_1]`), which makes entities of pieces (`Server`, `1111 1111 1111`) that
   propagation then replaces all over the request and the audit refuses requests for.
2. **A rest that names nobody is no cut.** A title or a particle of a person, a legal form or a
   connector of an organisation, whole words: `Don Ruiz` with the term `Ruiz`, and `Quintanova S.L.` with
   the term `Quintanova`, give what they gave. These words are in the lists that name linking uses.
3. **Its type is that of the value that covers it whole**, and when none does, that of the first in the
   order of the layers, as in slices 37 and 48: `Quintanova Ruiz` is a `PERSON`, `Lote 4111 1111 1111
   1111` a `PROJECT`. Rejected: always the highest layer, which makes a person an `ORG` and an address
   a `SECRET`. The cost: when the ML layer is wrong its type wins too (`Server 192.0.2.85`, an `ORG`
   for the model).
4. **The expectations of six tests change** ("Changed by this slice"), a placeholder the user wrote
   next to a phone number included. Rejected: never joining such a placeholder, which would keep
   sending the phone number of `[EMAIL_1] (415) 555-2671`.
5. **`Zq7v:Px3L_x@example.org` stays in the backlog.** Followed by `_x` the password is no whole word, so
   propagation does not match it at all: a matter of word boundaries (slice 49), not of a cut.
   Rejected: a search without boundaries for secrets only.

## Decisions made while writing this spec

These follow from the decisions above or from the existing contracts. They are binding.

- **The algorithm of `main` does not change.** Its result is finished first, whatever the batch. A batch
  with a cut value is then read again with the cut values joined, and the results are united, as slice
  48 does with the reading without backslashes. So every range that `main` replaces is replaced and every entity it searches for is one,
  by construction. This is the third version; what the first two sent is in "Found by the security
  reviews".
- **A batch in which nothing is cut is processed as before**: same output, and the cost of looking for
  matches in the texts that hold every word of a value and leave one. One with a cut value costs a second pass of name
  linking and propagation, not of the detectors.
- **What is cut.** `resolve.join_cut(spans, resolved, sent)` takes what was found, what is replaced, and a
  test of whether a span would be sent in part. The spans so cut, the replaced spans they overlap and
  one another become one span. A value that loses but is covered by its winners changes nothing
  (`Ana María López` with the terms `Ana María` and `López`).
- **A letter of a value is one that a reader sees.** The characters of an escape are none: `32;` is no
  part of a value in `Lote&#32;Gil`.
- **What stays an entity**: every member of a joined group, unless it overlaps text shaped like a
  placeholder (slice 44). They have no occurrence there, as in slice 37.
- **A placeholder in the text** (`LITERAL`) never gives its type to a joined value, and is part of its
  surface, as in a URL or an email.
- **Name words.** A joined name that a detector gave whole is linked like any other, and shares its number
  with a name inside it. One built from two values that cross gives no words, nor does one around a
  placeholder.
- **The dictionary reports terms that cross apart.** `detect` returns only the first of two terms that
  share a word (`Ana María`, `María López`), so nothing knew that the second was cut. A new optional
  method, `detect_crossing`, gives the second, so that `detect` and all that depends on it stay as they
  are. A term inside another is in neither.
- **Known values are joined last**, on the final occurrences: each match of an entity that would be sent
  in part, with the occurrences it overlaps, by the rule of `_unite`. One entity per final range, so a
  chain of values that cross takes no quadratic room.
- **Numbers.** A joined value belongs to the last text that gives one of its parts, and entities are
  numbered in the order of their texts. A text added at the end changes a number only when a value of
  it crosses one of an earlier text, which changes that text anyway, or is itself the joined value
  (`password: "k1:k2:k3"` after `k1:k2:k3` was joined from two others), which then belongs to that text.
  In a batch with backslashes, the values that slice 48 numbers last move to their own texts once
  something is joined.
- **The value that cuts keeps its number**, so the joined one often starts at 2 (`Lote 4111 1111 1111 1111`
  gives `[PROJECT_2]`).
- **A match that cuts an escape joins nothing**: it read the escape as characters (architecture §4.6).
- **Backslashes (slice 48).** The reading without them has a second one too when something is cut in it,
  so a batch has at most four, and the last search of `main` runs before the joined ones are added.
- **No text in errors or logs.** Nothing new raises or logs.

## Found while specifying (2026-12-29, synthetic data, branch `proto-50`)

**Leak probe.** `value-cut-by-another`, six forms in eight places: 48 of 48 on `main`, 0 on the
prototype; 0 of 40 controls on both. The probe's dictionary gains two terms that cross other values,
`Lote 4111` and `López Vidal Asesores`. The other 30 candidates give the counts of `main`.

| Form | Sent by `main` |
|---|---|
| `Lote 4111 1111 1111 1111`, term `Lote 4111` | `1111 1111 1111` |
| `Ana María López Vidal Asesores`, terms `Ana María López` and `López Vidal Asesores` | `Vidal Asesores` |
| `4111 1111 1111 1111 192.0.2.44` | `.0.2.44` |
| `[EMAIL_1] (415) 555-2671` | the phone number |
| `Zq7v:Px3L.x@example.org`, the password known from another line | `Zq7v:` |
| `x@example.org.Zq7v:Px3L`, the same | `:Px3L` |

The third and fourth are items of backlog §9 found with slice 48; the rule closes them too.

**Differential fuzz.** 30,000 batches of one to four texts, made of values that cross one another,
with escapes, labels, four dictionaries and a model that reports any of 16 phrases, on `main` and on
the final code:

| | `main` | Slice 50 |
|---|---|---|
| Texts where only this tree replaces a character | 0 | 7,851 |
| Batches where a text added at the end changes an entity | 0 | 0 |
| Batches whose own output the audit refuses | 1 | 15 |
| Fields sent as they are that only this tree refuses | 0 | 113 |

The batches that only this tree refuses hold a text shaped like a placeholder inside a name that
the model finds (`[PERSON_1] Ruiz`), and in another text a value that the gateway replaces by that very
placeholder, followed by the same word. The joined value is then found in the gateway's own output. It
fails closed, and `main` sent the word. 18,000 batches of the general fuzz of slice 49 differ in five
texts, where a URL password goes with its host.

**Evaluation.** Rules only, and rules with the dictionaries: the same reports. With the ML layer, and
the dictionaries for the two name corpora, 16 of 2,040 examples change: two names that were sent are
replaced (`Mills, Ortiz and Everett (Q0323395D)`, where the CIF cut the model's span), and in 14 the
model's span holds a word before the value (`Server 192.0.2.85`, `Correo de Carbó y Aguirre S.Coop.`),
which goes with it. The leak rate in English goes from 0.0160 to 0.0140. Without decision 2, 20 more
examples changed (`Don`, `Doña`).

**Timing** (process time, `main` and 70f9015, whose later fixes only save work): 2,000 addresses in one text 0.66 and 0.74 s, written
with `%40` 2.15 and 2.36 s; 100 chat messages 0.02 s on both, and 0.03 and 0.07 s with a cut name in
each; 2,000 messages that each name a password of one long chain 1.42 and 1.70 s; 2,000 addresses that
each cut one password 0.93 and 1.52 s, in a text with an escape 2.82 and 5.57 s; 1,000 cut names in one
text 0.03 and 0.61 s, since `main` replaced none of them.

## Found by the security reviews (2026-12-29, synthetic data)

**First version.** It (c9c4dbe) joined values inside detection, before names were linked and values
propagated, and had the dictionary report crossing terms in `detect`. Its suite, a fuzz of 16,000
batches and the stress of its properties at 2,000 examples passed. The review found four blockers by
reading, each reproduced on both trees: `main` replaced or refused the value, and the branch sent it.

| Case | Input | Sent by c9c4dbe |
|---|---|---|
| an allow-listed crossing term hid the term inside it | `Hotel Quintanova Vidal`, terms `Hotel Quintanova`, `Quintanova Vidal` (allow-listed) and `Vidal` | `Vidal` |
| a joined range blanked a part of a value that a `_` joins to another | passwords `k1:k2`, `k2:k3`, `k3:k4!` and `k9z`, then `k1:k2:k3:k4!_k9z` | `k4!` |
| a value joined by propagation, detected later as a person, linked no words | `Marta Vidal Ruiz` in a label, then as a person, then `Ruiz` | `Ruiz` |
| three kinds of value were no entity any more | `López Vidal` inside a crossing term, `Don Quintanova` covered by one, an address that one cuts, each in a field sent as it is | the value (`main` refused) |

All are tests now. The review also asked for properties that
do not use the function they check, and that see the dictionary, an allow list, name linking and an
unread field: the two properties on parts of values have an oracle of their own, and
`test_joining_values_loses_nothing_that_is_replaced_or_refused_without_it` compares with the same engine
without this slice. Of its other findings, one is in the backlog (`12345678Z_Zq7v:Px3L.x@example.org`,
sent by `main` too).

**Second version** (fbe1aa8). It left the algorithm of `main` alone, but in a batch with backslashes it added
the joined readings before the last search of `main`. One blocker: with the passwords `Asesores:k4\!` and
`user\_id` and the terms `Ana María López` and `López Vidal Asesores`,
`Ana María López Vidal Asesores:k4!_user\_id` sent `k4!`, which only that search finds. Three concerns,
fixed too: every known value that shares a word with a text had its pattern compiled for every text
(45 s for 1,000 texts of the form `ref password: "ref:k0001"`, 0.4 s on `main`); `Ana Vidal 4, Madrid`, a
person and an address that cross, made `Madrid` a word of the person, and a tool with a field `madrid`
was refused; and the property that compares with the engine without this slice drew no backslashes. The
fourth is the exception to append stability above. The evaluation showed one more: a joined
organisation did not share its number with the name inside it.

**Third version** (70f9015). It finishes the result of `main` first. No value was sent. One blocker, a crash
that the stress found too: a value that the union of slice 48 builds with a later text was looked up
before that text was added, so a batch with one, and a cut value in another text, was refused. Two
concerns, fixed: `Alice Johnson` could get the number of `Alice Quintanova` through the word they share,
and patterns were still compiled again for each text that holds every word of many values.

The verifier's stress at 20,000 examples found a crash in the first version: two spans that cross inside
an escape (`&#` and `#32;` in `Lote&#32;`) gave a value that decodes to a space. No detector of the
gateway reports such spans, and the request would have been refused.

## External facts verified

None: no API or format of a third party is involved.

## Decisions made while implementing

None changes a decision taken with the maintainer. The design changed twice after the security reviews
(above), and this file says what the final version does.

- **Mutation check.** 102 mutants, 87 of them in `engine.py`. The first run killed 67, and no survivor was a
  wrong line of code: 23 were gaps in the tests, six of which would have sent a part of a value. The
  tests above kill 22 of them. The last one changes the order of the mapping between entity types,
  which no output shows. Of the other twelve, eight change only the time or nothing, and four have no
  input that tells them apart: which reading gives the spelling of a capitalised word, which known
  member of a family gives its number (two), and whether a placeholder that only a reading without
  backslashes finds must miss the occurrences of all the other readings or of one.

## Dependencies to add

None.

## Files

| File | Action |
|---|---|
| `src/aliasgate/resolve.py` | change: `join_cut` |
| `src/aliasgate/engine.py` | change: the second reading, its union, the last join |
| `src/aliasgate/types.py`, `src/aliasgate/detectors/dictionary.py` | change: terms that cross |
| `tools/leak_probe.py`, `.claude/skills/slice/SKILL.md` | change: two terms, the candidate |
| `tests/test_resolve.py`, `tests/test_engine.py`, `tests/detectors/test_dictionary.py`, `tests/test_factory.py` | change |
| `tests/proxy/test_app_cut_values.py` | create |
| `docs/architecture.md` | change: §3.1, §3.3, §4.3, §4.8 (new), §10 |
| `docs/usage.md`, `docs/threat-model.md` | change |
| `docs/plan/backlog.md`, `docs/plan/README.md`, `README.md`, `CHANGELOG.md` | change |

## Specification

### Detectors (`types.py`, `detectors/dictionary.py`)

- `CrossingDetector(Detector, Protocol)`: `detect_crossing(text) -> list[Span]`, the values that start
  inside one that `detect` gives and end after it. A failure is a `DetectionError`, as in `detect`.
- `DictionaryDetector.detect_crossing`: at each position inside a match of `detect`, the longest term that
  ends after it. `detect` does not change.

### Resolution (`resolve.py`)

- `join_cut(spans, resolved, sent) -> tuple[list[Span], list[Span]]`. `resolved` is disjoint;
  `sent(span)` tells whether replacing `resolved` alone would send a part of the span. The cut spans
  are those of `spans` that are not in `resolved` and for which `sent` holds. Each group of cut and
  resolved spans that overlap, directly or through others, and that holds a cut one becomes one span:
  the first in resolution order of those that cover the group, or else the first of the group over
  its range and without its link; a `LITERAL` last. Returns the spans, sorted and disjoint, and the
  members of the groups whose range is not the group's. Does not depend on input order.

### Engine (`engine.py`)

- `_sends(text, decoded, replaced)`: whether a span holds, outside the replaced ranges, a letter or a digit
  of the decoded text; for a `PERSON` or an `ORG`, one in a word that is not a title or a particle, or a
  legal form or a connector (`names.TITLES`, `names.PARTICLES`, `orgs.LEGAL_FORMS`, `orgs.CONNECTORS`).
- `_detect` gives a `_Detection`: the `_Detected` of `main`, and the same with the cut values joined, or None.
  The members of the groups become entities without an occurrence, unless they overlap a literal.
  `_Detected.built` are the joined values that no detector gave, which name linking skips.
- `_read` is steps 2 and 3 of `main`, on what step 1 gave. `_analyze` finishes the result of `main` first. When
  a text has joined values, it reads the batch again with them, and the batch without backslashes
  likewise, and unites those readings with the result.
- `_unite(texts, forms, written, plain, *, linked=False) -> _Reading` takes any number of readings of each
  kind. `_Reading.created` gives, for each text, the entities that come from it.
- `_join_all`: the occurrences given for each text, joined with `_joined`, and the text that each value so
  built comes from.
- `_join_known`: the matches of entities that would be sent in part, joined with the occurrences. Searches
  for an entity only in the texts that hold all its words (`_words`) and leave one.
- `_search_again(..., joined=True)`: after a join, also the texts where a `_` stands beside an occurrence, in
  at most `_UNDERSCORE_PASSES` passes.
- `_in_order`: the mapping numbered in the order of `created`.

### Documentation

- Architecture §3.1 (`CrossingDetector`), §3.3 (joined values), §4.3 (steps 1 and 3, append stability),
  §4.8 (new), §10: a row.
- Threat model: residual risk 1 (what is closed, and `Zq7v:Px3L_x@example.org`), risk 7 (numbers).
- Usage §5: a term inside a longer value.
- Backlog §9: the two items are marked as cut into slice 50, the IP address and the phone number are
  closed, and decision 5 is added.
- `CHANGELOG.md`: `### Fixed` and `### Changed`.

## Tests

Synthetic values only. Secret-shaped values are assembled at run time.

### Changed by this slice

Approved by the maintainer (decision 4). The first four pinned a value sent in part:

- `tests/test_engine.py`, `test_a_term_with_digits_that_cuts_a_card_or_a_phone_number_still_wins` (two
  cases): `Lote 4111 1111 1111 1111` and `Lote 612 345 678` are one value. Renamed
  `test_a_term_with_digits_that_cuts_a_card_or_a_phone_number_is_joined_with_it`.
- `tests/test_engine.py`, `test_a_dictionary_term_overlapping_a_phone_number_is_resolved_as_before`:
  `Centralita 612 345 678` is one value, `[PHONE_2]`. Renamed
  `test_a_dictionary_term_overlapping_a_phone_number_is_joined_with_it`.
- `tests/test_engine.py`, `test_an_email_that_only_a_lower_layer_cuts_gives_what_it_gave_before`: the
  model's `Vidal ana` and `ana@example.org` are one value, `[EMAIL_2]`. Renamed
  `test_an_email_and_a_name_of_the_ml_layer_that_cross_are_one_value`.
- `tests/test_factory.py`, `test_dictionary_and_rules_beat_ml_on_overlapping_spans`: the model's
  `Globex S.L. Madrid` is `[ADDRESS_1]`, with the term `Globex S.L.` in it. Renamed
  `test_a_dictionary_term_inside_a_longer_ml_span_goes_with_it`.

The last two were replaced in full and are now one value, which only the reading without backslashes
finds:

- `tests/test_engine.py`,
  `test_a_number_read_without_a_backslash_does_not_take_a_phone_number_into_a_term`: in
  `Lote 1\-(415) 555-2671` the phone number read with a country code crosses the term. Renamed
  `test_a_number_read_without_a_backslash_is_joined_with_the_term_it_crosses`.
- `tests/test_engine.py`, `test_a_phone_number_after_a_placeholder_is_still_replaced` (two cases): the
  placeholder is part of the joined value instead of a `[LITERAL_1]` of its own. Written with
  backslashes it restores without them, as the value it is a part of does (slice 48).

One more keeps its assertions and gains two, with no expectation changed:

- `tests/test_engine.py`, `test_reading_without_backslashes_loses_nothing_the_other_forms_replace_or_refuse`:
  its reference, the batch read once, is now taken without this slice, as it was. Two new assertions
  compare with the batch read once and its values joined, counting the letters and digits that a
  reader sees: read once, two values may be joined over an encoded backslash (`&#92;`) that parts them
  when the batch is read twice.

### New tests

`tests/test_resolve.py`

- `test_a_cut_span_that_covers_the_one_that_cuts_it_takes_its_place`,
  `test_the_first_in_resolution_order_of_the_spans_that_cover_the_group_is_the_joined_one`,
  `test_a_joined_span_that_no_span_covers_is_the_first_of_the_group_without_its_link`,
  `test_a_literal_never_gives_its_type_to_a_joined_span`,
  `test_a_span_that_is_not_sent_in_part_joins_nothing`,
  `test_a_chain_of_cut_spans_is_joined_whole_and_its_neighbours_stay`.
- Property `test_joining_cut_spans_covers_every_span_and_keeps_the_rest_as_resolved`, which also shuffles
  the input.

`tests/detectors/test_dictionary.py`: `test_terms_that_cross_are_reported_apart`,
`test_a_term_that_crosses_itself_is_reported_each_time`, `test_a_term_inside_another_crosses_nothing`,
`test_terms_that_cross_are_found_in_linear_time`.

`tests/test_engine.py`

- `test_a_value_that_another_cuts_is_replaced_whole_and_restored` (the detected forms of the probe and
  the ML forms of the goal, with and without propagation), `test_the_values_joined_into_one_stay_entities`,
  `test_a_part_that_overlaps_a_placeholder_is_no_entity`,
  `test_a_name_joined_with_a_placeholder_gives_no_name_words`,
  `test_the_words_of_a_cut_name_are_linked_to_it`,
  `test_a_cut_name_shares_its_number_with_the_name_inside_it`,
  `test_a_detector_that_fails_on_the_values_that_cross_fails_the_batch`.
- `test_a_rest_that_names_nobody_is_no_cut` (titles, particles, legal forms, connectors, escaped),
  `test_a_rest_that_may_name_somebody_is_a_cut`,
  `test_a_title_that_a_value_cuts_inside_a_word_is_a_cut`,
  `test_the_characters_of_an_escape_are_no_letters_of_a_value`,
  `test_two_values_that_cover_a_longer_one_keep_their_placeholders`.
- `test_a_known_value_that_another_cuts_is_replaced_whole` (its end, its start, escaped, with the text that
  names it before and after), `test_two_known_values_that_cross_are_one`,
  `test_a_known_value_that_holds_a_detected_one_is_replaced_whole`,
  `test_a_known_value_that_detected_ones_cover_keeps_their_placeholders`,
  `test_a_match_that_cuts_an_escape_joins_nothing`,
  `test_a_known_value_is_joined_whatever_case_its_words_have`,
  `test_a_common_word_in_lower_case_joins_nothing`,
  `test_a_common_word_in_lower_case_stays_in_a_text_with_an_escape`,
  `test_a_value_that_an_underscore_joins_to_a_joined_one_is_replaced`.
- `test_a_joined_value_keeps_its_number_when_a_text_is_added`,
  `test_a_joined_value_is_numbered_with_the_last_text_it_needs`,
  `test_the_families_of_names_keep_their_letters_when_a_joined_value_is_numbered`,
  `test_a_chain_of_values_that_cross_is_replaced_whole_in_little_room`,
  `test_a_value_joined_by_a_later_text_is_replaced_in_a_batch_with_backslashes`.
- What the reviews found: `test_an_allow_listed_term_that_crosses_another_hides_no_term_inside_it`,
  `test_a_joined_value_hides_no_value_that_an_underscore_joins_to_another`,
  `test_a_name_that_was_first_a_joined_value_is_still_linked`,
  `test_a_value_that_a_crossing_term_covers_stays_an_entity`,
  `test_a_joined_value_hides_no_value_of_the_last_search_of_a_batch_with_backslashes`,
  `test_the_words_of_a_value_that_no_detector_gave_name_nobody`,
  `test_values_that_share_words_with_a_text_are_compiled_once`,
  `test_a_value_built_with_a_later_text_is_replaced_when_another_text_has_a_cut_value`,
  `test_a_cut_name_gives_its_number_to_no_other_person`.
- What the mutation check asked for: `test_of_two_terms_that_cross_the_allow_listed_one_is_none`,
  `test_terms_that_cross_only_in_the_decoded_text_are_joined`,
  `test_three_terms_that_cross_in_a_row_are_one_value`,
  `test_a_crossing_term_that_cuts_an_escape_joins_nothing`,
  `test_a_known_value_that_misses_one_letter_is_joined`,
  `test_the_last_search_goes_on_with_a_long_chain_of_values`,
  `test_the_last_search_finds_a_value_glued_to_a_joined_one`,
  `test_a_short_value_joins_nothing_where_it_is_only_written_again`,
  `test_a_known_value_whose_letters_are_all_replaced_joins_nothing`,
  `test_a_letter_of_an_escape_that_a_value_does_not_hold_whole_is_none_of_its_own`,
  `test_the_numbers_merged_into_one_give_no_entity_when_it_is_joined`,
  `test_a_common_word_of_a_name_stays_capitalised_when_the_entities_are_numbered_again`,
  `test_a_batch_in_which_nothing_is_cut_keeps_its_numbers`,
  `test_a_value_that_a_union_builds_is_numbered_with_its_text`,
  `test_a_joined_value_does_not_wait_for_values_beside_it`.
- Properties: `test_no_part_of_a_detected_value_is_sent`, `test_no_part_of_a_known_value_is_sent`,
  `test_joining_values_loses_nothing_that_is_replaced_or_refused_without_it`,
  `test_appending_texts_keeps_every_entity_with_values_that_cross`.
- `test_values_that_cross_take_little_time`.

`tests/proxy/test_app_cut_values.py`, both routes:
`test_no_part_of_a_value_that_another_cuts_reaches_the_upstream` (each form of the probe, pasted and as a
tool result, restored in the answer),
`test_a_value_joined_into_another_in_a_field_sent_as_it_is_rejects_the_request`; `ml`-marked,
`test_with_the_ml_layer_no_part_of_a_name_or_an_address_that_another_value_cuts_is_sent`.

**Mutation** (`tools/mutants.py`):

- `resolve`: the cut spans not joined; joined without the resolved ones; the covering span not
  preferred; the literal not last; the link kept; the parts not returned; the parts with the group's
  own range returned; the resolved spans returned unsorted.
- `dictionary`: a term inside another reported as crossing; the search for crossing terms from the end
  of the match; only the first crossing term of a match.
- `engine`, `_sends` and `_names_nobody`: always false; the words that name nobody not looked at; looked at
  for every type; the characters of an escape counted; the punctuation around a title kept.
- `engine`, detection: the crossing spans left out; not filtered by the allow list; those that cut an
  escape kept; the parts not kept; the parts that overlap a literal kept; a name with a placeholder
  recorded for name linking.
- `engine`, readings: no second reading; the second in place of the first; the texts without a cut read
  without their detections; the last search of `main` after the union with the joined readings; no last
  search; the last search without the texts beside a `_`; the built values linked; a joined name with a
  number of its own; the first reading linked too; a value that comes later not skipped.
- `engine`, `_join_known`: not called; a lower-case match of a capitalised entity joined; a match that cuts
  an escape joined; only the text as written searched; the words compared with their case; the words of
  a value not all needed; the words left taken as all of them; the patterns not kept.
- `engine`, numbers: `_in_order` not called; the text of a joined value without its parts; the last instead
  of the first of two texts; the families not kept.

## Acceptance checklist

- [ ] `leak_probe.py value-cut-by-another` gives 48 leaked of 48 on `main` and 0 on the branch, controls 0,
      and every other candidate the counts of `main`.
- [ ] Only the six expectations above change.
- [ ] The evaluation reports without ML are those of `main`; with ML no leak rate gets worse.
- [ ] A differential fuzz of batches finds nothing that `main` replaces or refuses and the branch sends.
- [ ] A text added at the end changes no entity of the others, but for the exceptions of architecture
      §4.8.
- [ ] The adversarial inputs take at most about twice the time of `main`.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, threat model, usage, backlog, plan README, README and CHANGELOG are updated in the same
      pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- A known value that runs into a longer word of the value next to it (`Zq7v:Px3L_x@example.org`,
  decision 5).
- A known value that is a whole word only once its neighbour is replaced, and that another value cuts
  (`12345678Z_Zq7v:Px3L.x@example.org`), or two such values that cross.
- Folding the absorptions of slices 37 and 38 into `join_cut`: they give other types and keep other
  entities.
- Tables and HTML's marks (backlog §9).
