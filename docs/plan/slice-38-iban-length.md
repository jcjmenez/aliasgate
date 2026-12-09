# Slice 38: an IBAN at its country's length, and a value glued to a number

## Goal

The gateway reads an IBAN at the length its country gives it, and replaces an email address or a
secret whole when a card, an IBAN, a phone number or a Spanish identifier is glued to it.

`iban_valid` checks the length range of all IBANs (15 to 34 characters) rather than the length of
the country's. One word in 97 written after an IBAN makes the candidate pass the mod-97 check, and
the IBAN takes it: `Datos: ES91 2100 0418 4502 0005 1332 gracias` gives one IBAN that ends after
`gracias`. It replaces too much, and it forwards something when the word starts another value:
`… 1332 gracias@brightwater.example.org` is sent as `[IBAN_1]@brightwater.example.org`, an address
longer than the IBAN wins and the IBAN is sent whole, and with the ML layer the first word of a
name loses to the IBAN and the rest of the name is sent. An IBAN glued to a word is found only when
the word happens to pass the check (`… 1332Fecha` does, `… 1332hola` does not, and the IBAN is sent
whole). Found while implementing slice 36, by its security reviews (2026-12-08).

Both values of a group of the rules (priority 60) are spans of one layer, so slice 37 absorbs
neither, and the longer one wins: the other is sent in part. `ana.vidal@example.org.ES91 2100 0418
4502 0005 1332`, with no space after the dot, is sent as `ana.vidal@example.org.[IBAN_1]`, and in
the other direction `ana.vidal@example.org.4111 1111 1111 1111` is sent as
`[EMAIL_1] 1111 1111 1111`. Found by the security review of slice 36 after its rebase
(2026-12-08), for the first direction; the reproduction below found the second.

After this slice an IBAN of one of the 89 countries of the SWIFT IBAN Registry is valid only at
that country's length, and is found at that length wherever the letters and digits glued after it
stop (`… 1332hola` gives `[IBAN_1]hola`); an IBAN of any other country keeps the range. An email or
a secret absorbs a value of the rules of another type that cuts it or that it cuts, whichever wins,
as it absorbs a span of a higher layer since slice 37, and the absorbed value stays an entity.

Measured below: the leak probe's new `iban-and-the-word-after` candidate forwards the value in 48
of 48 requests on `main` (0.18.0) and `value-cut-by-a-number` in 72 of 72, 40 and 48 with the ML
layer; the prototype forwards none.

## Depends on

Slices 36 and 37 (merged, released in 0.18.0). Every earlier slice is merged.

## Decisions taken with the maintainer before implementation (2026-12-09)

1. **The registry's lengths, the range elsewhere.** An IBAN whose country is one of the 89 of the
   SWIFT IBAN Registry is valid only at that country's length; any other two letters keep the
   range of 15 to 34 characters. The IBAN-like numbers of the 22 countries that use them outside
   the registry (Algeria, Morocco, Senegal, Iran and others) and of a country that joins later are
   still found; the word that passes the check stays a risk only for them. Rejected: rejecting
   other countries, which would send those account numbers whole; adding the 22 lengths too,
   from a second and less authoritative source to maintain.
2. **An IBAN glued to letters or digits of any length.** An IBAN of a registry country is cut at
   its country's length wherever that falls, whatever is glued after it
   (`… 1332Beneficiario: Leire`, `ES9121000418450200051332Ref`). Rejected: only within the 35
   characters the pattern reads today, which still sends an IBAN glued to a longer word whole
   (`… 1332Beneficiario` has 36). The cost, measured below, is the false positives of `main`.
3. **Both directions.** An email or a secret absorbs a value of the rules of another type that
   cuts it or that it cuts, whichever of the two would win. Rejected: only when the email or the
   secret loses (the backlog's proposal), which leaves six of the nine forms of the reproduction
   leaking: those where the email or the token wins and the number is sent in part.

## Decisions taken with the maintainer after the security review (2026-12-09)

4. **Every span the resolution would have replaced stays an entity.** A span that the new passes
   absorb stays an entity without an occurrence when the resolution without these passes would
   have replaced it, besides a value of the rules of another type. With the ML layer,
   `ana.vidal@example.org.ES91 2100 …` gave `[PERSON_1]@[ORG_1].[IBAN_1]` on `main`: the IBAN beat
   the address, the model's name and domain inside it won, and the audit rejected `ana.vidal`
   alone in a field the gateway does not read. The first version absorbed them into `[EMAIL_1]`
   and forwarded that field. This keeps them, and keeps the address's own reading that beat a
   card (`ana@example.org.4111`), so the audit and propagation lose nothing they searched for on
   `main`. Its cost: such a reading takes a number the provider never sees
   (`[EMAIL_1], then [EMAIL_3]`), as an absorbed term does since slice 37. Rejected: keeping only
   the spans of the ML layer; recording it as a risk without changing it.

## Decisions made while writing this spec

These follow from the decisions above or from the existing contracts. They are binding.

- **The lengths.** `checksums.IBAN_LENGTHS`, a read-only mapping from the 89 country codes of the
  registry to their IBAN lengths. Two sources agree on every code and length: python-stdnum's
  `stdnum/iban.dat`, generated from the registry's release 101 (the length is 4 plus the lengths
  of the BBAN format), and the "IBAN formats by country" table of Wikipedia's wikitext, which
  cites release 99 (December 2024). The registry's own page answered 403 to the fetch. The
  French overseas territories use `FR`; Åland, `FI`; the Faroe Islands and Greenland have their
  own codes (`FO`, `GL`).
- **`iban_valid(iban)`** keeps its signature: True when the compact form has the length of its
  country in `IBAN_LENGTHS`, or 15 to 34 characters for a code not in it, and the mod-97
  remainder is 1. Letters in either case, as today.
- **The pattern.** The IBAN rule's pattern ends with `[A-Za-z0-9]*` instead of
  `(?![A-Za-z0-9])`: the letters and digits glued after the last group belong to the candidate.
  A rejected candidate is shortened as follows (`_iban_shorten`): one of a registry country is
  cut after its country's length in letters and digits, once; one of any other two letters drops
  its last group while 15 letters and digits remain, as today, and is accepted only when it is
  the groups alone, as the old pattern read them (`_IBAN_GROUPS`). For those other codes this finds
  what `main` finds: the longest prefix that ends before a separator, which the old lookahead
  found by backtracking. The start of the pattern does not change, so an IBAN still needs a
  boundary before it.
- **Absorption.** `resolve.absorb_overlaps` gets a keyword-only `same_layer: bool = False`, used
  with `only_when_cut`. With it, a group whose first span in resolution order is of the layer of
  the group's spans of the type (the winner outranks none of them) is also replaced when a span of
  that layer has another type and the winner does not cover that layer's spans. Spans of lower
  layers (the ML layer) neither make nor stop such a cut: an email that an ML span sticks out of
  stays as on `main`. The span over the group is built as for slice 37. The layer is the one of
  the email or the secret: the rules by default, the ML layer when an operator maps a model label
  to `EMAIL` or `SECRET`.
- **The engine** runs the three passes of slice 37 as they are, then a `SECRET` and an `EMAIL`
  pass with `same_layer=True`. No `IBAN` pass gets it: an IBAN that a card, a phone number or an
  identifier cuts is merged with it since slice 32, and an IBAN glued to an email or a secret is
  absorbed by those passes.
- **The absorbed value stays an entity** without an occurrence, as a term does since slice 37
  (its decision 5), and for the same reason: on `main` the IBAN that won was an entity, so the
  audit rejected a request that sent it alone in a field the gateway does not read. The spans the
  slice 37 passes remove are kept for step 2 when they are of a higher layer than the rules, or of
  the rules and of another type than the value that absorbed them; the spans the new passes remove,
  when they are of the rules and of another type; and every span that the resolution without the
  new passes would have replaced inside a range they absorbed, a merged number included
  (decision 4). The rule spans of the value's own type that the slice 37
  passes widen are the value itself and stay unkept, as slice 37 decided.
- **Numbering.** The kept spans are walked where they start, as in slice 37, sorted by start and
  end, so `ana@example.org.ES91 …, then GB82 …` gives `[EMAIL_1], then [IBAN_2]`, and
  `ana@example.org.4111 1111 1111 1111, then bob@example.org` gives `[EMAIL_1], then [EMAIL_3]`.
- **What stays as written.** An IBAN with a letter or a digit glued before it (`IBANES91…`, a
  second IBAN glued to a first); a dictionary term with digits that cuts a card or a phone number
  (slice 37); a value of a lower layer that a rule value cuts.
- **Cost.** The glued tail reads one run of letters and digits per candidate, and a run can follow
  at most nine starts (a start, seven groups and the optional short one), so detection stays
  linear; the absorption adds two linear passes, and, only when a new pass absorbs something, one
  more resolution of the text's spans and a search of the absorbed groups by bisection
  (O(n log n)).
- **No text in errors or logs.** Nothing new raises or logs.

## Found while specifying (prototype of 2026-12-09, branch `proto-38`, synthetic data)

Reproduction through the gateway with the leak probe (`tools/leak_probe.py`), two new candidates,
each form in eight places on both routes (pasted, as a tool result, as OpenAI tool-call arguments
and metadata, as an Anthropic tool input and input examples):

- `iban-and-the-word-after`: `Datos: ES91 2100 0418 4502 0005 1332 gracias@brightwater.example.org`
  (the domain counts), the IBAN followed by a longer address
  (`gracias.equipo.soporte.clientes@example.org`), and the IBAN glued to `hola`, to
  `Beneficiario: Leire`, written compact with `Ref` and with hyphens and `Ref` (the IBAN's digits
  count). Controls: the IBAN followed by a comma and the address, and by a space and `hola`.
- `value-cut-by-a-number`: `Write to ana.vidal@example.org.ES91 2100 0418 4502 0005 1332 now.`
  and its `+` form, the IBAN followed by `.ana.vidal@example.org` and by a longer address, an
  `sk-` token glued to the IBAN and to the card `4111 1111 1111 1111` by an underscore, the
  address glued after the card and before it, and `+34 612 345 678.ana.vidal@example.org`.
  Controls: the same values with a comma or a space between them.

| Candidate | `main` | `main` with ML | Prototype | Prototype with ML |
|---|---|---|---|---|
| `iban-and-the-word-after` | 48 of 48 | 40 of 48 | 0 | 0 |
| `value-cut-by-a-number` | 72 of 72 | 48 of 72 | 0 | 0 |

Without the ML layer every place gives the same count on `main` (6 of 6 and 9 of 9 forms); no
control leaks on either tree. The ML layer finds some of the values the rules cut on `main`; it
changes nothing on the prototype. The `+` form of the first form is no case: the email rule
takes `ES91+2100+…+1332+gracias@…` whole, on `main` too.

Through the engine, rules only:

| Text | `main` | Prototype |
|---|---|---|
| `Datos: ES91 2100 0418 4502 0005 1332 gracias` | `Datos: [IBAN_1]` | `Datos: [IBAN_1] gracias` |
| `… 1332 gracias@example.org` | `Datos: [IBAN_1]@example.org` | `Datos: [IBAN_1] [EMAIL_1]` |
| `… 1332 gracias.equipo.soporte.clientes@example.org` | `Datos: ES91 2100 0418 4502 0005 1332 [EMAIL_1]` | `Datos: [IBAN_1] [EMAIL_1]` |
| `… 1332hola`, `ES9121000418450200051332hola` | sent as written | `[IBAN_1]hola` |
| `ana@example.org.ES91 2100 …` (also with `+`) | `ana@example.org.[IBAN_1]` | `[EMAIL_1]` |
| `ES91 2100 ….ana@example.org` | `[IBAN_1].ana@example.org` | `[EMAIL_1]` |
| `ES91 2100 ….ana.garcia.lopez.martinez@example.org` | `ES91 2100 0418 4502 0005 [EMAIL_1]` | `[EMAIL_1]` |
| `key sk-…_ES91 2100 …` | `key [SECRET_1] 2100 0418 4502 0005 1332` | `key [SECRET_1]` |
| `ana@example.org.4111 1111 1111 1111` | `[EMAIL_1] 1111 1111 1111` | `[EMAIL_1]` |
| `4111 1111 1111 1111.ana@example.org` | `4111 1111 1111 [EMAIL_1]` | `[EMAIL_1]` |
| `key sk-…_4111 1111 1111 1111` | `key [SECRET_1] 1111 1111 1111` | `key [SECRET_1]` |
| `ana@example.org.12345678 Z` | `[EMAIL_1] Z` | `[EMAIL_1]` |
| `4111 1111 1111 1111-sk-…` | `[CREDIT_CARD_1]-[SECRET_1]` | the same |

Other findings:

- **Words that pass.** Of 20 common Spanish and English words, `gracias` passes after
  `ES91 2100 0418 4502 0005 1332`; of 30 labels written glued, `Fecha` and `Gracias`; of 200 first
  names and surnames, `Ortiz` after that IBAN, `Leire` after `DE89 3704 0044 0532 0130 00` and
  `Amaia` after `GB82 WEST 1234 5698 7654 32`. With the country length none is taken. After a
  space, only an IBAN whose length is a multiple of four (the Spanish one) takes a word on
  `main`: the others end in a short group, after which the pattern takes nothing; glued, every
  one does.
- **False positives** (rules, IBAN only, seeded): 3,000 random base64 strings of 300 bytes give 3
  IBANs on `main` and 2 on the prototype; 10,000 random SHA-256 hex digests, 0 and 2; 10,000
  random letter-and-digit tokens of 16 to 60 characters, 2 and 2. A token that starts like an IBAN
  of a registry country is taken for one when its first characters pass the check, about one in
  97 such tokens, as `main` takes one of up to 34 characters.
- **The existing suite** fails in three expectations of `tests/detectors/test_checksums.py`
  (below) and passes otherwise. The property tests of the resolution, the rules, the checksums
  and the engine at 2,000 examples each find nothing more.
- **The evaluation corpora** give an identical report with the rules (`synthetic`, IBAN 108 of
  108 and 106 of 106).

## Decisions made while implementing

Decision 4 changed the kept spans (above). Recorded for the pull request:

- **Security review (Opus, 2026-12-09): no blocker, one concern, five notes.** The concern is
  decision 4. The notes: the reading of the address that won on `main` stopped being an entity
  (kept by decision 4); for a code outside the registry, the hyphen form with letters glued after
  fewer than seven groups (`ZZ12-3456-7890Ref`) became a candidate `main` never tried, which passes
  the check one time in 97 (now accepted only as its groups alone, `_IBAN_GROUPS`, with a test);
  the gateway test lacked the hyphen form of the probe (added); two inputs of the timing test had a
  single candidate start (replaced by `(" ES12 3456 7890 " + "a" * 1_000) * 100`, its `ZZ12` form
  and `"de12 " * 7 + "de12" + "a" * 100_000`); and the registry cut tries one length, which may
  fall inside a group of a second IBAN glued to an IBAN-shaped prefix (`DE12 ES91 2100 …`), where
  `main` tried four lengths at group boundaries: the same class, recorded.
- **Second security review (Opus, 2026-12-09): no blocker, no concern, four notes.** A number that
  `merge_overlaps` built (an IBAN and a card that crosses its end) was replaced without the new
  passes but was not kept, only its parts, so propagation sent the digits no rule reported alone
  (`ES91  2100 …  1332  0007` with double spaces kept `0007`): the kept spans are now every span of
  that resolution inside a range the new passes absorbed, with a test. A review of that change
  (one concern, one note) found that the ranges were taken from the spans the passes built, which
  misses a group whose own email or secret covers it and is returned as it is: with an operator's
  ML label mapped to `EMAIL`, a model's person inside the model's address was lost and not
  propagated. The ranges are now the spans of the result that hold a removed span, searched by
  bisection, since the first search compared every span with every group (quadratic on many
  glued addresses); each with a test. Its last review found no concern and two notes: the test of
  that group passed with the old search too, since the fake detector found the person in the
  second text by itself (its second text is now `Firmado: ANA.VIDAL`, which only propagation
  finds, and the mutant that takes the ranges from the built spans fails it), and the
  `Pseudonymizer` docstring now says which absorbed spans stay entities. Risk 7 now says that every
  absorbed number takes a number (`[EMAIL_1], then [CREDIT_CARD_2]`). The rule value of another
  type kept by a slice 37 pass had no test; one is added (a card glued to an address that
  `Quintanova` cuts). Recorded, not changed: a slice 37 pass still drops a span of the ML layer
  that the resolution would have replaced (`ana.vidal@quintanova.example.org.ES91 …`), as `main`
  does; backlog §9.
- **Mutation (first run, on the first commit): 12 of 14 killed**, one of them only by a timeout
  (cutting one character long never shortens, so the scan loops). The two survivors gain a test
  each: an email that covers its layer while only an ML span sticks out is left as it is (coverage
  over the group instead of the layer), and an IBAN with a card crossing its end stays one merged
  entity (an `IBAN` pass with `same_layer`).
- **Mutation (final run, on the code after the reviews): 10 of 12 killed**, among them the
  mutants of every kept-span condition, `_IBAN_GROUPS`, the coverage of the layer and the cut one
  character short. The two survivors only made `_replaced_inside` return spans the caller already
  has (outside every absorbed group, or already kept), which the walk assigns twice to the same
  entity: equivalent in the output. A unit test of `_replaced_inside` now pins both. The mutant
  that takes the ranges from the built spans also fails the strengthened anchor test.
- **A pre-existing property failure.** Hypothesis found
  `test_no_detected_surface_remains_in_the_output_or_its_fully_decoded_form` failing on
  `bob%41lice%40Alice%40Bob` (fake detector, no rules), with the same output on `main`: a percent
  escape that the replacement of the word before it leaves at a word boundary. Not this slice's;
  backlog §16.

- **The words the pattern reaches.** `Leire` after `DE89 …` and `Amaia` after `GB82 …` pass the
  check but are not reached after a space, on `main` either (their IBANs end in a short group).
  The rules tests keep them as cases that hold on both trees, and the name test of the engine uses
  `Ortiz` after the Spanish IBAN, which `main` takes.
- **The order of the kept spans.** The spans each pass removes are gathered pass by pass and
  sorted by start and end; equal ranges keep the order of the passes.

## Dependencies to add

None.

## Files

| File | Action |
|---|---|
| `src/aliasgate/detectors/checksums.py` | change: `IBAN_LENGTHS`, `iban_valid` |
| `src/aliasgate/detectors/rules.py` | change: the IBAN pattern, `_iban_shorten` |
| `src/aliasgate/resolve.py` | change: `same_layer` |
| `src/aliasgate/engine.py` | change: same-layer passes, absorbed rule spans kept |
| `tools/leak_probe.py` | change: two candidates |
| `tests/detectors/test_checksums.py`, `tests/detectors/test_rules.py` | change: new and changed tests |
| `tests/test_resolve.py`, `tests/test_engine.py` | change: new tests |
| `tests/proxy/test_app_iban_length.py` | create |
| `docs/architecture.md` | change: §3.2 (the rules), §3.3, §4.3 steps 1 and 2, §10 |
| `docs/usage.md` | change: §6.1 (IBAN), §5 (absorbed values) |
| `docs/threat-model.md` | change: risk 1 |
| `docs/plan/README.md`, `docs/plan/backlog.md`, `README.md` | change: status, backlog §9 |
| `CHANGELOG.md` | change: `Unreleased` entry |

Nothing else changes.

## Specification

### Checksums (`detectors/checksums.py`)

- `IBAN_LENGTHS: Final[Mapping[str, int]]`, a `types.MappingProxyType` of the 89 codes, with a
  comment naming its sources.
- `iban_valid` as above; its docstring says the length rule.

### Rules (`detectors/rules.py`)

- The IBAN pattern ends with `[A-Za-z0-9]*`; the validator is `_iban_candidate_valid`
  (`iban_valid`, and `_IBAN_GROUPS` for a code outside the registry), the shortener
  `_iban_shorten`, as above. The comment above the pattern says why.

### Resolution (`resolve.py`)

- `absorb_overlaps(spans, entity_type, *, only_when_cut=False, same_layer=False)`; its docstring
  says what `same_layer` adds.

### Engine (`engine.py`)

- After the URL groups, the passes of slice 37, then `SECRET` and `EMAIL` with
  `only_when_cut=True, same_layer=True`, then `merge_overlaps` and `resolve_overlaps` as today. The
  kept spans as above. The `Pseudonymizer` docstring names the new groups.

### Architecture (`docs/architecture.md`)

- §3.2, after the paragraphs on the rules: an IBAN of a registry country has its country's length and is
  found glued to letters or digits after it; other codes keep the range.
- §3.3 step 1: after the slice 37 paragraph, the `SECRET` and `EMAIL` groups are also replaced when
  their winner is a value of the rules and one of another type is not covered (slice 38); the
  kept spans include the rule spans of another type and every span the resolution would have
  replaced without these passes. The last paragraph names these groups.
- §4.3 steps 1 and 2: the spans an email or a secret absorbed of the rules of another type, and
  those the resolution would have replaced, are kept too.
- §10, a new row. Decision: an IBAN of a registry country has its country's length and is cut at
  it whatever is glued after it; other codes keep the range; an email or a secret absorbs a value
  of the rules of another type that cuts it or that it cuts, which stays an entity (slice 38).
  Rejected: rejecting other codes; adding the 22 aspirational lengths; only within the old
  35-character window; only when the email or the secret loses. Reason: the numbers above.

### Documentation

- `docs/usage.md` §6.1, the IBAN item: at its country's length for the 89 registry countries
  (any other code: 15 to 34 characters), also glued to letters or digits after it
  (`ES91 2100 0418 4502 0005 1332hola` gives `[IBAN_1]hola`). §5, the paragraph on terms inside a
  value: an email or a secret glued to a card, an IBAN, a phone number or an identifier is
  replaced whole with it, as the email or the secret.
- `docs/threat-model.md` risk 1: drop the two cases this slice closes; add an IBAN with a letter
  or a digit glued before it, and the word that passes the check after an IBAN of a country
  outside the registry.
- Backlog §9: a note on this slice, with the reproduction's numbers; still open: what stays as
  written above.
- `CHANGELOG.md`, under `Unreleased`: `Fixed`, an IBAN took the word after it when the two passed
  the check, and an IBAN glued to a word was sent; an email or a secret glued to a number was sent
  in part, or sent the number in part (examples).

## Tests

Synthetic values only: the shared test data, the values of the reproduction, `example.com` and
`example.org`, secrets built at run time.

### Changed by this slice

- `tests/detectors/test_checksums.py::test_iban_length_must_be_15_to_34` builds IBANs with the code
  `XK`, which is Kosovo's (length 20): its lengths 11 and 30 of the BBAN fail. It becomes
  `test_iban_of_a_country_outside_the_registry_must_be_15_to_34` with a code outside the registry
  (`ZZ`), the same four lengths and expectations.
- `tests/detectors/test_checksums.py::test_iban_with_computed_check_digits_validates` draws any two
  letters and any BBAN length: it becomes two properties, any code outside the registry with a
  BBAN of 11 to 30 characters, and any registry code with a BBAN of its length; both validate.

### New tests

`tests/detectors/test_checksums.py`

- `IBAN_LENGTHS` has 89 codes, each two upper-case letters, each length from 15 to 34; the shared
  test data validate (`ES` 24, `DE` 22, `GB` 22).
- property: any registry code with a BBAN one character shorter or longer than its length does not
  validate, whatever the check digits.

`tests/detectors/test_rules.py`

- `Datos: ES91 2100 0418 4502 0005 1332 gracias` gives the IBAN without `gracias`; so does its
  `+` form; `… 1332 Ortiz` too.
- The IBAN glued to `hola`, to `Fecha`, to `Beneficiario: Leire`, compact with `Ref`, with hyphens
  and `Ref`, and followed by two more digits is found over the IBAN alone.
- An IBAN of a code outside the registry (`ZZ`) is found at 15 and 34 characters, not at 35, and
  written compact and glued to `hola` is not found, as on `main`; written with hyphens and `Ref`
  glued after three groups it is not found either, and with a hyphen before `REF` it is.
- property: for any IBAN of the shared test data, written compact, with spaces or with hyphens,
  followed by any letters and digits glued to it, or by a space and any word, the IBAN is found
  over its own range.
- Linear time, in `test_adversarial_input_is_scanned_in_linear_time`:
  `(" ES12 3456 7890 " + "a" * 1_000) * 100`, the same with `ZZ12`,
  `"de12 " * 7 + "de12" + "a" * 100_000`, `"es12 " * 20_000` and `"ES12" + "a" * 100_000` (each
  about 0.01 to 0.25 s locally, as on `main`).

`tests/test_resolve.py`

- With `only_when_cut` and `same_layer`: an email span cut by a card span of the same priority,
  in either order of length, gives one email span over both; an email span with a card span inside
  it is left as it is; an email span cut by an ML span alone is left as it is; an email span and
  another email span of the same priority are left as they are; without `same_layer`, the groups
  are left as on `main`.
- property: for any spans, `absorb_overlaps(…, only_when_cut=True, same_layer=True)` returns spans
  of the input or spans of the type over a group, every input range stays covered by an output
  span, and a group it leaves unchanged is one whose winner covers it, holds no span of the type,
  or is of the type's lowest layer with no span of another type there that it leaves uncovered.

`tests/test_engine.py`

- Each text of the engine table above gives the prototype's result and restores as written.
- `Write to ana@example.org.ES91 2100 0418 4502 0005 1332, then GB82 WEST 1234 5698 7654 32.`
  gives `Write to [EMAIL_1], then [IBAN_2].`: the absorbed IBAN is an entity, numbered where it
  starts, and the audit reports it alone in an unread field.
- `ana@example.org.4111 1111 1111 1111, then bob@example.org` gives `[EMAIL_1], then [EMAIL_3]`:
  the reading `ana@example.org.4111`, which beat the card without the new pass, stays an entity
  (decision 4), and so does the card.
- `ana@example.org.ES91 2100 0418 4502 0005 1332 0007` and the same IBAN and `0007` with double
  spaces give `[EMAIL_1]` and `[IBAN_2]`: the merged IBAN and card stay an entity, which
  propagation finds whole.
- A card glued to an address that the term `Quintanova` cuts is an entity: the audit reports it
  alone in an unread field.
- With fake ML detectors finding `ana.vidal at example dot org` as `EMAIL` (score 0.6) and
  `ana.vidal` as `PERSON` (0.9), the address gives `[EMAIL_1]`, `Firmado: ana.vidal` in another
  text gives `Firmado: [PERSON_1]`, and the audit reports `ana.vidal` alone.
- The spans kept inside absorbed groups are found in O(n log n): 50,000 addresses glued to cards
  within 15 s (about 0.1 s locally).
- With a fake ML detector that finds `ana.vidal` as a person, the address glued before or after
  the IBAN gives `[EMAIL_1]`, and the audit reports `ana.vidal` alone in an unread field
  (decision 4); glued to a card, which the address beat anyway, the name is no entity, as on
  `main`.
- An email whose span the ML layer's span sticks out of, without another rule value, gives what
  it gives on `main` (a fake ML detector).
- With a fake ML detector that finds `Ortiz Vidal` as a person,
  `Titular: ES91 2100 0418 4502 0005 1332 Ortiz Vidal` (`Ortiz` passes the check after that IBAN)
  gives `Titular: [IBAN_1] [PERSON_1]`, where `main` gives `Titular: [IBAN_1] Vidal`.

`tests/proxy/test_app_iban_length.py`, both routes:

- Each form of the two candidates, as a tool result and pasted: no fragment of the values reaches
  the upstream, and the answer restores them as written.
- The audit: an unknown top-level `x_note` holding the IBAN alone, with the IBAN glued after an
  address in the user message, is rejected with 500 `leak_audit_failed`.
- `ml`-marked, with the ML layer on: the forms do not reach the upstream, and an unknown top-level
  `x_note` holding `ana.vidal`, with `ana.vidal@example.org.ES91 …` in the user message, is
  rejected with 500 `leak_audit_failed` (decision 4).

Mutation: use `(?![A-Za-z0-9])` again at the end of the IBAN pattern; drop the length check of
`iban_valid`; check the registry length with `>=` or `<=`; cut a registry candidate one character
short or long; drop the group of a registry candidate instead of cutting it; in turn, drop
`same_layer` from the `SECRET` pass and from the `EMAIL` pass; pass `same_layer` to the `IBAN`
pass; drop the "another type" test of `_cut`; count lower layers in the coverage of the layer;
keep no absorbed rule span; keep the absorbed rule spans of the value's own type in the slice 37
passes too; drop the clause that keeps a rule value of another type in the slice 37 passes; keep
no span the resolution would have replaced (decision 4); keep only those of its spans a pass
removed (no merged number); take the absorbed ranges from the spans the passes built only (miss
a group whose own email covers it); compute what it would have replaced from the spans after the
new passes; accept glued letters for a code outside the
registry (drop `_IBAN_GROUPS`). Confirm that a test fails each time, or record why the mutant is
equivalent.

## Acceptance checklist

- [ ] The leak probe's `iban-and-the-word-after` and `value-cut-by-a-number` candidates forward no
      value on both routes, with and without ML, and every other candidate gives the counts of
      `main` (record them in the pull request).
- [ ] Every existing test passes but those listed above; `main`'s tests run against the new code
      fail only there.
- [ ] The six evaluation reports are identical to `main`'s, or every difference is explained.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, usage, threat model, plan README, backlog §9 and CHANGELOG are updated in the
      same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- An IBAN with a letter or a digit glued before it, or a second IBAN glued to a first.
- The lengths of the countries outside the registry (decision 1).
- A dictionary term with digits that cuts a card or a phone number (slice 37's leftover).
- How two numbers of the rules that overlap are merged (slice 32), and how a URL absorbs (slice
  25).
