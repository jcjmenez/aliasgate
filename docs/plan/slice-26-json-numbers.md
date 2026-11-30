# Slice 26: JSON numbers

## Goal

A card or a phone number written as a JSON number is replaced like the same digits written as
a string. Today JSON numbers are never slots (slices 05, 08, 21, 22) and the leak audit reads
strings and keys only, so `{"card": 4111111111111111, "customer": 612345678}` reaches the
provider unchanged wherever a string would have been replaced:

- tool-call arguments in the history (OpenAI `tool_calls[].function.arguments` and the legacy
  `function_call.arguments`, Anthropic `tool_use` input);
- Anthropic tool `input_examples`;
- the `enum`, `const`, `default` and `examples` values of tool and output schemas.

Such numbers come from history that the client builds itself, for example a framework that
parses the restored arguments into typed objects and serialises them again, and from examples
and defaults the developer writes. Through the gateway the model only sees placeholders, so it
writes them as strings.

After this slice an integer, or a float with an integral value, in one of those places is a
label slot: the dictionary, the rules, propagation and name linking read its decimal text, and
a number holding a detected value leaves as the placeholder string
(`{"customer": "[PHONE_1]"}`). Every other number is forwarded as written. The leak audit also
searches every number of the body. Measured below: 13 of 15 synthetic requests leak a value
under v0.11.0, none with the prototype.

## Depends on

Slice 25 (v0.11.0 released). Every earlier slice is merged.

## Decisions taken with the maintainer before implementation (2026-11-30)

1. **A number holding a detected value becomes the placeholder string.** The slot's text is
   the number's decimal text; when the engine changes it, the number is replaced by the new
   text, a JSON string. A number whose text the engine leaves unchanged stays the same number.
   13 leaking requests become 0. The cost: the rules read a number as they read the same digits
   in a string, so about four in ten random 9- or 10-digit integers are taken for phone numbers
   and about one in ten 13- to 19-digit integers (millisecond timestamps, long ids) for cards,
   which pass the Luhn check by chance. Such an id then reaches the model as a placeholder and
   comes back as a string (decision 3). The same ids written as strings are replaced the same
   way today. Rejected: rejecting the request with a reason, which fails closed but, at those
   rates, would reject many requests that only carry ids or timestamps, and every later turn of
   the conversation, because the history is sent again.
2. **Integers and floats with an integral value are read; other floats never.** An integer is
   read as `str(value)`; a float with an integral value (`612345678.0`, which a pandas column
   with missing values produces) is read as the text of that integer, `612345678`. A float with
   a fraction, NaN and the infinities are never slots, and neither are booleans. Rejected:
   integers only, which forwards an integral float holding a phone number; and every number as
   JSON writes it, which reads the digits after the decimal point: 995 of 10,000 random floats
   became `0.[CREDIT_CARD_n]`, which would break vectors and coordinates.
3. **A placeholder comes back as a string.** Restoration does not change: when the model writes
   `"[PHONE_1]"` in a tool call of its answer, the client gets `"612345678"`, a string, even
   where the request held the number. That is what happens to string values today. Rejected:
   restoring the number's type, which needs the mapping to record which entities came from
   numbers and the stream restorer to drop the quotes around a placeholder split across chunks,
   on both routes. It stays in backlog §18.
4. **The leak audit searches every number of the body.** Every integer and float, never a
   boolean, anywhere in the outbound body, is searched as `json.dumps` writes it, the two ways
   strings are searched. A number equal to a detected value in a field no dialect reads (a
   `seed` equal to a phone number of the text) makes the request fail with `leak_audit_failed`.
   Rejected: leaving the audit to strings and keys, which forwards such a number.

## Decisions made while writing this spec

These follow from the decisions above or from the existing contracts. They are binding.

- **Numbers are read where string values already are, inside data and schema values.** A
  number is a slot in tool-call arguments, tool inputs and input examples (the objects that
  `slots_for_keys_and_strings` walks), and in the `enum`, `const`, `default` and `examples`
  values of the schemas that `slots_for_schema_values` walks, directly or nested in an object
  or array value. Input examples and schema values are read only under
  `policy.tool_definitions`, as their strings are. Numbers anywhere else (`max_tokens`,
  `temperature`, `seed`, `logit_bias`, a number under `title`) are never slots; only the audit
  reads them. OpenAI `metadata` values must still be strings.
- **A number slot is a label slot.** It is a short value written as structure, like a key or a
  schema value: contextual detectors (the ML layer) do not run on it; the literal detector, the
  dictionary, the rules, propagation and name linking do. A number equal to a value detected in
  the text gets that value's placeholder by propagation.
- **Writing a number slot.** Setting the slot's own text leaves the number as it was, type
  included (`4.0` stays the float `4.0`, not `4`); setting any other text replaces the number
  with that text as a JSON string. A negative number keeps its sign in the text, so
  `-612345678` becomes `"-[PHONE_1]"`. Reading the slot after setting it returns what was set.
- **Slot order.** A number takes its place in the walk as a string value would: in data
  objects each key comes right before its value, depth-first, keys in insertion order; in
  schemas each schema object in key order. A number that holds no detected value numbers
  nothing, so the numbering of a request changes only when a number holds a detected value.
- **`skip_under` applies to strings only.** In input examples, a string under `description` is
  not a slot because the tool-definitions walk already took it. That walk takes strings only,
  so a number under `description` is a slot. Likewise, inside a schema value a number under
  `description` is a slot.
- **The other walkers do not change.** `slots_for_json_strings` and `slots_for_key_strings`
  return strings only, so the tool description slots do not change. The proxy's `_strings`
  and the Anthropic stream transformer's `tool_use` start read `slots_for_keys_and_strings`, so
  they now also read number texts; a number's text holds no placeholder, so their counts do not
  change. `_strings`' docstring says so.
- **The audit's number text is its own.** `audit.py` is core and must not import from
  `dialects` (AGENTS.md rule 5). It searches `json.dumps(value)` for every `int` and `float`
  that is not a `bool`. A term ends at `.`, so `612345678.0` holds `612345678`; it does not end
  inside a digit run, so `34612345678` does not. A top-level `model` that is a number is
  searched as a number, not compared whole (whole values are strings only, slice 24).
- **What the provider receives.** A string where a schema says `integer` makes the schema or
  the history inconsistent; a provider that checks it may reject the request. Nothing leaks.
  Two `enum` numbers that hold the same detected value become the same placeholder, as two
  strings do (slice 22).
- **Public interfaces.** `Slot`, `PreparedRequest`, `Dialect` and `audit_outbound` keep their
  signatures. `slots_for_keys_and_strings` and `slots_for_schema_values` return number slots
  too; their docstrings say so. A new helper `number_text` in `base.py` gives a value's slot
  text or `None`. The architecture is updated in the same pull request.
- **No configuration, no metric.**

## Found while specifying (prototype of 2026-11-30, outside the repository, synthetic data)

Reproduction through the gateway, in process, with mocked upstreams and the default
configuration. The data object was `{"card": 4111111111111111, "phone": 34612345678,
"customer": 612345678, "ssn": 219099999, "qty": 2}`, in the history of a call to
`update_customer`, followed by its result. The tool schema held `"examples": [612345678]`,
`"default": 4111111111111111` and `"enum": [34612345678, 34912345678]` under `"type":
"integer"`. Models: `gpt-4.1-mini` on OpenAI, `claude-sonnet-5-5` on Anthropic. The prototype
changed `dialects/base.py` and `audit.py` as this file specifies.

| Case | Route | v0.11.0 | Prototype |
|---|---|---|---|
| Tool-call arguments (`tool_calls`, legacy `function_call`) / `tool_use` input with the data object | both | every value sent | `"[CREDIT_CARD_1]"`, `"[PHONE_1]"`, `"[PHONE_2]"`; `219099999` and `2` sent as numbers |
| Nested object with an array of phones (`{"order": {"items": [{"sku": 1001, "phones": [612345678, 912345678]}]}}`) | both | sent | `["[PHONE_1]", "[PHONE_2]"]`, `1001` kept |
| Integral floats (`{"amount": 612345678.0, "card": 4.111111111111111e15}`) | both | sent (`4111111111111111.0`) | `"[PHONE_1]"`, `"[CREDIT_CARD_1]"` |
| Tool schema `examples`, `default`, `enum` numbers | both | sent | placeholders |
| `response_format` / `output_config` schema with `"const": 612345678` | both | sent | `"[PHONE_1]"` |
| Anthropic `input_examples` `[{"customer": 612345678, "card": 4111111111111111}]` | Anthropic | sent | placeholders |
| A text naming `612345678` and `"seed": 612345678` | OpenAI | `seed` sent | 500 `leak_audit_failed`, nothing forwarded |
| The data object written with strings (control) | both | replaced | replaced, unchanged |

Totals: 8 OpenAI and 7 Anthropic requests. 13 leak a value under v0.11.0 (every case but the
controls); none with the prototype. The SSN `219099999` is sent in both columns: nine digits
are a US SSN only in a text that names an SSN keyword (slice 25), and the key `ssn` is another
slot (backlog §9).

The answer side, with the prototype: an answer calling `update_customer` with
`{"customer": "[PHONE_2]", "card": "[CREDIT_CARD_1]"}` reaches the client as
`{"customer": "612345678", "card": "4111111111111111"}` on both routes.

**What the rules find in a number's text** (default configuration, label slots, 2,000 values
per row, seed 26). Shared test values: the three cards, `34612345678`, `612345678`,
`912345678`, `14155552671` and `4155552671` are found; `219099999`, `42`, `1024`, `20241130` and
`1732982400` are not; `2013015180` is a phone (a valid US number without grouping).

| Integers | Replaced |
|---|---|
| random, 6 digits | 0 |
| random, 7 and 8 digits | 3 and 1 (`PHONE`) |
| random, 9 and 10 digits | 748 and 822 (`PHONE`) |
| random, 11 and 12 digits | 100 and 5 (`PHONE`) |
| random, 13 to 19 digits | 169 to 202 per length (`CREDIT_CARD`: every Luhn-valid one) |
| ids below 10^7, Unix seconds 2020-2030, `yyyymmdd` dates | 0 |
| Unix milliseconds 2020-2030 | 197 (`CREDIT_CARD`) |
| amounts below 10^7 | 5 (`PHONE`) |

**Cost.** A `tool_use` input holding 10,000 numbers, detection time on an M5 Pro: random floats
0.00 s (not slots), integers below 1,000 0.38 s, random 9-digit integers 5.98 s (3,708
replaced); 10,000 three-letter strings take 0.06 s. A number costs what a string with the same
digits costs today, most of it in `phonenumbers`.

**Evaluation.** The evaluation harness reads neither the dialects nor the audit, so the six
evaluation reports cannot change.

**Test changes.** With the prototype, 2,702 of the 2,717 tests pass. The 15 that fail expect
slot lists of fixtures that hold numbers (listed under Tests); no other expectation changes.

## Decisions made while implementing

- **One walker for strings and numbers.** The private `_string_slots` is now `_value_slots`,
  which yields `(slot, key, is_number)` and takes `numbers=`; `_children` carries a number-slot
  factory next to the string-slot one. `slots_for_json_strings` and `slots_for_key_strings` call
  it without numbers. The schema walk keeps a nested number under `description` because the
  filter is `number or key != "description"`.
- **A number slot reads and writes through callables.** `_number_slot(read, write, text)` holds
  the text read when the slot is made; `get` returns the current value when it is a string
  (set earlier), otherwise that text. `_Keys.number_slot` looks its key up in `stored` at call
  time, as `value_slot` does, so reading a slot after its object's keys were renamed works.
- **Test names.** Two renamed tests say what they now check:
  `test_tool_use_input_and_input_example_keys_and_numbers_are_the_only_label_slots` and
  `test_integer_schema_values_are_slots_and_booleans_nulls_fractions_and_a_title_are_not`.
  `test_tool_use_input_strings_are_slots_in_depth_first_order_and_replaced_in_place` passes
  unchanged although its fixture holds `"copies": 2`, because it reads the first ten of the
  input's slots and applies their own text to the number.
- **Property helpers.** The changed properties of `test_base.py` compare values with
  `json.dumps` (so `1`, `1.0` and `True` differ) and list expected slots with a `_number`
  helper written apart from `number_text`; the new property names each slot's kind (key,
  string, number) with `_slot_kinds`. `_KEYED_LEAVES` now includes floats.
- **The boolean audit test** uses entities `True` and `False`: a boolean read as JSON would be
  `true`, which a numeric entity could not catch.
- **Measured on the implementation.** The reproduction gives the prototype column on every
  row (15 requests, 0 leaking, the `seed` case 500 `leak_audit_failed`); the answer's tool call
  gives `"612345678"` back on both routes; the cost run gives 0.00 s, 0.37 s and 5.50 s. Main's
  tests run against this code fail exactly the 15 listed tests (and 13 that read repository
  files outside `tests/`, on paths only). 14 mutants, 14 killed: the list under Tests plus a
  number under `description` in a schema value skipped, and `get` returning the original text
  after a set.

## Dependencies to add

None.

## Files

| File | Action |
|---|---|
| `src/aliasgate/dialects/base.py` | change: `number_text`, number slots in data objects and schema values |
| `src/aliasgate/dialects/openai_chat.py`, `src/aliasgate/dialects/anthropic_messages.py` | change: module docstrings (slot order) |
| `src/aliasgate/audit.py` | change: search numbers |
| `src/aliasgate/proxy/app.py` | change: `_strings` docstring |
| `tests/dialects/test_base.py`, `tests/dialects/test_openai_chat.py`, `tests/dialects/test_anthropic_messages.py` | change |
| `tests/test_audit.py` | change |
| `tests/proxy/test_app.py`, `tests/proxy/test_app_anthropic.py` | change |
| `docs/architecture.md` | change: §6, §6.1, §8, §10 |
| `docs/usage.md` | change: §7 "Fields forwarded unchanged", §8 `leak_audit_failed`, §9 |
| `docs/threat-model.md` | change: risk 9 |
| `docs/plan/slice-21-object-keys.md`, `docs/plan/slice-22-schema-values.md` | change: "Changed in slice 26" notes |
| `docs/plan/README.md`, `docs/plan/backlog.md`, `README.md` | change: status, backlog §18 |
| `CHANGELOG.md` | change: `Unreleased` entries |

The engine, the detectors, the mapping, the restorers, the configuration, the CLI and the
evaluation corpora do not change.

## Specification

Read slices 05, 08, 21 and 22 and architecture §6 and §8 before starting.

### Number slots (`dialects/base.py`)

```python
def number_text(value: object) -> str | None:
    """The decimal text of an integer, or of a float with an integral value, as a number slot
    reads it; None for any other value, booleans, other floats, NaN and infinities included."""
```

- `int` (not `bool`): `str(value)`. `float` with `value.is_integer()`: `str(int(value))`, so
  `-0.0` gives `"0"` and `1e16` gives `"10000000000000000"`. Anything else: `None`.
- A number slot on `holder[at]` (a dict and key, or a list and index) is a label slot. `get`
  returns the current value if it is a string, otherwise the text read when the slot was made;
  `set(text)` stores `text` in `holder[at]` only when it differs from that text.
- `slots_for_keys_and_strings`: a value for which `number_text` is not `None` gives a number
  slot, in object values (right after its key) and in list items, whatever `skip_under` says.
- `slots_for_schema_values`: an `enum`, `const`, `default` or `examples` value that is a number
  gives a number slot; inside an object or array value, every number gives one, in the order
  of today's string slots, including numbers under `description`. A `title` or `$comment` that
  is a number is not a slot.
- `slots_for_json_strings`, `slots_for_key_strings`, `schema_names`, `restore_all_strings` and
  `key_slot` do not change.
- Docstrings: `slots_for_keys_and_strings` says "every key, every string value and every
  number" and that number slots are labels written back only when their text changes;
  `slots_for_schema_values` adds "and numbers" to the label slots; the module docstring is
  unchanged.

### Dialects

No code change beyond what `base.py` gives. The module docstrings of `openai_chat.py` and
`anthropic_messages.py` say that the arguments of a call, a `tool_use` input and input examples
give every key, every string value and every number, and that schema values include numbers;
the paragraph on label slots names numbers.

### Leak audit (`audit.py`)

`_strings` also yields `json.dumps(value)` for every `int` or `float` that is not a `bool`. The
docstring of `audit_outbound` says "every string value, every key and every number (as JSON
writes it)". `_split_whole` does not change: only a string `model` is compared whole.

### Proxy (`proxy/app.py`)

No code change. `_strings`' docstring says it also returns the text of every number, which holds
no placeholder.

### Architecture (`docs/architecture.md`)

- §6, after the label slot paragraph, a **number slot** paragraph: inside data objects and
  schema values, an integer or a float with an integral value is a label slot whose text is the
  integer's decimal text; it is written back only when its text changes, and then as a string,
  so a number holding a detected value leaves as the placeholder string and every other number
  as written. Floats with a fraction, NaN, infinities and booleans are never slots. The label
  slot paragraph names numbers among the label slots. The slot order paragraph says "each key
  comes right before its value (a string, a number or a nested object)" and "A key or a number
  that holds no detected value numbers nothing".
- §6.1: the tool-call arguments row processes "every key, string value and number (keys and
  numbers as label slots)", and its restore column adds "a number replaced in the request comes
  back as a string"; the tool definitions and input examples rows add numbers to the `enum`,
  `const`, `default`, `examples` values and to the examples; the "Other keys" row adds "numbers
  outside those objects (`max_tokens`, `seed`)".
- §8: the audit row says "no string value, no key and no number anywhere in the outbound body
  (a number as `json.dumps` writes it)".
- §10, a new row. Decision: a number holding a detected value in tool-call arguments, tool
  inputs, input examples and schema values becomes the placeholder string; integers and
  integral floats are read; the audit searches every number (slice 26). Rejected: rejecting
  such requests; reading floats with a fraction; restoring the number's type in the answer.
  Reason: rejecting blocks every later turn of a conversation whose history holds an id the
  rules take for a phone or a card; the digits after the decimal point pass the Luhn check one
  time in ten; restoring the type needs per-entity provenance and quote handling in the stream
  restorer, and string values come back as strings today.

### Documentation

- `docs/usage.md`, §7 "Fields forwarded unchanged":
  - first paragraph: tool-call arguments, input examples and schema values are pseudonymised
    with their numbers;
  - a new paragraph after the one on keys: numbers in tool-call arguments, tool inputs, input
    examples and schema values are read like keys, an integer or a float with an integral
    value (`612345678.0` reads as `612345678`); a number holding a detected value leaves as the
    placeholder string (`{"customer": 612345678}` becomes `{"customer": "[PHONE_1]"}`), and a tool
    call of the answer gives the value back as a string; floats with a fraction and every other
    number are forwarded as written. The rules read a number as the same digits in a string,
    so about four in ten random 9- or 10-digit ids are taken for phone numbers and one in ten
    13- to 19-digit numbers (millisecond timestamps, long ids) for cards: the id reaches the
    model as a placeholder and comes back as a string. A provider that checks a schema or the
    history against `"type": "integer"` may then reject the request;
  - the list of fields forwarded as they are adds "numbers outside those objects, such as
    `max_tokens` or `seed`"; the audit sentence says "inside any forwarded field, in any key or
    in any number".
- `docs/usage.md`, §8, `leak_audit_failed`: the typical causes add "a number equal to a
  detected value in a field forwarded unchanged (a `seed` equal to a phone number of the
  text)".
- `docs/usage.md`, §9: the audit searches "every string value, every key and every number".
- `docs/threat-model.md`, risk 9: the gateway also pseudonymises the numbers of the objects that
  hold data and of schema values; a value detected elsewhere that also appears in a number
  forwarded unchanged makes the audit reject the request.
- `docs/plan/slice-21-object-keys.md`: a "Changed in slice 26" note under "Label slots
  (`base.py`)": the helper also returns number slots. `docs/plan/slice-22-schema-values.md`: a
  note under "What is never a slot" and under its first new test: numbers of `enum`, `const`,
  `default` and `examples` are label slots since slice 26.
- Backlog §18: the "Cut into slice 26" note and the list of what stays open were added with
  this file.
- `CHANGELOG.md`, under `Unreleased`:
  - `Fixed`: a card or a phone number written as a JSON number in tool-call arguments, a
    `tool_use` input, Anthropic `input_examples` or the `enum`, `const`, `default` and
    `examples` values of a schema was sent unchanged.
  - `Changed`: such a number holding a detected value is sent as the placeholder string, and a
    tool call of the answer gives it back as a string; the leak audit searches every number of
    the body, so a number equal to a detected value in a field forwarded unchanged rejects the
    request.

## Tests

Synthetic values only: the shared test data, `612345678`, `912345678`, `34612345678` and the
cards `4111111111111111`, `5555555555554444`.

### Changed by this slice (fixtures that hold numbers)

These tests expect slot lists of fixtures holding numbers. Each number of their fixtures now
has a slot, right after its key or in its list position, and the tests that call `apply` pass
one more text per number. No other expectation changes; the pull request names each change.

- `tests/dialects/test_base.py`: `test_slots_for_keys_and_strings_gives_each_key_before_its_value_depth_first`,
  `test_a_list_container_gives_its_strings_and_the_keys_of_its_objects`,
  `test_renaming_keys_keeps_their_order_and_their_values`,
  `test_property_key_and_string_slots_round_trip_and_rename_every_key_in_order`,
  `test_titles_and_comments_are_text_slots_and_schema_values_are_label_slots`,
  `test_property_schema_value_slots_are_the_titles_comments_and_values_and_nothing_else`, and
  `test_numbers_booleans_nulls_and_a_title_that_is_not_a_string_are_never_slots`, which becomes a
  test that booleans, `null`, floats with a fraction and a `title` of 5 are never slots while
  integer schema values are label slots (rename it to say so).
- `tests/dialects/test_anthropic_messages.py`: `test_tool_result_with_a_list_of_text_blocks_gives_a_slot_per_block`,
  `test_with_tool_definitions_off_no_tool_slot_exists`,
  `test_slot_order_is_system_then_messages_then_tools`,
  `test_examples_schema_descriptions_and_stop_sequences_follow_the_tool_descriptions`,
  `test_tool_use_input_and_input_example_keys_are_the_only_label_slots` (the input's number
  slot is a label too; rename it to say "keys and numbers"),
  `test_a_full_request_marks_exactly_the_tool_use_keys_and_schema_values_as_labels`,
  `test_two_tool_use_input_keys_that_become_the_same_raise_at_apply` and
  `test_two_input_example_keys_that_become_the_same_raise_at_apply`.

### New tests

`test_base.py`

- `number_text`: `612345678`, `-612345678`, `0`, `612345678.0`, `-0.0` and `1e16` give their
  integer text; `True`, `False`, `3.5`, NaN, the infinities, `None` and `"612345678"` give `None`.
- `slots_for_keys_and_strings` on `{"a": 1, "b": [2, "x", True, None, 3.5, 4.0], "c": {"d":
  612345678}}`: texts `a`, `1`, `b`, `2`, `x`, `4`, `c`, `d`, `612345678`; every number slot is a
  label.
- Writing number slots: setting each slot to its own text leaves the value equal, with the
  same types (`4.0` stays a float); setting `[PHONE_1]` on the `612345678` slot stores the string
  and leaves the other numbers as numbers; reading the slot then returns `[PHONE_1]`; a key
  renamed in the same object keeps the new value.
- With `skip_under="description"`, a number under `description` is a slot and a string is not.
- `slots_for_schema_values`: integer `const` and `default`, the integer items of `enum` and
  `examples`, an integral float `default`, and integers nested in an object of `examples` are
  label slots, in today's order; `3.5`, booleans, `null` and a numeric `title` are not.
- `slots_for_json_strings` and `slots_for_key_strings` on a container holding numbers return
  the same slots as without them.
- property: for any JSON value, the number slots of `slots_for_keys_and_strings` are exactly
  the values for which `number_text` is not `None`, in depth-first order; applying every slot's
  own text leaves the value equal with the same types (compare `json.dumps` of both); applying
  `[X]` to every number slot and their own text to the others replaces exactly those numbers by
  `"[X]"`.

`test_openai_chat.py`

- `tool_calls` arguments `{"card": 4111111111111111, "qty": 2}` give `card`, `4111111111111111`,
  `qty`, `2`, the numbers as labels; after `apply` with the card replaced, the arguments are
  `{"card":"[CREDIT_CARD_1]","qty":2}`. The same for a legacy `function_call`.
- Tool parameters with an integer `default` and `enum`: label slots after the descriptions, in
  the order of the schema values; with `tool_definitions` off, none.
- A `metadata` value that is a number still raises `MalformedRequestError`.

`test_anthropic_messages.py`

- A `tool_use` input with numbers gives their slots; after `apply`, a replaced number is a
  string and the others keep their type.
- Numbers of `input_examples` and of `input_schema` and `output_config.format.schema` values are
  label slots under `tool_definitions`, and are not slots without it.
- An answer whose `tool_use` input holds `"[PHONE_1]"` is restored to the string `"612345678"`.

`test_audit.py`

- An entity `612345678` is found in `{"x_note": 612345678}`, in `612345678.0` and in
  `-612345678`, at any depth, and counted once; it is not found in `34612345678`, in `True`, or
  in `0.5`; an entity shorter than `min_length` is not searched in numbers.
- A top-level `model` that is the number `612345678` holds the entity (it is not compared whole).

Proxy tests (`test_app.py`, `test_app_anthropic.py`), both routes:

- The reproduction's data object in the history (OpenAI `tool_calls`, Anthropic `tool_use`):
  200; the upstream gets `"[CREDIT_CARD_1]"`, `"[PHONE_1]"` and `"[PHONE_2]"` as strings, and
  `219099999` and `2` as numbers; none of the replaced digits.
- A tool schema whose property has `"default": 4111111111111111`: 200, the upstream gets
  `"[CREDIT_CARD_1]"`.
- A text naming `612345678` and an unknown top-level field `"x_note": 612345678`: 500
  `leak_audit_failed`, the upstream is not called.
- An answer calling a tool with `"[PHONE_1]"`: the client gets `"612345678"`.

Evaluation: every gate in `tests/eval` passes unchanged.

Mutation: in turn, skip number slots in objects, in lists, and in schema values; read booleans
as numbers; read floats with a fraction; read an integral float as `json.dumps` writes it
(`612345678.0`); write the slot's text back even when it did not change; make number slots
text slots instead of labels; apply `skip_under` to numbers; skip numbers in the audit; let
the audit read booleans. Confirm that a test fails each time.

## Acceptance checklist

- [ ] Every row of the reproduction table behaves as the prototype column says, on both routes
      (record the counts in the pull request).
- [ ] Integers and integral floats in tool-call arguments, tool inputs, input examples and schema
      values are label slots in walk order; other values are not; a number is rewritten only
      when its text changes.
- [ ] The audit finds a detected value in any number of the body, and never in a boolean.
- [ ] The only changed expectations are the 15 slot lists listed under Tests.
- [ ] The six evaluation reports are unchanged.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, usage, threat model, slices 21 and 22, plan README, backlog §18 and
      CHANGELOG are updated in the same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- Restoring the JSON type of a number's placeholder in the answer (decision 3, backlog §18).
- A bare SSN, string or number, under an `ssn` key (backlog §9).
- Floats with a fraction, and numbers in fields that are not slots (only the audit reads them).
- Cards without a known issuer prefix (millisecond timestamps, long ids that pass the Luhn
  check): a rule change (backlog §9).
- Faster detection for bodies with many numbers.
- Changes to the engine, the detectors, the mapping, the restorers, the configuration, the CLI
  or the evaluation corpora.
