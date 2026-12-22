# Slice 47: the fields still forwarded

## Goal

Four parts of a request that the gateway forwarded without reading them are read, or refused:

- the keys of an object inside a schema value (`"examples": [{"ana.vidal@example.org": "ok"}]`,
  and the same under `default`, `enum` and `const`), and the values under a key of that object
  that names an SSN or a secret;
- the grammar of an OpenAI custom tool (`tools[].custom.format.grammar.definition`);
- Anthropic `metadata` other than `user_id`, keys and values;
- the query string of the request.

Each sent its value to the provider with HTTP 200, with the default configuration, when the value
appeared only there. The query string sent it even when the request held it elsewhere, since the
leak audit reads the body only. Found by the audit of 2026-12-12 (backlog §10).

## Depends on

Slice 46 (merged). No open pull request.

## Decisions taken with the maintainer before implementation (2026-12-22)

1. **A list of query parameters, and 400 for any other.** On the routes the gateway
   pseudonymises, a query string is forwarded only when every parameter is `api-version` (Azure)
   or `beta` (older Anthropic SDKs), with a value of letters, digits, `.`, `-` and `_`. Any other
   is answered with `400 unsupported_query` and nothing is forwarded. Passthrough routes do not
   change: the operator lists them as carrying no customer data, and a model list is paged with a
   query. Rejected: a setting that adds names, whose values would then be sent unread; leaving
   unknown parameters out and counting them, as headers are (slice 40), which changes what the
   client asked for without telling it. A header is added by a proxy the client does not see; a
   query parameter is written by the client, which can act on the error.
2. **A grammar that holds a detected value is refused with 400.** A placeholder cannot stand in a
   grammar: in a regular expression `[EMAIL_1]` is a set of characters. The grammar is read by
   the dictionary and the rules, also without the backslashes a regular expression needs
   (`ana\.vidal@example\.org`), and is never changed. Rejected: replacing the value, which works
   only inside a quoted Lark string; leaving the field as documented. The cost is a false
   positive: of 7 distinct Lark grammars found on a development machine, 1 is refused, because
   it defines a terminal `TOKEN: /…/`, which reads as a secret under its name. Renaming the
   terminal avoids it.
3. **Anthropic `metadata` is read like OpenAI's**: every key, string and number, the keys renamed
   in place. A `metadata` that is not an object is a malformed request. `user_id` keeps its own
   policy (`strip_user_identifiers`). Rejected: removing every key but `user_id`.
4. **An object inside a schema value is read like an input example**: its keys are label slots,
   and a value under a key that names an SSN or a secret is found by that key (slices 35, 43
   and 46). The name of the schema property that holds the value is not such a key: a property
   `ssn` with a `default` still sends a bare SSN (the 114 requests of the probe candidates
   `ssn-in-tool-schema` and `ssn-under-a-key`), and so does a property `password`. Reading it
   needs its own measure of false positives, since a `default` of a property `token` is often a
   word (`none`, `auto`).

## Decisions made while writing this spec

- **`slots_for_schema_values(schema, finalizers, where)`** takes the finalizers and the position,
  both required, as `slots_for_keys_and_strings` does. An optional argument would let a caller
  read the keys and never rename them.
- **The slots inside a schema value stay labels.** The walk is `slots_for_keys_and_strings` with
  `skip_under="description"`, each slot turned into a label that keeps its key. So the ML layer
  does not read them, as slice 22 decided, a string under `description` is still read once, as a
  tool description, and its key is a slot.
- **Two keys of one object that would become the same are a malformed request**, naming the
  schema's position (`tools[0].function.parameters`), as for input examples (slice 21).
- **A property named by a detected value now fails the audit** when an example repeats the name as
  a key. Property names are forwarded unchanged (slice 21); before this slice such a request was
  sent with the value in both places.
- **A grammar is one or two slots that refuse a change.** They come after the schema values, and
  their `set` raises `MalformedRequestError` naming the position when the text differs. The first
  reads the definition as written, the second without regex escapes, when that differs. `apply`
  already turns that error into `400 malformed_request`. So nothing new is needed in the engine
  or the proxy, a value detected elsewhere is refused there too (until now by the audit, with
  500), and a text shaped like a placeholder (`[A_1]`, a `LITERAL`) is refused as well, since it
  would come back changed. *Changed while implementing: the audit also searches the unescaped
  reading (see "Decisions made while implementing").*
- **Unescaping reads `\s` as a space and a backslash before any character that is not an ASCII
  letter or digit as that character.** Every other escape (`\d`, `\n`, `\x40`) stays as written.
- **`policy.tool_definitions: false` leaves the grammar unread**, like every other part of a tool
  definition.
- **Anthropic metadata comes last**, after the stop sequences, as OpenAI's does. `user_id` is
  removed before the walk. With `strip_user_identifiers: false`, a string under a `user_id` key
  is forwarded as the policy asks, at any depth; its key and a number or an object there are read.
- **The query is checked before the body is read**, on the raw bytes: split at `&`, every part
  must be a listed name, `=` and 1 to 64 of the allowed characters. No percent escape, no empty
  part, no `;`, so the gateway and the provider cannot read it differently. The names are matched
  as the providers write them, in lower case.
- **A new error code, `unsupported_query`**, with a fixed message that names no parameter: names
  are the client's text (AGENTS.md rule 2). The usage table gives the list.
- **The value of a listed parameter is not searched.** Its characters hold no address, no
  separator and no escape, but a word fits (`beta=quintanova`). Same residual risk as a value in a
  forwarded header (threat model, 9). A number fits too (`beta=078-05-1120`).

## Decisions made while implementing

None changes a decision taken with the maintainer or made while writing this spec. Recorded for
the pull request:

- **The security reviewer has an item for invariant 8** (`.claude/agents/security-reviewer.md`):
  `tests/test_agents.py` requires one per invariant of the threat model. The file was not listed
  above.
- **`skip_under` of Anthropic metadata depends on the policy.** The prototype always left a string
  under a `user_id` key unread, so with the default policy a nested one
  (`{"account": {"user_id": …}}`) was forwarded. It is now read, as "Specification" says.
- **The leak audit searches the unescaped reading of a grammar** (blocker of the security review).
  The audit finds values the engine does not, such as `STRAUSS-WERKE` for a dictionary term
  `Strauß-Werke`, and it rejected that grammar as written and forwarded it with its escapes
  (`STRAUSS\-WERKE`). `PreparedRequest(readings=)` and `readings()` report the unescaped grammars,
  whatever `policy.tool_definitions` says, and `audit_outbound(readings=)` searches them like the
  strings of the body. Both arguments are optional and default to none, so no other caller
  changes. Rejected: reading every string of the body without backslashes, which would reject
  messages in Markdown that are forwarded today and needs its own measure (backlog §9).
- **An example with a JSON type as its password is refused** (`{"password": "string"}` next to
  `"type": "string"`, `500 leak_audit_failed`), as in `input_examples` since slice 43. It follows
  from decision 4, leaks nothing, and is in the usage guide, the CHANGELOG and backlog §9.
- **The generators reach their case.** Counted at 2,000 examples: 374 query strings are
  forwardable (the first generator gave 4, and was replaced), 668 grammars have two readings; and
  of 1,000 schemas, 73 hold an object with keys under a value keyword.
- **Time on adversarial input**, one megabyte each: 31 ms to unescape a grammar of backslashes,
  12 ms to check a query; an object of 100,000 keys inside a `default` takes 0.8 s and 100,000
  nested objects 0.4 s, with the walk that tool-call arguments already use.
- **The other expectations hold**: the tests of `main`, with only the new argument of
  `slots_for_schema_values` passed, fail in the 11 tests of "Changed by this slice" and in the one
  that compares the usage table of `main` with the errors of the branch.

## Found while specifying (2026-12-22, synthetic data)

**Leak probe.** Three new candidates (see "Specification"), on `main` (`d726f9f`) and on the
prototype (`proto-47`), rules only:

| Candidate | `main` | Prototype | Refused by the prototype | Controls |
|---|---|---|---|---|
| `key-in-a-schema-value` | 40 of 40 | 0 of 40 | 0 | 0 of 8 |
| `grammar-and-metadata` | 13 of 13 | 0 of 13 | 8, the grammars | 0 of 1 |
| `query-string` | 6 of 6 | 0 of 6 | 6 | 0 of 2 |

Every other candidate gives the same counts on both trees.

**False positives of the keys.** 489 distinct JSON schemas of third-party packages and
applications on a macOS machine, 12 with an object inside a schema value: reading its keys, and
its values under them, adds no detection.

**Grammars.** The 7 distinct `.lark` files of installed packages: 1 gives a detection (decision
2). A rule or a terminal named `token`, `password`, `secret`, `api_key` or `access_token` is read
as a secret when `WORD+`, `/\w+/` or a quoted string of a few characters (`"abc"`, `"pw-" WORD`)
follows it, and is not when a plain name (`WORD`), a group or a pattern that starts with a bracket
(`/[a-z0-9]+/`) does (measured while implementing; the first draft of this file said that none of
these forms was).

**Existing tests.** On the prototype, with the new argument of `slots_for_schema_values` passed,
12 tests of 7,685 fail, all of them expectations of the decisions above ("Changed by this
slice").

## External facts verified (2026-12-22, through Context7)

- OpenAI, *Create chat completion* and the function calling guide: a custom tool's `format` is
  `{"type": "text"}` or `{"type": "grammar", "grammar": {"definition", "syntax"}}`, `syntax` one
  of `lark` and `regex`; terminals use the Rust regex syntax.
- anthropic-sdk-python (main): `messages` and `beta.messages` post to `/v1/messages` and
  `/v1/messages/count_tokens` without a query; the beta marker travels in `anthropic-beta`. Older
  versions added `?beta=true`, which stays allowed.
- Azure OpenAI's `/openai/v1/` takes an optional `api-version` (usage §4.1, checked on
  2026-11-20).

## Dependencies to add

None.

## Files

- `src/aliasgate/dialects/base.py`: `slots_for_schema_values`, `_schema_steps`, `_label`;
  `_value_slots` gives strings only again.
- `src/aliasgate/dialects/openai_chat.py`: schema positions, the grammar slots.
- `src/aliasgate/dialects/anthropic_messages.py`: schema positions, `metadata`.
- `src/aliasgate/proxy/query.py` (new), `src/aliasgate/proxy/errors.py`,
  `src/aliasgate/proxy/app.py`.
- `src/aliasgate/audit.py`: `audit_outbound(readings=)` (added while implementing).
- `tools/leak_probe.py`: three candidates, their places, a query string per case, regex escapes
  in the oracle.
- `tests/dialects/test_base.py`, `tests/dialects/test_openai_chat.py`,
  `tests/dialects/test_anthropic_messages.py`, `tests/proxy/test_app.py`,
  `tests/proxy/test_query.py` (new), `tests/proxy/test_app_fields_still_forwarded.py` (new),
  `tests/proxy/test_invariants.py`, `tests/test_docs.py`, `tests/test_leak_probe.py`.
- `docs/architecture.md` (§6, §6.1, §7, §10), `docs/threat-model.md` (invariants, residual risks
  1 and 9), `docs/usage.md` (§4.1, §6.1, §7, §8), `docs/plan/backlog.md` (§9, §10),
  `docs/plan/README.md`, `README.md`, `CHANGELOG.md`.

## Specification

### Schema values (`dialects/base.py`)

```python
def slots_for_schema_values(
    schema: object, finalizers: list[Callable[[], None]], where: str
) -> list[Slot]: ...
```

As before, except for an object or an array under `enum`, `const`, `default` or `examples`: it
gives the slots of `slots_for_keys_and_strings(value, finalizers, where,
skip_under="description")`, every one a label, each with the key that walk gives it.

### OpenAI (`dialects/openai_chat.py`)

- Positions: `tools[i].function.parameters`, `functions[i].parameters`,
  `response_format.json_schema.schema`.
- After every schema value, and before `stop`: for each entry of `tools` whose
  `custom.format.grammar.definition` is a string, a label slot that reads it as written, then
  one that reads it unescaped when that is another text. Setting a slot to its own text does
  nothing; to any other, it raises
  `MalformedRequestError("tools[i].custom.format.grammar.definition: a detected value cannot be
  replaced in a grammar")`. A `custom`, `format`, `grammar` or `definition` of another shape
  gives none.

### Anthropic (`dialects/anthropic_messages.py`)

- Positions: `tools[i].input_schema`, `output_config.format.schema`.
- After the stop sequences: `metadata`, when present and not null, must be an object
  (`metadata: expected an object`), and gives the slots of `slots_for_keys_and_strings`. When the
  policy strips the user identifiers, `user_id` is gone by then; otherwise a string under
  `user_id` is no slot.

### Query string (`proxy/query.py`, `proxy/app.py`)

```python
def is_forwardable(query: bytes) -> bool: ...
```

True when the query string is empty, or when each part between `&` is `api-version` or `beta`,
`=`, and 1 to 64 ASCII letters, digits, `.`, `-` or `_`. `_dialect_flow` raises
`errors.unsupported_query()` (400, `unsupported_query`, outcome `rejected`) before it reads the
body when it is False. `_passthrough_flow` and `_forward` do not change.

### Leak probe (`tools/leak_probe.py`)

- Places `openai-grammar-lark` (`start: "<value>"`), `openai-grammar-regex` (`^<value>$` with
  `re.escape`), `anthropic-metadata`, `openai-query` and `anthropic-query` (`?note=<value>`).
- `Case.query`; the upstream's query string is read like its body; the oracle also reads every
  string without its backslashes.
- `key-in-a-schema-value`, `grammar-and-metadata` and `query-string`.

### Documentation

- Architecture: §6 (keys and labels of schema values, metadata of both providers, the slot that
  refuses a change, slot order), §6.1 table, §7 (the query string), §10 (a row).
- Threat model: a security invariant for the query string; residual risk 9 loses the four
  fields and gains the value of a listed parameter and what a grammar can still hide; risk 1, a
  bare SSN or a secret in a schema value.
- Usage: §4.1 (which parameters pass), "Fields forwarded unchanged", §8 (`unsupported_query`,
  `malformed_request` for a grammar and for the keys of a schema value).
- Backlog §10: the four items are cut into this slice, with the numbers and what stays open.
- CHANGELOG under `Unreleased`: `Fixed`, the values that were sent; `Changed`, the query string
  and the grammar that are now refused, and Anthropic metadata that is not an object.

## Tests

Synthetic values only. Secret-shaped values are assembled at run time.

### Changed by this slice

- `tests/dialects/test_base.py`: every call of `slots_for_schema_values` passes a list of
  finalizers and a position. The expectations that change, all by decision 4:
  - `test_schema_value_slots_write_back_where_they_were_read`: the key `k` of a `default` object
    is a slot before its value;
  - `test_strings_under_description_inside_values_are_skipped_and_keys_are_never_slots` becomes
    `test_strings_under_description_inside_values_are_skipped_and_every_key_is_a_label`;
  - `test_schema_value_numbers_are_label_slots_in_walk_order`: the keys of the example object
    come before their values;
  - `test_property_schema_value_slots_are_the_titles_comments_and_values_and_nothing_else`: the
    expected slots hold the keys, and the finalizers rename them.
- `tests/dialects/test_openai_chat.py`, by decision 2, since the fixture has a custom tool with a
  grammar:
  - `test_slot_order_is_messages_then_prediction_then_tools_then_request_fields` and
    `test_tool_descriptions_then_schema_values_are_slots_and_names_and_property_names_are_not`:
    `start: WORD` comes after `enum value`;
  - `test_argument_and_metadata_keys_and_schema_values_are_the_only_label_slots`: it is a label;
  - `test_fields_outside_the_slots_are_never_touched`: it sets every slot to a marker, so the
    grammar keeps its text there.
- `tests/dialects/test_anthropic_messages.py`, by decision 3:
  `test_a_metadata_value_that_is_not_an_object_is_left_to_the_provider` becomes
  `test_a_metadata_that_is_not_an_object_is_malformed`.
- `tests/proxy/test_app.py`, by decision 1: `test_query_string_is_forwarded` sent
  `note=a%20b`; it becomes `test_a_listed_query_parameter_is_forwarded`, with `api-version` and
  `beta`.
- `tests/test_docs.py`: `test_every_gateway_error_is_built_by_a_function_of_the_errors_module`
  counts 12 errors, and the usage table has the new row.

### New tests

`tests/dialects/test_base.py`

- The keys of an object under each of `enum`, `const`, `default` and `examples` are label slots
  right before their values, at any depth, and are renamed in place, in order, by the finalizers.
- A value inside such an object carries its member's key, also through lists; a string, a number
  or a list directly under the keyword carries none.
- Two keys that would become the same raise, name the position and no key, and change nothing.
- An object that is not changed is left as it is.
- Deep nesting of objects inside a value does not exhaust the stack.

`tests/dialects/test_openai_chat.py`

- A grammar gives its text, then its unescaped text when that differs; one slot when it does not.
- Unescaping, by cases: `\.`, `\-`, `\ `, `\s`, `\\`, `\\.`, and `\d`, `\n`, `\x40` as written.
- Applying the texts unchanged leaves the definition as it is; changing either slot raises, naming
  the position and no text.
- `tool_definitions` off gives no slot; wrong shapes at every level give none and raise nothing.
- Property: for any definition, unchanged texts leave the body equal, and any other text raises.
- The error of two equal keys names the schema of a tool, of a legacy function and of the
  response format.

`tests/dialects/test_anthropic_messages.py`

- Metadata keys, strings and numbers are slots after the stop sequences, keys as labels, values
  with their keys; `user_id` never is one under the default policy.
- With stripping off, a `user_id` string is no slot and the other members are.
- `metadata` as a string, a list, a number or a boolean is malformed; null is left.
- The error of two equal keys names the schema of a tool and of the output format.

`tests/proxy/test_query.py`

- Accepted and refused query strings by cases, with an unlisted name, another letter case, a
  percent escape in a name or a value, an empty value, an empty part, `;`, a value of 65
  characters, a line break, and a listed parameter next to an unlisted one.
- Property: a query string is forwardable only if it holds nothing but listed names and the
  allowed characters.

`tests/proxy/test_app_fields_still_forwarded.py`, through the gateway on both routes

- A value as a key of an object inside each schema keyword does not reach the upstream, and a tool
  call that answers with the placeholder is restored.
- An SSN and a password under a key of such an object do not reach it.
- A grammar that holds a value, in Lark and escaped in a regular expression, is refused with 400
  and nothing is forwarded; the message and the logs hold no part of it. A grammar without one is
  forwarded as written.
- Anthropic metadata, a value and a key, leaves with placeholders, `count_tokens` included.
- An unlisted query parameter is refused with 400 on the three routes, before the body is read,
  streamed requests included; neither the answer nor any log record holds its name or value. A
  passthrough route still forwards its query.

`tests/proxy/test_invariants.py`: only listed query parameters reach the upstream (invariant 8).

Added while implementing: a value that only the audit finds in a grammar is refused with and without
its escapes, under both values of `tool_definitions` (`test_app_fields_still_forwarded.py`,
`tests/test_audit.py`, `tests/dialects/test_openai_chat.py`); a property name that an example
repeats as a key fails the audit; a terminal named like a secret is refused and under another name
is not.

`tests/test_leak_probe.py`: the query string of a case reaches the upstream and is read; a value
with regex escapes is read.

**Mutation** (`tools/mutants.py`):

- `_label` drops the key; the slots inside a value are not labels; the finalizers of a schema
  value are dropped; `skip_under` is dropped; `where` names another position;
- the grammar's `set` does not raise; only the text as written is read; only the unescaped text;
  `\s` is not a space; the grammar slots come without the policy; they are text slots;
- metadata is collected before `user_id` is removed; `skip_under` is always `user_id`, or never;
  a metadata of another shape is left;
- the query is matched by prefix, by any part, with any value, without a length limit, ignoring
  case; the check comes after the body is read; it runs on the passthrough route;
- the audit ignores the readings; the proxy passes none; the dialect reports them only under the
  policy, or reports the grammars as written.

## Acceptance checklist

- [ ] `leak_probe.py key-in-a-schema-value grammar-and-metadata query-string` gives 40, 13 and 6
      leaked on `main` and 0 on the branch, controls 0.
- [ ] Every other candidate's counts and the six evaluation reports are identical to `main`'s.
- [ ] The only existing expectations that change are those of "Changed by this slice".
- [ ] A request without these fields is forwarded exactly as before.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, threat model, usage, backlog, plan README, README and CHANGELOG are updated
      in the same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- A bare SSN or a secret in the `default`, `examples`, `enum` or `const` of a property named like
  one (decision 4; backlog §9).
- Schema keywords outside slice 22's table (`dependencies`, `contentSchema`, `x-` extensions), and
  `pattern`, which is a regular expression like a grammar.
- A value a grammar builds from pieces (`4{1}1{3}`, `[.]` for a dot, `\x40`, `"ana" "@"`).
- A setting that adds query parameters (decision 1).
- The robustness items of backlog §11.
