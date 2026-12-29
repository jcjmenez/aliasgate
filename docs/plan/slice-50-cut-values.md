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
   the term `Quintanova`, give what they gave. Name linking already leaves these words as written.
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

- **One function joins, in both places.** `resolve.join_cut(spans, resolved, sent)` takes what was found,
  what is replaced, and a test of whether a span would be sent in part. The spans so cut, the replaced
  spans they overlap and one another become one span. Everything else stays as resolved: a value that
  loses but is covered by its winners changes nothing (`Ana María López` with the terms `Ana María` and
  `López`).
- **Detection joins last**, after the absorptions of slices 25, 37 and 38, the merges of slices 32 and
  43 and the resolution, which keep their types and their entities. So this slice only adds ranges to
  what they replace.
- **What stays an entity**: every member of a joined group, the values that were replaced on `main` and
  the ones that were cut, unless it holds text shaped like a placeholder (slice 44). They have no
  occurrence there, as in slice 37.
- **A placeholder in the text** (`LITERAL`) never gives its type to a joined value, and is part of its
  surface, as in a URL or an email.
- **The dictionary reports terms that cross.** It returned only the first of two terms that share a
  word (`Ana María`, `María López`), so nothing knew that the second was cut. A term inside another is
  still not reported.
- **Propagation searches while the texts are walked.** Each entity searches each text once, when both
  are known, and the occurrences of a text are chosen as before: detected values first, then the
  longest surfaces. When that leaves a match in part, the match and what cuts it become one value, an
  entity created at that point of the walk. So its number depends only on the texts up to there, and
  a text added at the end changes no number (append stability, architecture §4.3).
- **Room.** A value that grows with each text (`k1:k2:k3:…`, each pair a password of its own message)
  would give surfaces of quadratic size. The joined values of a text may hold eight times its length
  while the batch is walked; after that the text gets its final values at the end, numbered last. This
  is the one exception to append stability, and nothing is sent because of it.
- **A match that cuts an escape joins nothing**: it read the escape as characters (architecture §4.6).
- **Two readings (slice 48).** Each reading joins on its own, and `_unite` puts them together as before.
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

**Differential fuzz.** 16,000 batches of one to four texts, made of values that cross one another,
with escapes, labels, four dictionaries and a model that reports any of 16 phrases:

| | `main` | Prototype |
|---|---|---|
| Texts where only the other tree replaces a letter or a digit a reader sees | 4,403 | 0 |
| Batches where a text added at the end changes an entity | 0 | 0 |
| Batches whose own output the audit refuses | 0 | 2 |
| Fields sent as they are that only this tree refuses | 6 | 69 |

The six are words of a name (`Ruiz`) that were entities on `main` because the rest of the name was
sent and the word stood there on its own; inside a joined value it is a word of a full name, like any
other (architecture §4.3, step 2b). The two are a value that is a word only once its neighbour is
replaced and that the passes of slice 49 did not search for as written; `main` sent the neighbour.
The passes now search the text as written with its occurrences blanked too.

**Evaluation.** Rules only, and rules with the dictionaries: the same reports. With the ML layer, and
the dictionaries for the two name corpora, 16 of 2,040 examples change: two names that were sent are
replaced (`Mills, Ortiz and Everett (Q0323395D)`, where the CIF cut the model's span), and in 14 the
model's span holds a word before the value (`Server 192.0.2.85`, `Correo de Carbó y Aguirre S.Coop.`),
which goes with it. The leak rate in English goes from 0.0160 to 0.0140. Without decision 2, 20 more
examples changed (`Don`, `Doña`).

**Timing** (process time, `main` and prototype): 2,000 addresses in one text 0.77 and 0.79 s, written with
`%40` 2.46 and 3.01 s; 100 chat messages 0.03 s on both; 2,000 messages that each name a password of
one long chain 1.6 and 3.3 s, a list of 2,000 passwords before the messages that name them 1.8 and
2.7 s.

## External facts verified

None: no API or format of a third party is involved.

## Dependencies to add

None.

## Files

| File | Action |
|---|---|
| `src/aliasgate/resolve.py` | change: `join_cut` |
| `src/aliasgate/engine.py` | change: join in `_detect`; `_Propagation` in place of `_propagate_entities` |
| `src/aliasgate/detectors/dictionary.py` | change: terms that cross |
| `tools/leak_probe.py`, `.claude/skills/slice/SKILL.md` | change: two terms, the candidate |
| `tests/test_resolve.py`, `tests/test_engine.py`, `tests/detectors/test_dictionary.py`, `tests/test_factory.py` | change |
| `tests/proxy/test_app_cut_values.py` | create |
| `docs/architecture.md` | change: §3.2, §3.3, §4.3, §10 |
| `docs/usage.md`, `docs/threat-model.md` | change |
| `docs/plan/backlog.md`, `docs/plan/README.md`, `README.md`, `CHANGELOG.md` | change |

## Specification

### Resolution (`resolve.py`)

- `join_cut(spans, resolved, sent) -> tuple[list[Span], list[Span]]`. `resolved` is disjoint;
  `sent(span)` tells whether replacing `resolved` alone would send a part of the span. The cut spans
  are those of `spans` that are not in `resolved` and for which `sent` holds. Each group of cut and
  resolved spans that overlap, directly or through others, and that holds a cut one becomes one span:
  the first in resolution order of those that cover the group, or else the first of the group over
  its range and without its link; a `LITERAL` last. Returns the spans, sorted and disjoint, and the
  members of the groups whose range is not the group's. Does not depend on input order.

### Engine (`engine.py`)

- `_sends(text, replaced)`: whether a span holds, outside the replaced ranges, a letter or a digit of the
  decoded text; for a `PERSON` or an `ORG`, one in a word that is not a title or a particle, or a legal
  form or a connector (`names.TITLES`, `names.PARTICLES`, `orgs.LEGAL_FORMS`, `orgs.CONNECTORS`).
- `_detect`: `join_cut` on the merged spans and their resolution, last. The members it returns become
  entities without an occurrence, unless they overlap a literal.
- `_Propagation(mapping, texts, decoded, masked, min_length)`: `reach(index, detected)` after the walk of
  each text and its name words, `finish()` after the last. A match inside an occurrence changes
  nothing, one that overlaps none is an occurrence, any other settles the text again: detected
  values, then matches by surface length and order of the entity, then `join_cut`. A text is searched
  as written, decoded, and decoded with its detected values blanked. `finish` settles the texts that
  ran out of room and runs the passes of slices 39 and 49, which also search the blanked text as
  written.
- `_Reading.walked`: the occurrences of the detected spans, before propagation, which `_unite` needs
  apart now that a joined value may be created by the walk of a later text than its own.

### Dictionary (`detectors/dictionary.py`)

- After a match the search goes on from its second character, and a match that ends no later than the
  one before is skipped.

### Documentation

- Architecture §3.2 (the dictionary), §3.3 (the last step, and the closing paragraph that said a span
  that loses is discarded), §4.3 steps 1 and 3 and append stability, §10: a row.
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
  `Centralita 612 345 678` is `[PHONE_1]`. Renamed
  `test_a_dictionary_term_overlapping_a_phone_number_is_joined_with_it`.
- `tests/test_engine.py`, `test_an_email_that_only_a_lower_layer_cuts_gives_what_it_gave_before`: the
  model's `Vidal ana` and `ana@example.org` are one `[EMAIL_1]`. Renamed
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
  placeholder is part of the joined value instead of a `[LITERAL_1]` of its own, and still restores as
  written.

### New tests

`tests/test_resolve.py`

- `test_a_cut_span_and_the_one_that_cuts_it_become_one_span`,
  `test_a_joined_span_is_the_one_that_covers_the_group`,
  `test_a_joined_span_without_a_covering_one_takes_the_first_of_the_group_without_its_link`,
  `test_a_literal_never_gives_its_type_to_a_joined_span`,
  `test_a_span_that_is_not_sent_in_part_joins_nothing`, `test_a_chain_of_cut_spans_is_joined_whole`,
  `test_the_members_of_a_joined_group_are_returned_but_for_those_over_its_range`.
- Property `test_joining_cut_spans_covers_every_span_and_keeps_the_rest_as_resolved`, which also shuffles
  the input.

`tests/detectors/test_dictionary.py`: `test_terms_that_cross_are_all_reported`,
`test_a_term_inside_another_is_not_reported`, `test_terms_that_cross_are_found_in_linear_time`.

`tests/test_engine.py`

- `test_a_value_that_another_cuts_is_replaced_whole_and_restored` (one case per form of the probe and
  the ML forms of the goal), `test_what_cuts_a_value_stays_an_entity`,
  `test_a_cut_value_stays_an_entity`, `test_a_part_that_holds_a_placeholder_is_no_entity`.
- `test_a_rest_that_names_nobody_is_no_cut` (titles, particles, legal forms, connectors, escaped),
  `test_a_rest_that_is_part_of_a_word_or_an_initial_is_a_cut`,
  `test_two_terms_that_cover_a_longer_name_keep_their_placeholders`.
- `test_a_known_value_that_another_cuts_is_replaced_whole` (before and after, in the text before the one
  that names it, escaped, in a label), `test_two_known_values_that_cross_are_one`,
  `test_a_known_value_that_holds_a_detected_one_is_replaced_whole`,
  `test_a_match_that_cuts_an_escape_joins_nothing`.
- `test_a_joined_value_keeps_its_number_when_a_text_is_added`,
  `test_a_text_out_of_room_still_gets_its_joined_values`,
  `test_a_joined_value_of_a_later_text_in_a_batch_with_backslashes`,
  `test_a_value_bounded_only_by_a_replaced_one_and_a_soft_hyphen_is_replaced`.
- Properties: `test_no_part_of_a_detected_value_is_sent`, `test_no_part_of_a_known_value_is_sent`,
  `test_appending_texts_keeps_every_entity_with_values_that_cross`.
- `test_values_that_cross_take_no_quadratic_time`.

`tests/proxy/test_app_cut_values.py`, both routes: each form of the probe pasted and as a tool result does
not reach the upstream and is restored; the cut and the cutting value alone in a field sent as it is
reject the request; `ml`-marked, a name that a term cuts does not reach the upstream.

**Mutation** (`tools/mutants.py`):

- `resolve`: the cut spans not joined; the cut spans joined without the resolved ones; the covering
  span not preferred; the literal not last; the link kept; the parts not returned; the parts with
  the group's own range returned.
- `engine`, `_sends`: always false; the names that name nobody not looked at; looked at for every type;
  the text as written instead of decoded.
- `engine`, `_detect`: the parts not kept; the parts that hold a literal kept.
- `engine`, `_Propagation`: only the texts from the entity's own on searched; the decoded text not
  searched unblanked; a match inside an occurrence settles nothing but one over it neither; the match
  that cuts an escape joined; no room; room without the settling at the end; the joined value not an
  entity of the walk; the passes over the unblanked text.
- `dictionary`: the search goes on after the match; a term inside another reported.

## Acceptance checklist

- [ ] `leak_probe.py value-cut-by-another` gives 48 leaked of 48 on `main` and 0 on the branch, controls 0,
      and every other candidate the counts of `main`.
- [ ] Only the six expectations above change.
- [ ] The evaluation reports without ML are those of `main`; with ML no leak rate gets worse.
- [ ] A differential fuzz of batches finds no letter or digit that `main` replaces and the branch sends.
- [ ] A text added at the end changes no entity of the others.
- [ ] The adversarial inputs take at most about twice the time of `main`.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, threat model, usage, backlog, plan README, README and CHANGELOG are updated in the same
      pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- A known value that runs into a longer word of the value next to it (`Zq7v:Px3L_x@example.org`,
  decision 5).
- A value that only the last search over both readings of a batch with backslashes finds, and that
  another cuts there.
- Folding the absorptions of slices 37 and 38 into `join_cut`: they give other types and keep other
  entities.
- Tables and HTML's marks (backlog §9).
