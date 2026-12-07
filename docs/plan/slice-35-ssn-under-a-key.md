# Slice 35: a US SSN without hyphens as the value of a key that names it

## Goal

The gateway finds a US SSN written without hyphens (`078051120`, `078 05 1120`, or the JSON
number `219099999`) when it is the value of an object key that names an SSN: tool-call arguments
`{"ssn": "078051120"}`, a tool input `{"customer": {"socialSecurityNumber": "078051120"}}`, input
examples, request metadata. Nine digits without hyphens are an SSN only in a text that names an
SSN keyword (slice 25), and a key and its value are two slots, so the value alone names nothing
and is forwarded: every such value of the reproduction below, with or without the ML layer.
Agents hit this case all the time: a tool that looks a customer up by SSN takes it without
hyphens, and the call comes back in the history of the next request. Backlog §9 noted the gap
after slice 25.

After this slice the dialect reports, for each value it reads inside an object, the key of the
member that holds it, and the rules read a plausible nine-digit SSN in a value whose key names
an SSN. Nothing else changes: a value under any other key, a text that names no keyword, and the
values of a tool schema (`default`, `examples`, `enum`, `const`) read as today.

Measured below: a reproduction through the gateway forwards the value in all 574 requests on
`main` (slice 34), with and without the ML layer; the prototype forwards 42, all of them in tool
schemas, which this slice leaves.

## Depends on

Slice 34 (merged, released in 0.17.0). Every earlier slice is merged.

## Decisions taken with the maintainer before implementation (2026-12-07)

1. **The key of a value is the context.** The dialect tells the engine the key each value is
   stored under, and the rules accept nine digits as an SSN in a value whose key names an SSN.
   Rejected: a request-wide keyword, where any text or key of the request that names an SSN makes
   every plausible nine-digit number of the request an SSN. It needs no dialect change, but an
   agent whose tool schema has an `ssn` property would treat every nine-digit number of every
   conversation as an SSN.
2. **A key names an SSN by its words.** It holds an SSN keyword as a text would (`SSN`, `SSNs`,
   `SS#`, `social security`), or its words, split at punctuation and where the case changes, hold
   `ssn`, `ssns`, or `social` followed by `security`: `ssn`, `SSN`, `customer_ssn`,
   `customerSSN`, `ssnNumber`, `social_security_number`, `socialSecurityNumber`,
   `Social Security Number`, `SSN#`. Rejected: also the keys of a taxpayer number (`tin`, `itin`,
   `tax_id`, `taxpayer_id`), since a TIN is also an EIN, and an ITIN starts with a 9, which the
   SSN check rejects anyway; only exact keys, which leave out `customer_ssn` and
   `socialSecurityNumber`.
3. **The key that counts is that of the member holding the value**, also through lists:
   `{"ssns": ["078051120"]}` and `{"people": [{"ssn": "078051120"}]}`. Rejected: any key above the
   value, which also reads `{"ssn": {"value": "078051120"}}` but makes every nine-digit number
   under an object named like an SSN one.
4. **Tool schemas are out of scope.** The `default`, `examples`, `enum` and `const` of a property
   named like an SSN stay as today (42 requests of the reproduction): an example a tool's author
   writes is rarely real data, and the schema walk would have to carry the property's name
   through `items`, `anyOf` and the other subschema keywords. Backlog §9 keeps them.

## Decisions made while writing this spec

These follow from the decisions above or from the existing contracts. They are binding.

- **A keyed detector.** `types.py` gets an optional protocol that a detector may implement:

  ```python
  @runtime_checkable
  class KeyedDetector(Detector, Protocol):
      """A detector that also reads the key a text is stored under, when it has one."""

      def detect_keyed(self, text: str, key: str) -> list[Span]: ...
  ```

  Only `RuleDetector` implements it. The `Detector` protocol, the dictionary, the literal and the
  ML detectors and the detection cache do not change.
- **The rules.** `rules.names_ssn(key: str) -> bool` says whether a key names an SSN (decision
  2); the words of a key are the matches of `[A-Z]+s(?![a-z])|[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+`
  (changed while implementing, below).
  `RuleDetector.detect_keyed(text, key)` returns the spans of `detect(text)`, plus the bare SSNs
  of the text when NATIONAL_ID is enabled and `names_ssn(key)`; it reads the text exactly as
  `detect` does (spaces, hyphens, dashes, both readings).
- **The engine.** `Pseudonymizer.pseudonymize` and `analyze` take one more keyword,
  `keys: abc.Mapping[int, str]`, empty by default: the key each text is stored under, by index.
  An index outside the texts raises `ValueError` ("keys must be indexes of the texts"), whose
  message holds no text. For a text with a key, every detector that implements `KeyedDetector`
  runs `detect_keyed(text, key)` on both forms of the text (architecture §4.6); every other
  detector runs `detect`. Everything after detection treats every text alike, so a value found
  under a key is also replaced where it appears elsewhere in the request (propagation). With no
  keys, the output is the one the engine gives today.
- **The dialects.** `Slot` gets one more field, `key: str | None = None`: for a value slot of an
  object member, the member's key as the request writes it (before keys are renamed); for an
  item of a list, the key of the member that holds the list, through nested lists; `None` for a
  key slot, for a list that no member holds, and for every other slot. Only
  `base.slots_for_keys_and_strings` sets it, so the values that get a key are those of tool-call
  arguments (OpenAI), tool inputs and input examples (Anthropic), and metadata (OpenAI). Schema
  values, descriptions, message texts and tool results get none (decision 4).
  `PreparedRequest.keys() -> dict[int, str]` returns the key of every slot that has one, by slot
  index.
- **The proxy** passes `keys=prepared.keys()` to `pseudonymize`.
- **What stays as written.** A nine-digit number under a key that names no SSN (`order_id`,
  `account`, `zip`, `id`, `tax_id`, `tin`, `ss_number`, `session`), under an object named like an
  SSN (`{"ssn": {"value": …}}`), in a text that names no keyword, and in a tool schema.
- **The audit** does not change: it searches the surfaces of detected values, and a value found
  under a key is one.
- **Cost.** `names_ssn` reads each key once per value it holds; the bare SSN search runs only on
  the values of a key that names an SSN, as it runs today on a text that names a keyword.
- **No text in errors or logs.** The one new error holds no text; keys are request content and
  are never logged (the request log counts slots only).

## Found while specifying (prototype of 2026-12-07, outside the repository, synthetic data)

Reproduction through the gateway, in process, with mocked upstreams, on both routes. A dictionary
held `Ana María López` (`PERSON`) and `Logística Norte Sur S.L.` (`ORG`); the rules had their
defaults. The SSN `078051120`, written bare, with spaces (`078 05 1120`), with hyphens
(`078-05-1120`, the control) and as the JSON number `219099999`, was the value of 14 keys that
name an SSN (decision 2) in four shapes: flat (`{"ssn": …}`), nested
(`{"customer": {"name": "x", "ssn": …}}`), in a list (`{"ssns": [… , "x"]}`) and in an object of
a list (`{"people": [{"ssn": …}]}`). Each was sent as OpenAI tool-call arguments in the history,
as an Anthropic `tool_use` input, as an Anthropic tool's `input_examples`, as OpenAI `metadata`
(flat string values only, as the API takes) and as the `examples` and `default` of a property of
that name in an OpenAI tool schema. A value counted as forwarded when the upstream body, every
string and number of it read with JSON escapes and character references decoded, NFKC and with
every whitespace, hyphen and dash removed, still held its digits.

| Place | `main` | `main` with ML | Prototype | Prototype with ML |
|---|---|---|---|---|
| OpenAI tool-call arguments | 168 of 168 | 168 of 168 | 0 | 0 |
| Anthropic `tool_use` input | 168 of 168 | 168 of 168 | 0 | 0 |
| Anthropic `input_examples` | 168 of 168 | 168 of 168 | 0 | 0 |
| OpenAI `metadata` | 28 of 28 | 28 of 28 | 0 | 0 |
| Tool schema `examples` and `default` (decision 4) | 42 of 42 | 42 of 42 | 42 | 42 |
| **Total** | **574 of 574** | **574 of 574** | **42** | **42** |

The counts leave out the hyphenated control, which every place replaces on `main` and on the
prototype (182 requests). The ML layer finds none of these values: it does not read label slots,
and a value alone is nine digits.

Other findings:

- **Keys that name no SSN.** The same values under eight other keys (`order_id`, `account`,
  `zip`, `id`, `tax_id`, `tin`, `ss_number`, `session`) are forwarded on `main` and on the
  prototype alike (328 requests), and the hyphenated control is replaced under all of them: the
  prototype replaces nothing new outside the keys of decision 2.
- **The existing suite.** 5917 of 5919 tests pass on the prototype; the 2 that fail are the slice
  26 tests listed under "Changed by this slice", which recorded this gap. A run of the property
  tests of the dialects, the proxy invariants, the rules and the engine at 2,000 examples each
  finds nothing more.
- **The evaluation corpora** go through `analyze` without keys, so the six evaluation reports
  cannot change.
- **Restoration.** `{"ssn": "078051120"}` is sent as `{"ssn": "[NATIONAL_ID_1]"}`, and an answer
  that calls the tool with `{"ssn": "[NATIONAL_ID_1]"}` gets the SSN back. The same SSN written in
  the user message without a keyword gets the same placeholder, by propagation.
- **Not prototyped:** the request-wide keyword of decision 1.

## Decisions made while implementing

None changes a decision taken with the maintainer. Recorded for the pull request:

- **An acronym keeps its plural `s` in the words of a key.** The expression first written above,
  `[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+`, split `customerSSNs` into `customer`, `SS` and `Ns`, so
  that key named no SSN, against decision 2. The words are now the matches of
  `[A-Z]+s(?![a-z])|[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+` (`customerSSNs` gives `customer`,
  `SSNs`; `SSNNumber` still gives `SSN`, `Number`). Found by the mutant that drops `ssns`, which
  survived: no key of the reproduction needed it.
- **Three more keys in the rule tests**: `SS#`, which only the keyword search of `names_ssn`
  reads, and `customerSSNs`, `customerSsns` and `ssnsOnFile`, which only the word `ssns` reads.
- **Cost in the worst case**: `names_ssn` reads a key of 100,000 characters in a few
  milliseconds; `detect_keyed` costs what `detect` costs on the same text (the costliest known
  text of digit groups, `"1 " * 20_000`, 2.0 s either way).

## Dependencies to add

None.

## Files

| File | Action |
|---|---|
| `src/aliasgate/types.py` | change: `KeyedDetector` |
| `src/aliasgate/detectors/rules.py` | change: `names_ssn`, `detect_keyed` |
| `src/aliasgate/engine.py` | change: `keys` |
| `src/aliasgate/dialects/base.py` | change: `Slot.key`, `PreparedRequest.keys()`, keys in `slots_for_keys_and_strings` |
| `src/aliasgate/proxy/app.py` | change: pass `keys` |
| `tests/proxy/test_app_ssn_keys.py` | create |
| `tests/detectors/test_rules.py`, `tests/test_engine.py`, `tests/dialects/test_base.py`, `tests/dialects/test_openai_chat.py`, `tests/dialects/test_anthropic_messages.py` | change: new tests |
| `tests/proxy/test_app.py`, `tests/proxy/test_app_anthropic.py`, `tests/eval/test_metrics.py` | change: the changed tests |
| `docs/architecture.md` | change: §3.1, §3.2, §4.1, §6, §10 |
| `docs/usage.md` | change: the SSN rule |
| `docs/threat-model.md` | change: risk 1 |
| `docs/plan/README.md`, `docs/plan/backlog.md`, `README.md` | change: status, backlog §9 |
| `CHANGELOG.md` | change: `Unreleased` entry |

Nothing else changes.

## Specification

Read architecture §3.1, §4.1 and §6 and slice 25's specification of the bare SSN before starting.

### Detectors (`types.py`, `detectors/rules.py`)

- `KeyedDetector` as above, after `Detector`, with `runtime_checkable`.
- `_KEY_WORD` and `names_ssn` compiled and defined once at module level, next to `_SSN_KEYWORD`.
- `RuleDetector.detect_keyed` and `detect` share one private method that takes whether the bare
  SSN rule runs: `detect` runs it when the text names a keyword, as today; `detect_keyed` also
  when `names_ssn(key)`. The class docstring says that a bare SSN is also reported in a value
  whose key names an SSN.

### Engine (`engine.py`)

- `keys` on `pseudonymize`, `analyze` and the private analysis, after `tool_names`, with an
  immutable empty default; the index check next to that of `labels`.
- `_detect` and `_run` take the text's key (`None` for none); `_run` calls `detect_keyed` on a
  `KeyedDetector` when the key is not `None`, `detect` otherwise. The class docstring says what a
  key does.

### Dialects (`dialects/base.py`) and proxy

- `Slot.key` as above; its docstring says what it holds.
- `_object_steps` sets the member's key on its value and number slots and hands it to a list it
  holds; `_list_steps` takes the key that holds the list and sets it on its string and number
  slots and on the lists inside it. An object inside a list starts over with its own members.
- `PreparedRequest.keys()` as above.
- `slots_for_keys_and_strings`'s docstring says which slots get a key.
- `proxy/app.py` passes `keys=prepared.keys()`.

### Architecture (`docs/architecture.md`)

- §3.1: the optional `KeyedDetector` protocol after `Detector`, and that only the rules implement
  it.
- §3.2, after the paragraph on hyphens and dashes: nine digits without hyphens are an SSN in a
  text that names an SSN keyword (slice 25), and in a value whose key names one (slice 35), with
  the key's words of decision 2.
- §4.1: `keys` in the signatures of `pseudonymize` and `analyze`, and a paragraph: the key each
  text is stored under, by index, as the dialect reports it; detectors that implement
  `KeyedDetector` read it on both forms of the text; an index outside the texts raises
  `ValueError` without text; with no keys the output is as before; the evaluation harness,
  `aliasgate demo` and `aliasgate check` pass none.
- §6: `key: str | None = None` in the `Slot` block, `keys()` in the `PreparedRequest` block, and a
  sentence on which slots get a key.
- §10, a new row. Decision: the dialect reports the key of each value inside an object, and the
  rules read a bare SSN in a value whose key names an SSN (slice 35). Rejected: a request-wide
  keyword; taxpayer-number keys; only exact keys; any key above the value. Reason: the key is the
  context a reader sees; a request-wide keyword would turn every nine-digit number of an agent
  with an `ssn` property into an SSN.

### Documentation

- `docs/usage.md`, the US SSN item: without hyphens, in a text that names a keyword, or as the
  value of an object key that names an SSN (`ssn`, `customer_ssn`, `socialSecurityNumber`,
  `Social Security Number`), also in a list under such a key, in tool-call arguments, tool
  inputs, input examples and metadata; the last sentence ("a bare number as the value of an
  `ssn` key in tool-call arguments is not found") is replaced by what stays: under any other key,
  under an object named like an SSN, and in the `examples`, `default`, `enum` and `const` of a
  tool schema.
- `docs/threat-model.md` risk 1: a sentence that a US SSN without hyphens is found in a text that
  names a keyword and as the value of a key that names one, and that it is still sent elsewhere,
  in the examples of a tool schema among others.
- Backlog §9: a note on this slice, with the reproduction's numbers; the open item becomes a US
  SSN without hyphens in a text that names no keyword, under a key that names none, or in a tool
  schema's `examples`, `default`, `enum` or `const`.
- `CHANGELOG.md`, under `Unreleased`: `Fixed`, a US SSN without hyphens as the value of a key that
  names it was forwarded (examples: tool-call arguments, a tool input, metadata).

## Tests

Synthetic values only: the values of the reproduction, `example.com` and `example.org`.

### Changed by this slice

Decided with the maintainer (decision 1). Nothing else may change.

- `tests/proxy/test_app.py::test_numbers_holding_detected_values_in_tool_call_arguments_are_sent_as_placeholders`
  and
  `tests/proxy/test_app_anthropic.py::test_numbers_holding_detected_values_in_a_tool_use_input_are_sent_as_placeholders`:
  the `ssn` number of `_NUMBERS` (`219099999`) is now replaced; the expected arguments and input
  hold `"[NATIONAL_ID_1]"` for it, and its digits join the digits that must not reach the
  upstream. The comment or name that says the SSN is forwarded, if any, goes.
- `tests/eval/test_metrics.py::_TamperingPseudonymizer`: its `pseudonymize` override takes and
  passes on `keys`, so that it still overrides the method's signature; what the test asserts does
  not change.

### New tests

`tests/detectors/test_rules.py`

- `names_ssn` is true for each of the 14 keys of decision 2, and false for `order_id`, `account`,
  `zip`, `id`, `tax_id`, `tin`, `ss_number`, `session`, `classname`, `assn` and the empty key.
- `detect_keyed` finds the bare SSN, with and without spaces, under a key that names an SSN, and
  only the spans of `detect` under any other key; an implausible SSN (`000051120`, `666051120`,
  `900051120`) is not found under `ssn`; nothing bare is found when NATIONAL_ID is disabled; a
  value `ssn_last4` holding four digits gives nothing.
- property: for any text and any key, `detect_keyed(text, key)` holds every span of
  `detect(text)`; for a key that does not name an SSN, the two are equal.

`tests/test_engine.py`

- A text with the key `ssn` holding `078051120` is replaced as `NATIONAL_ID`; the same text with
  the key `order_id`, or with no key, is not.
- The same SSN in another text of the batch, written without keyword, gets the same placeholder
  (propagation).
- A key on a text written with full-width digits (`０７８０５１１２０`) is read on the decoded form.
- A detector that does not implement `KeyedDetector` runs `detect` on a keyed text.
- An index outside the texts raises `ValueError` whose message holds none of the texts.
- property: for any batch, `pseudonymize(texts)` and `pseudonymize(texts, keys={})` give the same
  texts and placeholders.

`tests/dialects/test_base.py`

- `slots_for_keys_and_strings` gives each value and number slot of an object member its key; each
  item of a list held by a member, through nested lists, that member's key; an object inside a
  list its own members' keys; and key slots and a top-level list's items `None`.
- `slots_for_json_strings`, `slots_for_key_strings` and `slots_for_schema_values` give slots
  without a key.
- `PreparedRequest.keys()` maps the index of every slot with a key to it, and nothing else.

`tests/dialects/test_openai_chat.py`, `tests/dialects/test_anthropic_messages.py`

- `prepare_request` reports the keys of tool-call arguments and metadata (OpenAI), of a tool input
  and of input examples (Anthropic), and none for message texts, tool results and schema values.

`tests/proxy/test_app_ssn_keys.py`, both routes:

- Each of the 14 keys of decision 2, each form (bare, with spaces, as a number where the place
  takes numbers) and each shape of the reproduction, in each place but tool schemas: the SSN does
  not reach the upstream.
- An answer calling the tool with the placeholder gets the SSN back.
- The same SSN in the user message without keyword gets the same placeholder.
- Under each of the eight keys that name no SSN, under an object named `ssn`, and in a tool
  schema's `examples` and `default`: the SSN is recorded as forwarded.
- The ML rows, `ml`-marked: a sample of the places with the ML layer on.

Mutation: in turn, do not pass `keys` from the proxy; ignore the key in `detect_keyed`; drop the
case split of `_KEY_WORD` (read the key lower-cased); drop the `social security` pair; drop
`ssns`; read the key only on the text as written, not on the decoded form; let list items not
take the key that holds the list; give number slots no key; let a key slot carry its own name as
key. Confirm that a test fails each time.

## Acceptance checklist

- [ ] Every place of the reproduction table but tool schemas is replaced on both routes, with and
      without ML (record the counts in the pull request).
- [ ] Every existing test passes, but the ones listed under "Changed by this slice", which change
      as listed; `main`'s tests run against the new code fail exactly those.
- [ ] The six evaluation reports are identical to `main`'s.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, usage, threat model, plan README, backlog §9 and CHANGELOG are updated in the
      same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- A US SSN without hyphens in a text that names no keyword, or under a key that names none.
- The keys of a taxpayer number (`tin`, `itin`, `tax_id`, `taxpayer_id`).
- A key above the member that holds the value (`{"ssn": {"value": …}}`).
- The `default`, `examples`, `enum` and `const` of a tool schema property (decision 4).
- Key context for other rules or for the ML layer.
