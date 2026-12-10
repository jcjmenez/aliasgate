# Slice 39: a value glued to an occurrence that only propagation finds

## Goal

The engine replaces a value that, read decoded, is glued to an occurrence that only propagation
finds, so the output and its decoded form hold no detected value in either case.

Name linking and propagation search the decoded form of a text with its detected values blanked
out, so that a value glued to one of them once decoded is found too (slice 29, architecture §4.6).
The blanking uses the detected values only, never the occurrences propagation adds. A propagated
occurrence ends at a word boundary of the text as written that the decoded form does not have
(`bob%41lice`: a boundary between `b` and `%`, none between `b` and `A`), and once it is replaced
the value glued after it is readable: `bob%41lice%40Alice%40Bob`, with `Alice` and `Bob`
detected, gives `[PERSON_2]%41lice%40[PERSON_1]%40[PERSON_2]`, whose decoded form reads
`[PERSON_2]Alice`. Found by Hypothesis in
`test_no_detected_surface_remains_in_the_output_or_its_fully_decoded_form` while implementing
slice 38 (2026-12-09), the same on `main` (backlog §16).

After this slice propagation searches the decoded form of such a text again, with every
occurrence found so far blanked out, until a pass finds nothing new.

## Depends on

Slice 38 (merged). No open pull request touches `engine.py`.

## Decisions taken with the maintainer before implementation (2026-12-10)

1. **A fixed point, not one more pass.** Propagation repeats its search of the decoded form, with
   every occurrence blanked out, until a pass adds none. One extra pass was rejected because it
   misses a longer chain; widening a propagated occurrence to the end of its decoded word was
   rejected because it would replace text that is no value.
2. **Name linking is in scope if it has the same gap.** It has not, as such: `find_words` only
   creates entities, and their occurrences are found by propagation, so the fixed point covers
   the variants it creates (see "Found while specifying").
3. **A leak-probe candidate**, `glued-to-a-propagated-value`, is added in this pull request, so
   the reproduction stays runnable.

## Decisions made while writing this spec

- Only texts that hold escapes or encodings run the extra passes; a text without them has one
  form, every match of it is found in the first pass, and it costs what it did before.
- The passes search with the same patterns, in the same order (longest surface first), with the
  same claim rule (`_Occupied`): an occurrence found by a later pass never overlaps an earlier
  one, so the earlier output can only gain placeholders, never lose or move one.
- Termination: every pass that does not stop claims at least one new range, disjoint from every
  claimed range of the text, so a text of length n stops after at most n + 1 passes.
- A value that stays glued on both sides once its neighbour is blanked (`bob%41lice%42ob` gives
  `[PERSON_2]%41lice%42ob`, decoded `[PERSON_2]AliceBob`) is still no occurrence: it has no word
  boundary at its end in either form, as `xAlice` has none today. The property of the goal does not
  find it either, since its pattern needs the same boundaries.

## Found while specifying (prototype of 2026-12-10, branch `proto-39`, synthetic data)

- The engine, `_engine()` of `tests/test_engine.py` (`Alice`, `Bob`, `ACME`): a value glued after a
  detected occurrence was already found (`Bob%41lice Alice` gives `[PERSON_1][PERSON_2]
  [PERSON_2]`); after a propagated one, it was not (`alice%42ob Bob Alice` gave
  `[PERSON_2]%42ob [PERSON_1] [PERSON_2]`, decoded `[PERSON_2]Bob …`), with percent escapes and
  character references alike. The prototype replaces both.
- **Through the gateway nothing was sent.** The leak probe's new candidate, `López` glued through
  an escape to `Quintanova` with the term `Ana María López, de Quintanova.` after it (percent
  escape, character reference, JSON escape, lower-case `lópez`), in the eight places of the probe:
  on `main` 0 of 32 requests leak and **32 of 32 are rejected**, because the leak audit reads the
  decoded `Quintanova` and fails closed (`leak_audit_failed`); on the prototype 0 of 32 leak and
  none is rejected. Controls (`López %51uintanova`): 0 of 8 on both. So the slice repairs the
  engine's guarantee and turns needless rejections into forwarded requests; the audit was the
  last line and held.
- Name linking: `López` alone becomes a variant of `Ana María López` in step 2b and is replaced by
  propagation; with the fixed point its glued neighbour is replaced too. No change to `find_words`
  is needed.
- The full suite passes on the prototype (6,516 tests, no expectation changed). The target property
  passes 2,000 examples, and the example kept in `.hypothesis` passes.
- Worst-case timing (prototype, then `main`), one text with `Alice Bob` and 33 to 60 kB of glued
  chains or escapes: 0.02-0.06 s against 0.02-0.03 s.

## Decisions made while implementing

Taken with the maintainer on 2026-12-10, after the tests as first specified were written:

1. **Round trip.** The spec asked the three glued forms to restore as written. A propagated
   occurrence restores as its entity's surface (`alice` as `Alice`), as every propagated one does
   since slice 05; the exact round trip is a property without propagation only. With the fix,
   `alice%42ob Bob Alice` restores as `AliceBob Bob Alice`. The test now expects that.
2. **No chain test.** The spec asked for a text needing several productive passes. A search of
   200,000 random texts over `Alice`, `Bob`, `ACME`, their lower-case forms, their tails and three
   escapes never needed more than one: a value a pass finds needs a boundary on both sides in the
   blanked decoded form, so nothing can be glued after it waiting for the next pass. The fixed point
   stays (decision 1 before implementation); the chain test is replaced by one that pins the
   blankings, the last of which finds nothing new.

- **Mutation (on 6b66cf2): 8 of 8 killed.** Six fail a test: no loop, the loop searching the form
  blanked with the detected values only, one extra pass, extra passes only on texts without a
  decoded form, `>=` for `==` in the stop test, blanking nothing. Two loop forever and are killed
  by the tool's timeout only: claiming through a fresh `_Occupied`, and a count never refreshed.

## Dependencies to add

None.

## Files

- `src/aliasgate/engine.py`: `_propagate_entities` runs the fixed point; a helper
  `_propagate_decoded` holds the search of one decoded text.
- `tools/leak_probe.py`: candidate `glued-to-a-propagated-value`.
- `tests/test_engine.py`: the new tests.
- `docs/architecture.md` (§4.6, decisions table), `docs/plan/README.md`, `README.md`,
  `docs/plan/backlog.md` (§16), `CHANGELOG.md`.

## Specification

### Engine (`engine.py`)

`_propagate_entities` first runs step 3 as today. Then, for each text that has a decoded form, it
repeats: blank out every occurrence of the text found so far (`_masked`), search that decoded form
and the text with every pattern, longest surface first, and claim the matches as today; stop when a
pass claims nothing. No signature changes; no public interface changes.

### Architecture (`docs/architecture.md`)

§4.6, "Name linking and propagation": the blanked decoded form is searched again with the
occurrences propagation adds, until nothing new is found. A row in the decisions table.

### Documentation

CHANGELOG `### Fixed`: a value glued, once decoded, to one that only propagation finds is replaced
instead of the request being rejected by the leak audit. Usage needs no change (no option, no new
behaviour a user configures). Backlog §16: the entry is cut into this slice.

## Tests

Synthetic values only.

### Changed by this slice

None.

### New tests

`tests/test_engine.py`

- `test_a_value_glued_to_a_propagated_occurrence_is_replaced` (parametrised: percent escape,
  character reference, JSON escape built with `chr(92)`): `alice%42ob Bob Alice` and its two other
  forms give `[PERSON_2][PERSON_1] [PERSON_1] [PERSON_2]`.
- `test_the_hypothesis_example_with_percent_escapes_holds_no_detected_surface`:
  `bob%41lice%40Alice%40Bob` gives `[PERSON_2][PERSON_1]%40[PERSON_1]%40[PERSON_2]`.
- `test_a_value_glued_to_a_propagated_occurrence_restores_to_its_entities`: the three forms
  restore as `AliceBob Bob Alice`, each placeholder as its entity's surface (decision 1 of "Decisions made while implementing").
- `test_a_value_glued_on_both_sides_after_propagation_is_still_no_occurrence`:
  `bob%41lice%42ob Alice Bob` keeps `%41lice%42ob`.
- `test_propagation_searches_again_until_a_pass_finds_nothing_new` (spy on `_masked`):
  `bob%41lice Alice Bob` blanks out the detected values, then `bob` too, then `Alice` too, and
  that last pass finds nothing new (decision 2 of "Decisions made while implementing").
- `test_a_text_without_escapes_is_never_searched_again` (same spy): no blanking runs for a text
  without a decoded form.
- `test_a_variant_found_by_name_linking_and_glued_through_an_escape_is_replaced`: with
  `person_tokens`, `López%51uintanova. Ana María López, de Quintanova.` holds no `Quintanova`
  in its output or its decoded form.
- Property, 300 examples (stressed at 20,000 by the verifier): the target property, unchanged, and
  a new one, `test_no_detected_surface_remains_next_to_a_propagated_occurrence`, that asserts the
  same on texts of words of one to three tokens between spaces, the tokens being `bob`, `alice`,
  `Alice`, `Bob`, `%41`, `%42`, `&#65;`, `&#66;`, `lice`, `ob` and the joined `bob%41lice` and
  `alice&#66;ob`. Counted with a probe `@given` on `main`'s engine, 2,000 examples: drawn as first
  written (any 12 tokens, spaces among them), it reached a failing case 0 times; with words between
  spaces, 10 times; with the two joined tokens, 56 times (2.8 %, so 300 examples miss it about once
  in 5,000 runs).

`tests/test_leak_probe.py` checks the new candidate builds, as for every candidate.

Mutation: run step 3 only once (drop the loop); blank out the detected values only in the loop
(reuse `forms`); stop after the first extra pass; run the extra passes on texts without a decoded
form only; claim without `_Occupied` in the loop.

Timing: a test that 60 kB of glued chains is pseudonymised in under 2 s (far from the local
0.06 s and from CI's 4x).

## Acceptance checklist

- [ ] The leak probe's `glued-to-a-propagated-value` candidate leaks and rejects none on both
      routes, with and without ML, and every other candidate gives the counts of `main` (record
      them in the pull request).
- [ ] Every existing test passes; `main`'s tests run against the new code pass.
- [ ] The six evaluation reports are identical to `main`'s, or every difference is explained.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, plan README, README, backlog §16 and CHANGELOG are updated in the same pull
      request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- A value glued on both sides once decoded (no word boundary in either form).
- The plain form of a value detected only with `+` (backlog §16, its own item).
- Any change to detection, name linking or the leak audit.
