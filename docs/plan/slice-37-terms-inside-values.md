# Slice 37: a dictionary term inside an email, a secret or an IBAN

## Goal

The gateway replaces an email address, a secret or an IBAN whole when a dictionary term stands
inside it. A dictionary span outranks a rule span (priority 80 against 60), and a span that
partly overlaps an accepted one is dropped whole (architecture §3.3), so a term inside a value
wins and the rest of the value is forwarded: with `ACME` in the dictionary,
`juan.perez@acme.example.com` is sent as `juan.perez@[ORG_1].example.com`; a private key whose
base64 holds `+ACME/` is sent but that word; `sk-proj-ACME-…` is sent but `ACME`; and
`GB82 WEST 1234 5698 7654 32`, with `West` in the dictionary, is sent but `WEST`. A company's
name is a common dictionary term and the common domain of its people's addresses, so the first
case is the everyday one. Found by the security review of slice 36, whose `+` between the words of
a term widens it (`project+falcon@ops.example.org`).

After this slice an email, a secret or an IBAN that a dictionary term (or any span of a higher
layer) cuts absorbs it, as a URL absorbs what overlaps it since slice 25: the whole value is
replaced as an email, a secret or an IBAN. A term that covers the whole value still wins, so an
address the operator lists as a person, or as an alias of one, keeps its type and its variant.

Measured below: the leak probe's new `term-inside-email-or-secret` candidate forwards the value in
40 of 40 requests on `main` (slice 35), with or without the ML layer; the prototype forwards
none.

## Depends on

Slice 35 (merged, not yet released). Every earlier slice is merged. Slice 36 (specified, not
merged) is rebased on this one (decision taken with the maintainer on 2026-12-08).

## Decisions taken with the maintainer before implementation (2026-12-08)

1. **Slice 37 before slice 36.** The leak exists on `main` and slice 36 widens it, so this slice
   is merged first, and slice 36 is rebased on it with a test for `project+falcon@…`. Rejected:
   merging slice 36 first, which would put a known new leak path on `main` for a cycle; one pull
   request for both, which mixes two themes.
2. **An email, a secret and an IBAN absorb.** These are the rule types whose value holds words a
   term can match. Rejected: the email and the secret alone, which leave `GB82 WEST …`; every rule
   type, whose other values hold no word (cards, phone numbers, Spanish identifiers, IP
   addresses) and whose overlaps slice 32 already merges.
3. **A term that covers the whole value wins.** When the span that would win the group covers
   the whole group, nothing is absorbed and nothing leaks: an address listed as a `PERSON`, or as
   an alias of one, keeps that type and its variant (`[PERSON_1_B]`). Rejected: always absorbing,
   as a URL does, which would turn such an address into `[EMAIL_1]` and change
   `test_dictionary_beats_rules_on_overlap`.

## Decisions taken with the maintainer after the security review (2026-12-08)

4. **A span of the value's own type inside it is absorbed too.** The winner is compared with the
   lowest-ranked span of the type in the group, not with the first: a dictionary term typed
   `EMAIL` or `SECRET` inside a rule value of that type (`quintanova.example.com` as `EMAIL` in
   `ana.ortiz@quintanova.example.com`) is the group's winner and its first span of the type, so
   comparing with the first left the local part to be sent. Rejected: leaving it as on `main`.
5. **An absorbed span stays an entity, without an occurrence.** A dictionary term (or literal)
   that a value absorbs is recorded in the mapping, numbered in the order of the text, audited
   and propagated, but replaced only as part of the value around it, as a name token can be an
   entity without an occurrence (architecture §4.3). On `main` the term was an entity, so the
   audit rejected a request that sent it alone in a field the gateway does not read; without
   this, the branch would forward that request. Rejected: accepting it, as a URL has done since
   slice 25.

## Decisions made while writing this spec

These follow from the decisions above or from the existing contracts. They are binding.

- **Absorbed only when cut by a higher layer.** `resolve.absorb_overlaps` gets a keyword-only
  `only_when_cut: bool = False`. With it, a group of overlapping spans that holds a span of the
  type is replaced by one span of that type over the group only when the group's first span in
  resolution order has a higher priority than one of the group's spans of the type (decision 4),
  and does not cover the whole group. Every other group is returned as it is: a group the value
  would win anyway, a group whose winner covers it, and a group of rule spans only, which
  `merge_overlaps` still merges as slice 32 decided. With `only_when_cut=False` the function is
  what it is today, so a URL absorbs as before.
- **The engine.** After the URL groups, the engine absorbs, in this order, the groups of `SECRET`,
  `EMAIL` and `IBAN` with `only_when_cut=True`, then merges the rule spans of numbers and resolves
  the overlaps (§3.3). A URL that holds an email or a secret has absorbed it already.
- **The span over a group** is built as for a URL: the score, source and priority of the group's
  first span of the type, and its link only when it covers the group.
- **The absorbed term** (decision 5). Inside the value it is part of the value's surface. It is
  also an entity of its own, assigned where it starts among the text's spans (after a resolved
  span that starts at the same place), so `ana.ortiz@quintanova.example.com and Globex, then
  Quintanova` gives `[EMAIL_1] and [ORG_2], then [ORG_1]`, as numbering on `main` would.
  `_detect` returns the resolved spans and these spans: those of a higher layer than the rules
  that the `SECRET`, `EMAIL` and `IBAN` passes removed.
- **Propagation, name linking and the audit** do not change: they come after resolution, skip a
  range that a resolved span covers, audit the surface of the value, now the whole address, and
  search for the absorbed term as for any entity.
- **What stays as written.** A term that cuts a card, a phone number, a Spanish identifier or an
  IP address (none holds a word); a term inside a URL with `URL` disabled (the URL is no span).
- **Cost.** Three more linear passes over the spans of a text.
- **No text in errors or logs.** Nothing new raises or logs.

## Found while specifying (prototype of 2026-12-08, branch `proto-37`, synthetic data)

Reproduction through the gateway with the leak probe (`tools/leak_probe.py
term-inside-email-or-secret`), whose dictionary gains a third synthetic term, `Quintanova`
(`ORG`), one word so that it can stand inside an address or a key. Five forms, `Write to
ana.ortiz@quintanova.example.com today.`, `Write to ana.ortiz+quintanova@example.org today.`,
`Write to quintanova-ana.ortiz@example.org today.`, a PEM private key whose base64 holds
`+Quintanova/`, and an `sk-` token holding `-Quintanova-`, each in eight places on both routes
(pasted, as a tool result, as OpenAI tool-call arguments and metadata, as an Anthropic tool input
and input examples), with the same values without the term as controls. A value counted as
forwarded when the upstream body still held the local part `ana.ortiz`, a run of the key's base64
or a run of the token.

| Place | `main` | `main` with ML | Prototype | Prototype with ML |
|---|---|---|---|---|
| OpenAI user message | 5 of 5 | 5 of 5 | 0 | 0 |
| Anthropic user message | 5 | 5 | 0 | 0 |
| OpenAI tool result | 5 | 5 | 0 | 0 |
| Anthropic tool result | 5 | 5 | 0 | 0 |
| OpenAI tool-call arguments | 5 | 5 | 0 | 0 |
| OpenAI metadata | 5 | 5 | 0 | 0 |
| Anthropic tool input | 5 | 5 | 0 | 0 |
| Anthropic input examples | 5 | 5 | 0 | 0 |
| **Total** | **40 of 40** | **40 of 40** | **0** | **0** |

No control leaks on either tree. The ML layer changes nothing: its spans rank below both the
rules and the dictionary.

Other findings:

- **IBAN.** `IBAN GB82 WEST 1234 5698 7654 32 ok`, with `West` (`ORG`) in the dictionary, gives
  `IBAN GB82 [ORG_1] 1234 5698 7654 32 ok` on `main` and `IBAN [IBAN_1] ok` on the prototype.
- **The other candidates** of the probe give the counts they give on `main` with the third term
  in the dictionary.
- **The existing suite** passes whole on the prototype once a term that covers the value wins
  (decision 3); with every group absorbed, `test_dictionary_beats_rules_on_overlap` fails. A run
  of the property tests of the resolution, the engine, the proxy invariants, the audit and the
  rules at 2,000 examples each finds nothing more.
- **The evaluation corpora** give identical reports with the rules (no dictionary of the
  corpora holds a word of an address there).

## Decisions made while implementing

None changes the specification. Recorded for the pull request:

- **Found by the security review: decisions 4 and 5** above. The first version compared the
  winner with the group's first span of the type and dropped the absorbed spans; the property of
  `tests/test_resolve.py` now states the lowest-ranked span, and tests cover a term of the value's
  own type, the audit of an absorbed term (also through the gateway) and its numbering.
- **Other review notes**: a test of a term with digits that cuts a phone number beside the card;
  the threat model names that gap (risk 1); the `Pseudonymizer` docstring names the new groups;
  architecture §4.3 step 1 names the groups and the absorbed spans step 2 keeps.
- **Recorded, not changed (second review)**: an absorbed entity's number shows the provider that
  the value held it (`[EMAIL_1] and [ORG_2], then [ORG_1]`: `[ORG_1]` came first, unseen, so it
  was inside the address), which reveals less than `main` (`ana.ortiz@[ORG_1].example.com`);
  threat model risk 7 says so. An ML span, or a rule span of another type, that a cut group
  absorbs is neither an occurrence nor an entity: its text is replaced as part of the value, and
  only the audit of unread fields stops searching for it. A term inside a URL is not kept as an
  entity either (slice 25; backlog §9).
- A group whose only higher-ranked span is another rule value (an email and a card) is still left
  to the resolution and to the merging of numbers, as on `main`.
- **Mutation: 12 of 12 killed** on the final code, once
  `test_a_value_absorbed_with_a_term_that_sticks_out_leaves_no_entity_of_its_own` was added: with
  absorbed spans of any priority, the address whose span a term widened (`ana@example.com Corp`
  with the term `example.com Corp`) became an entity of its own too, and the next address got
  `[EMAIL_3]`.
- **Cost**: 40,000 characters of addresses that each hold a term take 0.03 s through the engine
  with the dictionary and the rules.

## Dependencies to add

None.

## Files

| File | Action |
|---|---|
| `src/aliasgate/resolve.py` | change: `only_when_cut` |
| `src/aliasgate/engine.py` | change: absorb `SECRET`, `EMAIL` and `IBAN` groups |
| `tools/leak_probe.py`, `.claude/skills/slice/SKILL.md` | change: the third term, the candidate |
| `tests/test_resolve.py`, `tests/test_engine.py` | change: new tests |
| `tests/proxy/test_app_terms_inside_values.py` | create |
| `docs/architecture.md` | change: §3.3, §4.3 steps 1 and 2, §10 |
| `docs/usage.md` | change: §5 (the dictionary beats rules, but inside a value) |
| `docs/threat-model.md` | change: risk 1 (a term with digits that cuts a number), risk 7 |
| `docs/plan/README.md`, `docs/plan/backlog.md`, `README.md` | change: status, backlog §9 |
| `CHANGELOG.md` | change: `Unreleased` entry |

Nothing else changes.

## Specification

### Resolution (`resolve.py`)

- `absorb_overlaps(spans, entity_type, *, only_when_cut=False)` as above; its docstring says what
  `only_when_cut` keeps. The group's winner is its first span in the order of §3.3 step 2.

### Engine (`engine.py`)

- After `absorb_overlaps(kept, URL)`, `absorb_overlaps(…, SECRET, only_when_cut=True)`, then
  `EMAIL`, then `IBAN`, then `merge_overlaps` and `resolve_overlaps` as today.

### Architecture (`docs/architecture.md`)

- §3.3 step 1: after the URL paragraph, a paragraph: then (slice 37) each group that holds a
  `SECRET`, an `EMAIL` or an `IBAN` span and whose first span in the order of step 2 has a higher
  priority than one of the group's spans of that type, and does not cover the whole group, becomes
  one span of that type over the group, built as a URL group; a dictionary term inside an address,
  a key or an IBAN (`juan.perez@acme.example.com` with `ACME`) would otherwise win, and the rest
  of the value would be forwarded; a term that covers the whole value keeps it. The last
  paragraph names the groups of slice 37.
- §10, a new row. Decision: an email, a secret or an IBAN that a span of a higher layer cuts
  absorbs it; a span that covers the whole value wins (slice 37). Rejected: the email and the
  secret alone; every rule type; always absorbing. Reason: the reproduction forwarded 40 of 40
  requests, the prototype none; these are the values that hold words; a term that covers the value
  forwards nothing and keeps the operator's type and alias variant; the other rule values hold no
  word and their overlaps are merged since slice 32.

### Documentation

- `docs/usage.md` §5, the paragraph on dictionary terms: "a dictionary match also beats a rule or
  the ML model on the same text" gains: "but a term inside an email address, a secret or an IBAN
  is replaced with it, as the value (`juan.perez@acme.example.com` becomes `[EMAIL_1]` with
  `ACME` in the dictionary); a term that is the whole address keeps its own type".
- Backlog §9: a note on this slice, with the reproduction's numbers; still open: a term that cuts
  a value of another type, when it holds digits.
- `CHANGELOG.md`, under `Unreleased`: `Fixed`, an email address, a private key or token, or an
  IBAN with a dictionary term inside it was forwarded but the term (examples).
- `.claude/skills/slice/SKILL.md`: the probe's dictionary holds three synthetic terms.

## Tests

Synthetic values only: the values of the reproduction, `example.com` and `example.org`, secrets
built at run time.

### Changed by this slice

None.

### New tests

`tests/test_resolve.py`

- With `only_when_cut`: a dictionary span inside an email span gives one email span over the
  group, with the email's score, source and priority; a dictionary span that starts before the
  email and ends inside it gives one email span over both; a dictionary span equal to the email,
  or covering more, leaves the group as it is; a group of an email and a card span (no higher
  layer) is left as it is; without `only_when_cut`, the same groups are absorbed as today.
- property: for any spans, `absorb_overlaps(…, only_when_cut=True)` returns spans of the input
  or spans of the type over a group, every input range stays covered by an output span, and a
  group it leaves unchanged is one whose winner covers it, outranks no span of the type, or holds
  none.

`tests/test_engine.py`

- Each form of the reproduction, and `IBAN GB82 WEST 1234 5698 7654 32 ok` with `West`, is
  replaced whole as the value's type and restores as written.
- `ana.ortiz@quintanova.example.com` and `Quintanova` alone in one request give `[EMAIL_1]` and
  `[ORG_1]`.
- An address listed as a `PERSON` term keeps `[PERSON_1]`, and as an alias of a person keeps the
  alias variant (`[PERSON_1_B]`).
- A term that cuts a card or a phone number gives what it gives today.
- A term of the value's own type inside it (`quintanova.example.com` as `EMAIL`, `Quintanova` as
  `SECRET` inside an `sk-` token) is absorbed too (decision 4).
- An absorbed term is an entity: the audit reports it alone in an unread field, and it takes its
  number in the order of the text (decision 5).

`tests/proxy/test_app_terms_inside_values.py`, both routes:

- Each form of the reproduction, as a tool result and pasted: no fragment of the value reaches
  the upstream, and the answer restores it as written.
- The audit: an unknown top-level `x_note` holding the address with the term, with the address
  in the user message, is rejected with 500 `leak_audit_failed`.
- The audit: an unknown top-level `x_note` holding the absorbed term alone, with the address in
  the user message, is rejected with 500 `leak_audit_failed` (decision 5).
- `ml`-marked, with the ML layer on: the forms do not reach the upstream.

Mutation: in turn, drop each of `SECRET`, `EMAIL` and `IBAN` from the engine's loop; absorb every
group (`only_when_cut=False` in the loop); drop the coverage test (absorb a group whose winner
covers it); drop the priority test (absorb a group of rule spans only); compare the winner with the
group's first span of the type instead of its lowest-ranked one; keep the winner's link when it
does not cover the group; drop the absorbed spans instead of returning them as entities. Confirm
that a test fails each time.

## Acceptance checklist

- [ ] The leak probe's `term-inside-email-or-secret` candidate forwards no value on both routes,
      with and without ML, and every other candidate gives the counts of `main` (record them in
      the pull request).
- [ ] Every existing test passes; `main`'s tests run against the new code pass.
- [ ] The six evaluation reports are identical to `main`'s.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, usage, plan README, backlog §9 and CHANGELOG are updated in the same pull
      request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- A term that cuts a card, a phone number, a Spanish identifier or an IP address.
- Changing how a URL absorbs (slice 25), including a term that covers a whole URL.
- Slice 36's `+` forms, tested after the rebase.
