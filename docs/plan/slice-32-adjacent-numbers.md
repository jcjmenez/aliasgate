# Slice 32: values next to another number

## Goal

The gateway finds a phone number that stands next to another number. Tables, forms, signatures
and notes put a phone number right before or after other digits: a card number, an identity
number, an order or a postcode, a count (`3 veces`), a year, separated by a space, by several
spaces when columns are aligned, by `) ` when the phone number is in brackets, or by a dash.
Today the rules read a phone number with `phonenumbers`' matcher, which takes every run of digit
groups joined by spaces and punctuation as one candidate; when the candidate is longer than a
phone number, the matcher only tries each space-free piece of it on its own, so a phone number
written with spaces inside is lost: `+34 612 345 678 4111 1111 1111 1111` becomes
`+34 612 345 678 [CREDIT_CARD_1]`, `Pedido 4521 612 345 678` is forwarded unchanged, and so is
`+34 612 345 678) 12345678Z` but its DNI. With a comma, a full stop, a slash or a spaced hyphen
between them, both are found. Backlog §9 noted the gap while slice 31 was implemented.

Two related gaps leak values next to a phone number too. Since slice 30 the rules for numbers
read a dash (the en dash U+2013, the em dash U+2014, the minus sign U+2212 and the others) as
`-`, and a hyphen with a digit on its other side makes a card or an SSN part of a longer number,
so `612 345 678–4111 1111 1111 1111` forwards the card, which 0.14.0 found. And the card rule
accepts any 13 to 19 digits that pass the Luhn check, one candidate in ten; a candidate that
starts inside the phone number and ends inside the card beats both in the overlap resolution,
so part of each is sent (`+43 1 234 5678 4111 1111 1111 1111` sends `+43 1` and the card's last
eight digits).

After this slice:

- the rules search every run of digit groups that the matcher did not read whole as one phone
  number, window by window, for the longest phone number that starts at each group, and check
  each window with the matcher as today;
- the rules for numbers read a text that holds a dash twice, with each dash as `-` and with each
  dash as a space, so a dash also separates a value from a number next to it;
- the card rule also reports a card that starts inside a card it accepted and goes on after it;
- the engine merges rule spans of numbers that overlap into one span, as it does for a URL, so
  no digit of either value is sent.

Measured below: a reproduction through the gateway forwards a phone number, whole or in part, in
2,096 of 5,152 requests on `main` (slice 31), and a card or an SSN next to it in 324; the
prototype forwards no phone number, and the 132 cards and SSNs joined to it by a hyphen, which
slice 30 decided to read as part of a longer number.

## Depends on

Slice 31 (merged, not yet released). Every earlier slice is merged.

## Decisions taken with the maintainer before implementation (2026-12-05)

1. **Search every run, amounts included.** A run of digit groups is searched whatever its
   shape. Rejected: reading a run written as one number with thousands separators (one to
   three digits, then groups of three joined by the same space or dot, ten digits or more) as
   one number and not searching it, which keeps such amounts as on `main` but still sends a
   mobile number written 3-3-3 with a number of one to three digits before it or of three
   digits after it (4 requests of the reproduction). Cost, accepted: a number of ten to twelve
   digits grouped in threes often holds a window of nine digits that is a valid Spanish number
   (`13.712.345.678` becomes `13.[PHONE_1]`): measured on 4,000 random amounts written with
   spaces, 2,238 lose nine digits to a placeholder, against 4 on `main`; amounts of seven to nine
   digits are replaced as on `main` (1,300 of 4,000, the valid Spanish numbers among them).
2. **A dash separates a card or an SSN from a number next to it.** The rules for numbers also
   read the text with each dash as a space; the hyphen `-` and the Unicode hyphens keep slice
   30's decision 4 (`2024-4111111111111111` and `1-078-05-1120` are not found). Rejected: the
   hyphen too, which leaves nothing of the reproduction but reverses that decision; leaving the
   dash to the backlog, which keeps the 192 requests that send a card or an SSN joined by a dash.
   This changes two existing tests, listed under "Changed by this slice".
3. **Overlapping rule spans of numbers become one span.** In the engine, rule spans of phone
   numbers, cards, IBANs, identity numbers and tax ids that overlap one another become one span
   over all of them, typed as the one that wins the overlap resolution today, as a URL absorbs
   the spans that overlap it (slice 25); and the card rule also reports a card that starts
   inside one it accepted and goes on after it. Rejected: keeping the overlap resolution, which
   leaves 84 of the 1,932 cases measured digit by digit below sending digits of the phone
   number, nearly all in countries whose numbers vary in length (Germany, Italy, Austria, the
   United Kingdom, France). Architecture §3.3 changes.

## Decisions made while writing this spec

These follow from the decisions above or from the existing contracts. They are binding.

- **Runs and groups.** A run is a maximal stretch of digit groups joined by one to four of the
  characters that `phonenumbers` accepts inside a number (space, `(`, `)`, `-`, `.`, `/`, `[`,
  `]`, `\`, `~`, the soft hyphen, U+200B, U+2060, U+2053, U+223C, U+30FC and the full-width
  `（`, `）`, `．`, `／`, `［`, `］`, `～`), as the rules read the text (spaces and dashes already
  read as ` ` and `-`), optionally led by up to two of `+`, `＋`, `(`, `[`, `（`, `［`. A plus
  sign only leads, so it starts a new run. A group is a maximal run of digits (`\d`, as the
  matcher reads them). The letter `x`, which the matcher also accepts, ends a run.
- **Which runs.** A run that the matcher already reported whole as one phone number, in any
  region and leniency, is not searched again. Every other run is, its groups included where the
  matcher found a phone number in part of it: the matcher sometimes picks a misaligned one
  (`612 345 678–100234` gives `678–100234`), and the merge of decision 3 joins the two.
- **Windows.** For each group, in order, the window starts at the group's first digit, or at the
  plus signs and opening brackets written right before it, and ends at the end of the same or a
  later group, as long as it holds at most 20 digits (the 15 digits of the longest
  international number and the five of the longest international prefix). Windows are tried
  longest first: the longest window that holds a phone number is taken, so no digit of a phone
  number is left out, and the search goes on from the first group that starts after it. When no
  window starting at a group holds one, the search goes on from the next group.
- **Checking a window.** A window holds a phone number in a region when the matcher, run over
  the window alone, finds the whole window as one phone number, with the rules of today: grouped
  as the region writes it (`STRICT_GROUPING`), or valid (`VALID`) and written with an
  international prefix. A phone number the matcher finds inside the window is found when its
  own window is tried. The matcher reads one character on each side of the window: the
  character of the text where the window starts or ends the run, so that a run glued to a
  letter is rejected as the matcher rejects it today, and a line break inside the run. If the
  window with its leading brackets fails, it is tried again without them, one at a time.
- **A filter before the matcher.** The matcher is slow, so a window is first parsed and checked
  with `phonenumbers.parse` and `is_valid_number`, and before that its digits are counted: a
  window with no international prefix (no plus sign, and its digits do not start with the
  region's international prefix) is parsed only if its digit count is a length that a national
  number of the region can have: one of the region's possible lengths
  (`general_desc.possible_length`), alone, after its national prefix, or after its country
  code (`34 612 345 678` is a Spanish number to the matcher). For a region whose national prefix
  for parsing is not its national prefix (it strips carrier codes, as in Argentina and Brazil),
  or that lists no possible length, every count is parsed. A window that fails the filter fails
  the matcher too; a test checks that the example numbers of every region pass it.
- **The dash reading.** The rules for numbers (IBAN, card, DNI, NIE, the SSN with and without
  hyphens, CIF) scan a text that holds a dash twice: as today, with each dash as `-`, and with
  each dash as a space. A span found in both readings is reported once. The phone number search
  reads only the first: a dash is punctuation inside a number to the matcher, and windows end at
  any group. A value written with dashes inside it and joined to another number by a dash
  (`078–05–1120–5`) is still read as part of the longer number: in the second reading its own
  dashes are spaces.
- **Cards inside cards.** After the card rule accepts a candidate, its search goes on one
  character after the candidate's start, as after a rejected one, instead of after its end. A
  card found that way is reported only if it ends after every card accepted before it in the
  text, so a card alone gives the same spans as today.
- **The merge.** A new function in `resolve.py`, `merge_overlaps(spans, member)`, replaces each
  group of spans for which `member` is true that overlap one another, directly or through other
  such spans, by one span from the group's first start to its last end, with the type, score,
  source and priority of the group's first span in the resolution order (its anchor), and its
  link only when the anchor covers the group. Other spans are returned unchanged and do not join
  groups. The engine calls it after `absorb_overlaps(…, URL)` and before `resolve_overlaps`,
  with spans of the rule layer (`priority == PRIORITY_RULE`) of type `PHONE`, `CREDIT_CARD`,
  `IBAN`, `NATIONAL_ID` or `TAX_ID`. Spans of other layers and of other rules (emails, IP
  addresses, secrets) are resolved as today. The rule detector still reports overlapping spans:
  resolving them stays the engine's job.
- **Cost.** Measured on the implementation (one run, local; every rule on, but the phone
  number rows, which have `PHONE` only):

  | Text (characters) | `main` | This slice |
  |---|---|---|
  | `"1 " * 20_000` (40,000) | 0.47 s | 1.85 s |
  | `"1–" * 20_000` (40,000) | 0.08 s | 1.67 s |
  | `"4111 " * 10_000` (50,000) | 0.43 s | 0.52 s |
  | `"612 345 678 " * 5_000` (60,000), phone numbers only | 0.56 s | 0.87 s |
  | `"+34 612 345 678 " * 5_000` (80,000), phone numbers only | 0.35 s | 0.35 s |
  | a 600-character message with 20 phone numbers | 0.00 s | 0.00 s |

  The phone number search stays linear: each group starts at most one window per digit count up
  to 20, and most windows stop at the digit count.

## Found while specifying (prototype of 2026-12-05, outside the repository, synthetic data)

Reproduction through the gateway, in process, with mocked upstreams, on both routes, with the
default rules and no dictionary. Eight phone numbers (`+34 612 345 678`, `612 345 678`,
`0034 612 345 678`, `612 34 56 78`, `+1 415 555 0123`, `(415) 555-0123`, `415-555-0123`,
`+44 20 7946 0123`), each next to one of seven numbers (the card `4111 1111 1111 1111`, the DNI
`12345678Z`, the SSN `078-05-1120`, `3`, `2026`, `28013`, `100234`), joined in 23 ways, after
`Contacto: ` and before ` gracias`, and sent once as a tool result and once as the user message:
5,152 requests. A value counted as forwarded when a string of the upstream body, case-folded and
with everything but letters and digits removed, still held all its digits (the DNI with its
letter).

| Joined as | Example | Phone number on `main` | Card or SSN on `main` | Phone number, prototype | Card or SSN, prototype |
|---|---|---|---|---|---|
| Phone number, space, number | `612 345 678 4111 1111 1111 1111` | 180 of 224 | 0 | 0 | 0 |
| Three spaces | `612 345 678   3` | 196 | 0 | 0 | 0 |
| No-break space | `+1 415 555 0123\u00a02026` | 180 | 0 | 0 | 0 |
| In brackets, then a space | `(+34 612 345 678) 12345678Z` | 196 | 0 | 0 | 0 |
| En dash | `612 345 678–4111 1111 1111 1111` | 196 | 60 | 0 | 0 |
| Em dash | `612 345 678—078-05-1120` | 196 | 60 | 0 | 0 |
| Minus sign | `612 345 678−28013` | 196 | 60 | 0 | 0 |
| Hyphen | `612 345 678-4111 1111 1111 1111` | 196 | 60 | 0 | 60 |
| Hyphen U+2010 | `612 345 678‐078-05-1120` | 196 | 60 | 0 | 60 |
| Number, space, phone number | `3 612 345 678` | 60 | 0 | 0 | 0 |
| Number, three spaces | `2026   612 345 678` | 72 | 0 | 0 | 0 |
| Number in brackets, then a space | `(100234) 612 34 56 78` | 72 | 0 | 0 | 0 |
| Number, en dash | `4111 1111 1111 1111–415-555-0123` | 80 | 12 | 0 | 0 |
| Number, hyphen | `078-05-1120-415-555-0123` | 80 | 12 | 0 | 12 |
| Space and `(`, `/`, ` - `, `. `, `, `, either order (9 ways) | `612 345 678, 3` | 0 | 0 | 0 | 0 |
| **Total** | | **2,096 of 5,152** | **324** | **0** | **132** |

Each row is 224 requests (eight phone numbers, seven neighbours, both routes, as a tool result
and pasted). On `main`, a phone number written without spaces (`415-555-0123`) is found when a
space follows it, since the matcher tries each space-free piece; one written with spaces is
lost. A national number with a number before it is lost; one with an international prefix is
not, as the plus sign starts a new run. The 132 left are the cards and SSNs joined to a phone
number by a hyphen, decision 2.

Other findings:

- **Digit by digit.** The same grid, through the engine, once per case, adding four countries
  whose numbers vary in length (`+49 30 1234567`, `+39 02 12345678`, `+33 1 23 45 67 89`,
  `+43 1 234 5678`): a case counted when any digit of the phone number, or of the card, SSN or
  DNI, was left outside every replaced span. `main`: 721 of 1,932 phone numbers and 131
  neighbours; the window search alone: 84 and 131; with the dash reading, the merge and cards
  inside cards: 0 and 50 (the hyphen cases). The 84 come from card candidates that straddle the
  phone number and the card (Luhn passes one in ten), from the longest window of a German or
  Italian number taking the card's first group, and from the matcher's misaligned match.
- **The existing suite.** 4,472 of 4,474 tests pass on the prototype; the two that fail are
  those listed under "Changed by this slice".
- **The evaluation corpora** hold no phone number next to another number; the evaluation
  reports are identical on the prototype.
- **Other numbers.** On 5,000 texts each, PHONE spans found by the prototype (by `main`): random
  ten to twelve digit amounts with spaces 2,238 of 4,000 (4), with dots 2,178 (3), with three
  significant digits 1,465 (1); seven to nine digit amounts 1,300 (1,300); random runs of three
  to eight groups of one to four digits 443 (27); table rows such as `672 13 1748 849` 119 (0);
  dates and times written `2026 12 05 08 30` 0 (0).
- **The ML layer** has no phone label: on `main` with it on, the reproduction forwards the same
  2,096 phone numbers and 324 cards and SSNs.

## Decisions made while implementing

- **A number after a slash.** The engine property found that the matcher, when the text before a
  slash is not a phone number, returns the number after it from the space that follows the
  slash (`/ 612 345 678` gives ` 612 345 678`). With the window search finding the same number
  earlier in the text, the two surfaces were one entity and the second restored without its
  space. The rules now leave out the leading whitespace of every match of the matcher.
- **An opening bracket the number does not close.** The synthetic evaluation found two SSNs in
  brackets (`(782-77-8477)`) whose digits also form a valid Spanish number: the matcher keeps
  the opening bracket in the phone number (`(782-77-8477`), so the merge gave the SSN the
  bracket too (`Ref [NATIONAL_ID_1]) on file`, and `NATIONAL_ID` `recall_exact` 1.000 to
  0.967). The rules now also leave out the opening brackets at the start of a match that it
  does not close: a phone number in brackets is replaced inside them (`Tel ([PHONE_1]) ok`
  instead of `Tel [PHONE_1]) ok`), while `(415) 555-0123` keeps its bracket. The evaluation
  reports are identical to `main`'s again.
- **The whole window.** A window holds a phone number only if the matcher finds the whole window
  as one; a phone number it finds inside a window is found when that window is tried. The
  checking bullet above says so.
- **Overlapping values restore as the form seen first.** Merged spans include what stands
  between the values (`678–0034`), so two of them that differ only in a dash or a no-break space
  have one key and restore as the form seen first, as slice 30 decided for values; the engine
  properties compare restored texts with dashes and no-break spaces read as keys read them.
- **Invisible characters and adjacent numbers.** The slice 31 engine property keeps its
  separators, with the reason updated: an invisible character before a hyphen lets a card
  candidate start after it and straddle an SSN and the card next to it, so the merge replaces
  both with one placeholder where the text without it gets two. A new property inserts
  invisible characters anywhere in a text of adjacent numbers and checks that no digit of a
  phone number, card, SSN or DNI is left.

## Dependencies to add

None.

## Files

| File | Action |
|---|---|
| `src/aliasgate/detectors/rules.py` | change: the window search, the dash reading, cards inside cards |
| `src/aliasgate/resolve.py` | change: `merge_overlaps` |
| `src/aliasgate/engine.py` | change: merges overlapping rule spans of numbers |
| `tests/proxy/test_app_adjacent_numbers.py` | create |
| `tests/detectors/test_rules.py`, `tests/test_resolve.py`, `tests/test_engine.py` | change: new tests and the changed ones |
| `docs/architecture.md` | change: §3.2, §3.3, §10 |
| `docs/usage.md` | change: §6.1 |
| `docs/threat-model.md` | change: risk 1 |
| `docs/plan/README.md`, `docs/plan/backlog.md`, `README.md` | change: status, backlog §9 |
| `CHANGELOG.md` | change: `Unreleased` entries |

The decoded form, keys, terms, the dictionary, the ML layer, the audit, the dialects, the
restorers, the proxy, the configuration, the metrics, name linking and the evaluation corpora do
not change.

## Specification

Read architecture §3.2 and §3.3, and slice 30's "Rules" section, before starting.

### Rules (`detectors/rules.py`)

- `RuleDetector.__init__` reads, for each region of `phone_regions`, its metadata
  (`phonenumbers.PhoneMetadata.metadata_for_region`): the pattern of its international prefix
  and the digit counts of the filter above (or none, meaning any). An unsupported region raises
  the `ValueError` it raises today, with the same message.
- `_phone_offsets` keeps today's matcher pass over the whole text and adds the window search
  over every run the pass did not report whole. It returns every offset found, sorted; offsets
  from the two may overlap.
- `detect` scans each rule for numbers, and the bare SSN, over the text with each dash read as
  `-` and, when the text holds a dash, over the text with each dash read as a space, and keeps
  one span per range and type. The order and the rest of the spans do not change.
- The card rule's scan goes on one character after the start of an accepted candidate, and
  reports a later accepted candidate only if it ends after every candidate reported before it.
  Other validated rules scan as today.
- The class docstring adds: a phone number is also found where it shares a run of digit groups
  with other numbers; the rules for numbers also read each dash as a space; overlapping spans
  are kept, the engine merges those of numbers.

### Overlaps (`resolve.py`) and the engine (`engine.py`)

```python
def merge_overlaps(spans: Iterable[Span], member: Callable[[Span], bool]) -> list[Span]:
    """Replace each group of member spans that overlap one another, directly or through other
    members, by one span over the group, typed as its first span in resolution order."""
```

As specified above; the result is sorted by `(start, end)` and does not depend on the order of
the input. Spans with `start >= end` are dropped, as by the other two functions. The engine's
step 1 becomes `resolve_overlaps(merge_overlaps(absorb_overlaps(kept, URL), _rule_number))`, where
`_rule_number` is true for a span of the rule layer whose type is `PHONE`, `CREDIT_CARD`,
`IBAN`, `NATIONAL_ID` or `TAX_ID`.

### Architecture (`docs/architecture.md`)

- §3.2, after the paragraph on hyphens and dashes: the phone number search (runs, windows
  longest first, the checks of today, the filter); the rules for numbers also read each dash as
  a space, so a dash separates a value from a number next to it while a hyphen keeps slice 30's
  rule; the card rule reports a card that starts inside one it accepted and goes on after it.
- §3.3: step 1 adds the merge of overlapping rule spans of numbers (`merge_overlaps`, slice 32),
  after the URL groups; "Apart from URL groups, there is no merging" becomes "Apart from URL
  groups and overlapping rule spans of numbers".
- §10, a new row. Decision: a phone number is searched window by window in every run of digit
  groups the matcher did not read whole; a dash also separates a value from a number next to it;
  overlapping rule spans of numbers become one span (slice 32). Rejected: not searching a run
  written as one number with thousands separators; the hyphen too; keeping the overlap
  resolution. Reason: the matcher drops a phone number that shares a candidate with other
  digits (2,096 of 5,152 requests of the reproduction); an amount losing nine digits to a
  placeholder is a utility cost, a phone number sent is a leak; a hyphen joins the parts of one
  code while a dash between two numbers separates them; only one value of two overlapping ones
  can win the resolution, so the other is sent in part. Cost: long numbers grouped in threes
  often hold a valid Spanish number; texts made of digit groups take up to about 1.5 s more per
  40,000 characters.

### Documentation

- `docs/usage.md` §6.1: a bullet for phone numbers: found next to other numbers, before or
  after them, joined by spaces, `) ` or a dash (`+34 612 345 678 4111 1111 1111 1111`), the
  longest phone number at each place; a long number grouped in threes may hold one
  (`13.712.345.678` becomes `13.[PHONE_1]`). The sentence "Amounts and dates are never
  replaced" gets the exception: an amount whose digits, or nine of them in a row, form a valid
  phone number of a configured region. The paragraph on hyphens: a dash between a card or an
  SSN and another number separates them (`612 345 678–4111 1111 1111 1111`); a hyphen makes
  them part of a longer number. A sentence: two values whose spans overlap become one
  placeholder of the type that would have won (`[CREDIT_CARD_1]` for a phone number and a card
  that a card candidate straddles).
- `docs/threat-model.md` risk 1: a phone number next to another number is found; still sent: a
  card or an SSN joined to another number by a hyphen, and one written with dashes inside and
  joined to another number by a dash.
- Backlog §9: a note on this slice with the reproduction's numbers; still open: a card or an
  SSN joined to another number by a hyphen.
- `CHANGELOG.md`, under `Unreleased`: `Fixed`, a phone number next to another number was
  forwarded (examples); a card or an SSN joined to another number by a dash was forwarded (a
  regression of 0.15.0); two values whose spans overlapped could be sent in part. `Changed`,
  long numbers grouped in threes may lose nine digits to a `PHONE` placeholder; overlapping
  values become one placeholder.

## Tests

Synthetic values only: the values of the reproduction, fictional US numbers (555-0100 to
555-0199), UK numbers from the drama range (020 7946 0xxx) and the test card numbers.

### Changed by this slice

Decided with the maintainer (decision 2). Nothing else may change.

- `tests/detectors/test_rules.py`:
  `test_a_card_or_an_ssn_next_to_a_hyphen_and_a_digit_is_not_found` loses its dash cases
  (`Batch 2024–4111111111111111`, `SSN: 078051120–5`), which move to a new test that
  finds them; `Ref 078–05–1120–5` stays (see the dash reading).
- `tests/detectors/test_rules.py`:
  `test_a_hyphen_minus_replaced_by_a_hyphen_or_a_dash_keeps_the_spans` keeps its hyphen half as
  it is; its dash half checks that every span of the rules for numbers found with `-` is still
  found with the dashes, since a dash may also separate two values.

### New tests

`detectors/test_rules.py`

- A phone number followed by another number, for each phone number of the reproduction, each
  neighbour and each way of the table that loses it on `main`, is found with exactly its own
  offsets; preceded by one, too.
- A national number between two numbers (`12 612 345 678 99`), two phone numbers joined by a
  space (`612 345 678 912 345 678`), and a number written with its country code without a plus
  sign before a card (`34 612 345 678 4111 1111 1111 1111`) are found.
- A run the matcher reads whole gives one span, as on `main`.
- `612 345 678–100234` gives both the matcher's `678–100234` and the window's `612 345 678`.
- A number the matcher finds after a slash starts at its first digit, not at the space before
  it; a phone number leaves out the opening brackets it does not close (`(612 345 678)`,
  `((415) 555-0123)`), and keeps those it closes (added while implementing).
- The longest window wins where a shorter one is also a phone number.
- A run glued to a letter on its left (`Ref612 345 678 4111 1111 1111 1111`) gives no phone
  number; a national number grouped against its country's format next to a number
  (`415 55 52 671 3`, region `US`) gives none.
- `13.712.345.678` gives `712.345.678` (decision 1); `Pages 12–34`, `2019–2024` and
  `2026 12 05 08 30` give nothing.
- For every supported region with a digit-count filter, the national number, the number after
  the national prefix and the number after the country code of each of the region's example
  numbers (`phonenumbers.example_number_for_type`, every type) pass the filter.
- Linear time: `"1 " * 10_000`, `"1-" * 10_000`, `"1–" * 10_000`, `"12 " * 10_000` and
  `"612 345 678 " * 3_000` with `PHONE` on take under the bound of the adversarial test (sizes
  halved while implementing, to keep a margin on the slower CI runner under coverage).
- A card or an SSN joined to another number by an en dash, an em dash or a minus sign, on either
  side, is found (`612 345 678–4111 1111 1111 1111`, `4111 1111 1111 1111—612 345 678`,
  `612 345 678−078-05-1120`, `Batch 2024–4111111111111111`, `SSN: 078051120–5`); with a
  hyphen it is not (unchanged).
- A card written with dashes between its groups, an IBAN with dashes and a DNI with a dash
  before its letter give one span each.
- A card that starts inside an accepted card candidate and goes on after it is reported too;
  a candidate inside an accepted one that ends before it is not.

`test_resolve.py`

- `merge_overlaps`: two overlapping members become one span typed as the higher-scored; a chain
  of three becomes one; members that only touch stay apart; a non-member between two members
  does not join them and is returned unchanged; a single member is returned unchanged; the link
  stays when the anchor covers the group and is dropped otherwise.
- property: the result does not depend on the input order, its members do not overlap one
  another, and every position covered by a member of the input is covered by a member of the
  result.

`test_engine.py`

- `+43 1 234 5678 4111 1111 1111 1111` pseudonymises with no digit left; `Ref 782-77-8477 on
  file` gives `Ref [NATIONAL_ID_1] on file` as on `main`, and `Ref (782-77-8477) on file` gives
  `Ref ([NATIONAL_ID_1]) on file` (added while implementing); `+34 612 345 678 4111 1111 1111 1111`
  gives `[PHONE_1] [CREDIT_CARD_1]`; each restores.
- A dictionary term overlapping a phone number is resolved as today (the merge takes rule spans
  only).
- property: a text built from the reproduction's phone numbers and neighbours, joined by any
  of the ways of the table but a hyphen next to a card or an SSN, pseudonymises with no digit of
  a phone number, a card, an SSN or a DNI left, and restores to the text (with dashes and
  no-break spaces read as keys read them).
- property: the same with invisible characters inserted anywhere (added while implementing).

`tests/proxy/test_app_adjacent_numbers.py`, both routes:

- Each way of the table for each phone number and neighbour, as a tool result and pasted: the
  phone number does not reach the upstream, nor does the card, the SSN or the DNI, and the
  answer restores the text; but the card and the SSN joined by a hyphen, which are recorded as
  forwarded.
- `ml`-marked: a few ways with the ML layer on give the same.

Mutation: in turn, drop the window search; try windows shortest first; drop the leading plus
signs and brackets from windows; pass a line break as the context on both sides; drop the
country code from the filter's digit counts; drop the dash reading; let the card scan go on
after the accepted candidate; report cards inside cards that end before; drop the merge; merge
spans of every layer; keep the leading space or the unclosed opening bracket of a match (added
while implementing). Confirm that a test fails each time.

## Acceptance checklist

- [ ] Every way of the reproduction table is replaced on both routes, as a tool result and
      pasted, with and without ML, but the requests left on purpose (record the counts in the
      pull request).
- [ ] Every existing test passes, but the two listed under "Changed by this slice", which
      change as listed; `main`'s tests run against the new code fail exactly those.
- [ ] The evaluation reports are identical to `main`'s.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, usage, threat model, plan README, backlog §9 and CHANGELOG are updated in
      the same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- A card or an SSN joined to another number by a hyphen (`612 345 678-4111 1111 1111 1111`),
  read as part of a longer number (slice 30, decision 4).
- A value written with dashes inside it and joined to another number by a dash
  (`078–05–1120–5`).
- Telling a long amount from a number that holds a phone number.
- Phone numbers written with letters (`1-800-FLOWERS`) or in regions that are not configured.
