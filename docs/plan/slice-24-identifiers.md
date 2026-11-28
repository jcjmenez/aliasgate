# Slice 24: identifiers

## Goal

Requests that name their own tools, parameters or model are no longer rejected because the ML
layer or name linking took one of those names for a name. This closes most of what backlog §17
left open after slice 23.

Today, with the ML layer on, three kinds of request are rejected with 500 `leak_audit_failed`
although nothing leaks:

- **Parameter names.** A tool property `customer` described as `Customer name.`, with a call in
  the history. The model takes `Customer name` for a person, name linking makes the argument key
  `customer` a variant of it, and the audit finds `customer` in the schema's property name and
  `required` entry, which are never slots.
- **The model's name.** `You are Claude, a helpful assistant.` with `claude-sonnet-5-5`. The
  model takes `Claude` for a person, and the audit finds `claude` inside `model`.
- **Tool names.** `Call create_user first.` with a tool `create_user`. The model takes the tool
  name for a person, and the audit finds it in the tool definition and the call.

The same rejection happens without the ML layer when a dictionary name holds a word that is a
property name (`Status Logistics Ltd` and a property `status`, `Ana Canal` and `canal`).

After this slice the dialects report the names each request forwards unchanged (its
**identifiers**), name linking never replaces such a word in lower case, a contextual detector
never reports a tool name that holds an underscore, and the audit compares `model` as a whole
value. Measured below: 79 of 630 requests rejected become 14.

## Depends on

Slice 23 (v0.9.0 released). Every earlier slice is merged.

## Decisions taken with the maintainer before implementation (2026-11-28)

1. **Identifiers are never lower-case forms.** The words a request uses as identifiers (its
   tool and function names, and the property names and `required` entries of its tool and
   output schemas) are treated in that request as common words are for persons (slice 17): a
   name word whose key is an identifier is replaced only where it starts with an upper-case
   letter, for persons and organisations alike. 52 parameter-name rejections become 8; the 8
   left are words the model takes on their own (`The manager to look up.`), which stay
   rejected. Rejected: leaving it to the allow list, one word at a time. The cost is the
   residual risk of slice 17, limited to words the request already sends unchanged: in
   `report the status`, with the organisation `Status Logistics Ltd` and a property `status`,
   `status` is sent as written, whichever it means.
2. **The audit compares `model` as a whole value.** The value of the top-level `model` field is
   not searched for terms; the request is rejected when it equals a detected value
   (`"model": "Juan Pérez"`). The text is still replaced (`You are [PERSON_1], ...`). The
   model id is the same whatever the text says, so a detected word inside it (`claude` in
   `claude-sonnet-5-5`, or the account's organisation in a fine-tuned id) tells the provider
   nothing about the text. 7 rejections become 0. Rejected: leaving it to the allow list, which
   for `Claude` forwards that first name on its own in every text; and a contextual detector
   never reporting a word of the model's name, which forwards a person called Claude whom only
   the ML layer finds (backlog §17).
3. **Contextual detectors never report a tool name that holds an underscore.** A span of a
   contextual detector whose key is the key of one of the request's tool names, written with
   `_`, is dropped, as a role-word span is (slice 23). 20 tool-name rejections become 6; the 6
   left are `CreateUser` and `searchOrders`. A person's name never holds an underscore, so this
   forwards a name only when a tool is called like someone's user name (`juan_perez`), the text
   mentions it, and only the ML layer finds it; that name is in the tool definitions unchanged
   anyway. Rejected: any tool name, which also forwards a tool called like a person (`ana`,
   `McDonald`) when only the ML layer finds the name in the text; and leaving it to the allow
   list.

## Decisions made while writing this spec

These follow from the decisions above or from the existing contracts. They are binding.

- **Identifiers are reported by the dialects, from fixed fields.** The engine and the audit
  are core modules and know no request shape (architecture §1). Each dialect lists the fields
  (under Specification); a name it does not list keeps today's behaviour, which fails closed.
  Names are reported whatever `policy.tool_definitions` says, because they are forwarded
  unchanged either way. A name that is not a string is ignored: names are not slots and are
  never validated (the provider does that).
- **No slot changes.** Slots, their order, labels and placeholder numbering are unchanged. A
  request without identifiers gives the output it gives today; so do the evaluation harness,
  `aliasgate demo` and `aliasgate check`, which pass none.
- **Identifiers change lower-case eligibility only.** No span is dropped because its key is an
  identifier: a word the model takes on its own (`manager`) is still replaced, and the audit
  still rejects the request when the word is also a property name. That is option C of backlog
  §17, rejected because a name found only by the ML layer that is also a property name (slice
  21's property `Juan Pérez`) would be forwarded in the text too. Capitalised forms stay
  protected: `Status confirmed it.` gives `[ORG_1_B] confirmed it.`, a capitalised entity that
  the audit finds only where a match starts with an upper-case letter, so the lower-case
  property `status` does not reject it.
- **Persons and organisations alike.** For persons, an identifier joins `COMMON_WORDS` as a
  reason not to be lower-case eligible (§4.3 step 2b). For organisations, a distinctive word
  whose key is an identifier is not lower-case eligible either; it stays a distinctive word, so
  its capitalised form is still a form of the organisation. Unlike a common word, an identifier
  is not removed from the content words.
- **Tool names by key, written with an underscore.** The underscore test reads the tool name as
  the request writes it (U+005F); the comparison with a span uses `normalize_key`, as role words
  do, so `Create_User` in the text is dropped for a tool `create_user`. Only contextual
  detectors are filtered, before the allow list and overlap resolution, and only a span that is
  exactly a tool name: `the create_user tool` is kept. The dictionary and the rules are not
  filtered.
- **`model` only, at the top level, as a string.** Both routes, `count_tokens` included. A
  `model` that is not a string, and a `model` key anywhere else, are searched as today. The key
  `model` itself is searched like every key. The comparison is by key (`normalize_key` of the
  value against each entity's key), so case and width do not hide a detected value.
- **Public interfaces.** `PreparedRequest` gains `identifiers()` and `tool_names()` and two
  keyword arguments; `Pseudonymizer.pseudonymize` and `analyze` gain `identifiers` and
  `tool_names`; `audit_outbound` gains `whole_fields`. Each defaults to empty, so every existing
  caller keeps its output. The architecture is updated in the same pull request.
- **No configuration, no metric.** As in slice 23: the allow list remains the operator's tool,
  and a count of dropped spans would measure the model, not the gateway.

## Found while specifying (prototype of 2026-11-28, outside the repository, synthetic data)

Reproduction through the gateway, in process, with a mocked upstream and the default ML model
(`urchade/gliner_multi_pii-v1` at its pinned revision, threshold 0.4, offline). Each request had
a system prompt, a user turn, an assistant turn with a tool call (unless the row says
otherwise), a tool result and a last user turn, on both routes: `gpt-4.1-mini` on OpenAI,
`claude-sonnet-5-5` on Anthropic. The prototype changed the engine, the audit and the proxy as
this file specifies, except that the proxy collected the names from the body itself (every
`properties` key and `required` entry, and the `name` of every tool, tool call and tool choice).

| Case | v0.9.0 | Prototype |
|---|---|---|
| 20 English parameter names (`customer`, `owner`, `plan`, `team`, `manager`, `status`, `country`, `product`, ...), one tool property each, described as `<Name> name.`, `The <name>.`, `Name of the <name>.`, `The <name> to look up.` or `<Name> ID.`, with the call in the history: 200 requests | 48 rejected, 24 per route: 19 names with `<Name> name.`, 3 with `<Name> ID.`, 2 with `The <name> to look up.` | 4 rejected: `manager` and `department` with `The <name> to look up.`, on both routes |
| the same without the call: 200 requests | 4 rejected (the same 2 names, on both routes) | 4 rejected |
| 19 Spanish parameter names with `Nombre del <name>.` or `El <name>.`, with and without the call: 152 requests | forwarded | forwarded |
| 10 texts naming the model (`You are Claude, ...`, `Claude, answer in one sentence.`, `Eres Claude, ...`, `You are Sonnet, ...`, `Opus will review this later.`, `You are built on GPT-4.1. ...`, `You are ChatGPT, ...`, `As GPT, answer briefly.`, `Eres GPT, ...`) as the system prompt: 20 requests | 7 rejected: `Claude` 4 and `Sonnet` 1 with `claude-sonnet-5-5`, `GPT` 2 with `gpt-4.1-mini` | forwarded, the names still replaced in the text |
| 7 tool names (`create_user`, `lookup_order`, `send_invoice`, `get_customer`, `update_ticket`, `searchOrders`, `CreateUser`) named in 4 texts (`Call <tool> first.`, `Use <tool> to find it.`, `Usa <tool> para buscarlo.`, `Primero llama a <tool>.`), the tool defined and called: 56 requests | 20 rejected: `create_user` 6, `get_customer` 6, `CreateUser` 4, `update_ticket` 2, `searchOrders` 2 | 6 rejected: `CreateUser` and `searchOrders` |
| neutral texts | forwarded | forwarded |
| ML off, dictionary `Status Logistics Ltd` (ORG) and `Ana Canal` (PERSON), a property `status` or `canal` and the call in the history, the word in lower case (`report the status`, `confirma el canal`) or capitalised (`Status confirmed it.`, `Canal ya lo sabe.`): 8 requests | 8 rejected | forwarded: `the status` and `el canal` as written, `[ORG_1_B] confirmed it.`, `[PERSON_1_B] ya lo sabe.` |

Totals with the ML layer: 79 of 630 rejected under v0.9.0, 14 with the prototype. Where the
audit found the value under v0.9.0: the schema's property name and `required` entry for every
parameter-name rejection (the variant came from the argument key in 44 and was the model's own
span in 8), `model` for the 7 model-name rejections, the tool definition and the call for the
20 tool-name rejections.

**Provider facts** (checked 2026-11-28). Anthropic tool names must match
`^[a-zA-Z0-9_-]{1,128}$` (tool-use docs, "Define tools"); OpenAI function names are a-z, A-Z,
0-9, underscores and dashes, at most 64 (openai-python `FunctionDefinition.name`). Anthropic
rejects schema property keys that do not match `^[a-zA-Z0-9_.-]{1,64}$` (the API's error, as
reported in public issues; the docs do not state it), so a property renamed to `[PERSON_1]`
would be refused there. That is why property names stay unchanged (slice 21) and this slice
works on linking instead.

**Evaluation.** With the prototype, the six evaluation reports are identical to v0.9.0's:
rules only on the synthetic corpus, the person and organisation corpora with their
configurations, and the same three with the ML layer on. The harness passes no identifiers.

**Test changes.** With the prototype applied on its own, none of the 2588 tests changed. mypy
needs the new keywords on `_TamperingPseudonymizer.pseudonymize` in
`tests/eval/test_metrics.py`, which overrides the engine's method; it is listed under Tests.

## Decisions made while implementing

- **No deviation from this file.** The dialects collect the names after the walk, from the
  body, with small readers that accept any shape (`_tool_names`, `_schema_identifiers`), so a
  name never raises and never changes a slot. `schema_names` and `slots_for_schema_values` share
  one iterative walk (`_walk_schema`) and one table lookup (`_subschemas`), so they follow the
  same keywords by construction. `PreparedRequest.identifiers()` adds the tool names itself.
- **The audit keeps the key.** `whole_fields` replaces the value of such a field by `null` in the
  searched copy, so the key `model` is still searched like every key, as this file says.
- **Tests beyond the list.** Tool names compared by key (`Create_User` for a span `create_user`),
  a tool name that is only an identifier (still replaced), the key of a whole field still
  searched, a `model` holding a multi-word value, literals and short entities skipped in a whole
  field, and the OpenAI custom tool choice. A tool name written with a full-width underscore
  has no U+005F, so it is not filtered, as this file says.
- **Mutation checks.** 34 mutants, each killed by a test: identifiers ignored for persons, for
  organisations, compared without `normalize_key`, and dropping spans; tool names filtered for
  every detector, without the underscore test, and compared without `normalize_key`; the audit
  skipping `model`, dropping its key, searching it as before, and ignoring `whole_fields`; each
  keyword left out in the proxy; identifiers without the tool names; `schema_names` without
  `properties`, without `required`, and not recursive; and each listed field of both dialects
  left out. Two survived at first (an OpenAI message's `function_call.name` and Anthropic's
  `tool_choice.name`), because the tests named the same tool elsewhere; the tests now use names
  found only there.
- **Property runs.** The two new properties, the role-word property of slice 23 and the schema
  property of slice 22 passed with 20,000 examples each. A probe of 2,000 draws of the
  identifier property gave identifiers in 1,148, an identifier word in lower case in 865, one
  capitalised in 847, another name word in lower case in 1,091, and an identifier word in lower
  case before a capitalised one in 481.
- **`main`'s tests against the new code.** All 2,588 pass: no expectation changed.
- **ML check (real GLiNER, default model, offline).** Through the gateway, every row of the
  reproduction table behaves as the prototype column says: 14 of 630 requests rejected (the 8
  parameter-name rows of `manager` and `department`, and `CreateUser` and `searchOrders` 6), and
  the 8 dictionary requests forwarded with `the status`, `el canal`, `[ORG_1_B]` and
  `[PERSON_1_B]` as the table says. The 8 `ml` tests pass, the new one included. The six
  evaluation reports are byte-identical to `main`'s.
- **No real-provider request was sent.** This slice changes no request shape.

## Dependencies to add

None.

## Files

| File | Action |
|---|---|
| `src/aliasgate/dialects/base.py` | change: `PreparedRequest.identifiers()`, `tool_names()`; `schema_names` |
| `src/aliasgate/dialects/openai_chat.py`, `src/aliasgate/dialects/anthropic_messages.py` | change: report identifiers and tool names |
| `src/aliasgate/engine.py` | change: `identifiers` and `tool_names` |
| `src/aliasgate/audit.py` | change: `whole_fields` |
| `src/aliasgate/proxy/app.py` | change: pass them on; audit `model` whole |
| `tests/dialects/test_base.py`, `tests/dialects/test_openai_chat.py`, `tests/dialects/test_anthropic_messages.py` | change |
| `tests/test_engine.py`, `tests/test_audit.py` | change |
| `tests/proxy/test_app.py`, `tests/proxy/test_app_anthropic.py` | change |
| `tests/eval/test_metrics.py` | change: the test pseudonymizer's signature |
| `tests/detectors/test_gliner_real.py` | change: one `ml` test |
| `docs/architecture.md` | change: §2, §3.2, §4.1, §4.3, §6, §7, §8, §10 |
| `docs/usage.md` | change: §6.2, §6.3, fields forwarded unchanged, the `leak_audit_failed` row |
| `docs/threat-model.md` | change: residual risks 1 and 9 |
| `docs/plan/slice-10-audit-policy-metrics.md`, `docs/plan/slice-17-person-forms.md`, `docs/plan/slice-19-org-forms.md` | change: "Changed in slice 24" notes |
| `docs/plan/README.md`, `docs/plan/backlog.md`, `README.md` | change: status, backlog §17 |
| `CHANGELOG.md` | change: `Unreleased` entries |

The detectors, the mapping, the configuration, the CLI and the evaluation corpora do not
change.

## Specification

Read slices 17, 19, 21, 22 and 23, and architecture §3.2, §4.1, §4.3, §6 and §8, before
starting.

### Base (`dialects/base.py`)

```python
class PreparedRequest:
    def __init__(
        self,
        slots: list[Slot],
        finalizers: list[Callable[[], None]],
        *,
        identifiers: Iterable[str] = (),
        tool_names: Iterable[str] = (),
    ) -> None: ...
    def identifiers(self) -> frozenset[str]:
        """The names the request forwards unchanged: its tool and function names, and the
        property names and `required` entries of its tool and output schemas."""
    def tool_names(self) -> frozenset[str]:
        """The request's tool and function names, as written."""


def schema_names(schema: object) -> Iterator[str]:
    """Every key of a `properties` object and every string of a `required` list in the schema,
    in every subschema that `slots_for_schema_values` follows."""
```

`identifiers()` always includes every tool name. `schema_names` follows exactly the keywords of
the schema walk of slice 22 (the subschema tables), in the same order, and yields nothing for a
schema that is not an object; it never looks inside `enum`, `const`, `default` or `examples`
values. It raises nothing.

### Dialects

Each dialect reports, as strings found and ignoring any other value, whatever
`policy.tool_definitions` says:

- **OpenAI.** Tool names: `tools[].function.name`, `tools[].custom.name`, `functions[].name`,
  each message's `tool_calls[].function.name` and `tool_calls[].custom.name`, its
  `function_call.name`, the `name` of a message whose role is `function`,
  `tool_choice.function.name`, `tool_choice.custom.name` and the top-level legacy
  `function_call.name`. Schema names (`schema_names`) of each tool's `function.parameters`, each
  legacy function's `parameters` and `response_format.json_schema.schema`.
- **Anthropic.** Tool names: `tools[].name`, the `name` of each `tool_use` content block, and
  `tool_choice.name`. Schema names of each tool's `input_schema` and of
  `output_config.format.schema`.

The module docstrings say so. Slots, labels and finalizers do not change.

### Engine (`engine.py`)

```python
def pseudonymize(
    self,
    texts: Sequence[str],
    *,
    labels: Collection[int] = (),
    identifiers: Collection[str] = (),
    tool_names: Collection[str] = (),
) -> PseudonymizedBatch: ...
```

`analyze` takes the same keywords, and both share one analysis, so they agree.

- **Tool names.** In `_detect`, a span of a contextual detector is dropped when its key is a
  role word or the `normalize_key` of a tool name that contains `_` as written. The spans of
  the literal detector and of `detectors` are not filtered.
- **Identifiers.** Name linking takes the keys (`normalize_key`) of the identifiers, empty
  keys left out. A person's name token or name part whose key is an identifier key is not
  lower-case eligible, as a common word is not. An organisation's distinctive word whose key is
  an identifier key is not lower-case eligible either, and stays a distinctive word. Nothing
  else changes: spans are never dropped because of an identifier, and with no identifiers the
  output is the one the engine gives today.

The class docstring says that a contextual detector never reports a role word or a tool name
with an underscore on its own, and that identifiers are never lower-case forms.

### Audit (`audit.py`)

```python
def audit_outbound(
    payload: object,
    mapping: Mapping,
    *,
    min_length: int,
    whole_fields: Collection[str] = (),
) -> AuditResult: ...
```

When `payload` is an object, the string value of each top-level field named in `whole_fields`
is not searched. Such a field counts as holding an entity (of those the audit checks) when
`normalize_key` of its value equals the entity's key. Every other string and every key, the
field's own key included, is searched as before. The docstring says so.

### Proxy (`proxy/app.py`)

The proxy passes `identifiers=prepared.identifiers()` and `tool_names=prepared.tool_names()` to
`pseudonymize`, and `whole_fields=("model",)` to the audit, as a module constant, on both
routes.

### Architecture (`docs/architecture.md`)

- §2, a new row. **Identifier**: a name a request forwards unchanged, as its dialect reports
  it: tool and function names, and the property names and `required` entries of tool and output
  schemas (slice 24).
- §3.2, after the role-word paragraph: a span of a contextual detector whose key is a tool name
  of the request written with an underscore is dropped too, for the same reason; only an exact
  match, the dictionary and the rules not filtered.
- §4.1: the `pseudonymize` signature with the two keywords; the "With no labels" sentence gets
  the tool-name exception and says that with no identifiers name linking is unchanged; the
  harness, `demo` and `check` pass none.
- §4.3: step 1 drops the tool-name spans of contextual detectors too; in step 2b, a person's
  candidate is lower-case eligible when its key is neither a common word nor an identifier, and
  an organisation's distinctive word is lower-case eligible when written capitalised and its
  key is not an identifier.
- §6: the `PreparedRequest` block with `identifiers()` and `tool_names()`, and a paragraph on
  what each dialect reports and why.
- §7: the engine call passes identifiers and tool names; the audit compares `model` whole.
- §8: the audit row says that the top-level `model` value is compared as a whole value; a
  paragraph gives the reason (decision 2).
- §10, a new row. Decision: identifiers are never lower-case forms, contextual detectors never
  report a tool name with an underscore, and the audit compares `model` whole (slice 24).
  Rejected: renaming property names (Anthropic refuses such keys), dropping every span equal to
  an identifier (backlog §17 option C), any tool name, a contextual detector skipping the
  model's name. Reason: each kept rule forwards nothing the request does not already send
  unchanged, except the cases named in the threat model.

### Documentation

- `docs/usage.md`, §6.2, the bullet on extra detections that reject a request: since slice 24 a
  parameter name is not replaced in lower case through name linking, the model's name in the
  text no longer rejects the request, and a tool name with an underscore is never reported by
  the ML layer. What can still cause it: a property name that the model takes on its own
  (`The manager to look up.`), a tool name without an underscore (`CreateUser`), and a
  dictionary term that is a role word. The workaround stays the allow list, which costs nothing
  for tool and property names.
- `docs/usage.md`, §6.3: the words a request uses as identifiers are treated like the common
  words in that request: replaced only where capitalised (`the status` with a property
  `status`).
- `docs/usage.md`, "Fields forwarded unchanged": the leak audit compares `model` as a whole
  value.
- `docs/usage.md`, the `leak_audit_failed` row: drop the model's name from the typical causes
  of the ML case; keep a property name the model takes on its own and a tool name without an
  underscore.
- `docs/threat-model.md`, residual risk 1: a request's identifiers join the common words that
  are sent as written in lower case, which only concerns words the request already sends
  unchanged. Residual risk 9: `model` is compared whole, and a tool name with an underscore that
  only the ML layer finds in the text is sent as written.
- Slices 10, 17 and 19: a "Changed in slice 24" note where each defines the audit's search, the
  lower-case eligibility of person forms, and that of organisation forms.
- `CHANGELOG.md`, under `Unreleased`:
  - `Fixed`: with the ML layer on, requests were rejected with `leak_audit_failed` when the
    model took a parameter description (`Customer name.`), the model's name (`You are Claude`)
    or a tool name in the text (`Call create_user first.`) for a name; and a dictionary name
    holding a property name (`Status Logistics Ltd` with a property `status`) caused every
    request using that word in lower case to be rejected.
  - `Changed`: a word a request uses as an identifier is replaced through name linking only
    where capitalised; the leak audit compares `model` as a whole value; the ML layer never
    reports a tool name holding an underscore.
- Backlog §17: closed by this slice, except a property name the model takes on its own, a tool
  name without an underscore, and a dictionary term that is a role word, each a rejection with
  the allow list as the workaround.

## Tests

Synthetic values only: `Ana Canal`, `Status Logistics Ltd`, `Juan Pérez` and `ACME Corporation`
from the proxy dictionary, `Claude` and plain words. Write non-ASCII characters with `\u`
escapes.

### Changed (not an expectation)

`tests/eval/test_metrics.py`: `_TamperingPseudonymizer.pseudonymize` takes and passes on
`identifiers` and `tool_names`, so that it still overrides the engine's method under mypy.

### New tests

`test_base.py`

- `schema_names` yields the property names and `required` entries at every depth the schema walk
  follows (nested `properties`, `items`, `anyOf`, `$defs`), and nothing from `enum`, `const`,
  `default` or `examples` values, a property named `properties` included; a schema that is not
  an object yields nothing.
- `PreparedRequest` reports no identifiers and no tool names by default, and every tool name
  is also an identifier.

`test_openai_chat.py`, `test_anthropic_messages.py`

- A request with every listed field reports exactly the expected identifiers and tool names, the
  same with policy `tool_definitions` off; names that are not strings are ignored.
- The texts, labels and the body written by `apply` are the same as without the new reporting
  (an existing full-request fixture, compared before and after).

`test_engine.py`

- With `person_tokens`, a dictionary person `Ana Canal` and identifiers `{"canal"}`:
  `Llama a Ana Canal y confirma el canal.` and a label `canal` give
  `Llama a [PERSON_1] y confirma el canal.` and `canal`, and `Canal ya lo sabe.` gives
  `[PERSON_1_B] ya lo sabe.` Without identifiers, `el canal` and the label are replaced as
  today.
- With `org_tokens`, a dictionary organisation `Status Logistics Ltd` and identifiers
  `{"status"}`: `report the status` is unchanged and `Status confirmed it.` gives
  `[ORG_1_B] confirmed it.`
- Identifiers are compared by key: `{"CANAL"}` and full-width letters act like `{"canal"}`.
- A contextual span whose key is an identifier is still replaced (`manager` with identifiers
  `{"manager"}`).
- A contextual detector's span `create_user`, with tool names `{"create_user"}`, is not
  replaced and `analyze` reports none; also `Create_User`. The same span from a detector in
  `detectors` is replaced. A span `CreateUser` with tool names `{"CreateUser"}` is replaced. A
  longer span (`the create_user tool`) is replaced.
- A dropped tool-name span hides nothing: as the role-word test of slice 23, with
  `create_user` at 0.95 and `create_user Ana Ruiz` at 0.9 from two contextual detectors.
- `analyze` and `pseudonymize` agree with identifiers and tool names given.
- property: for any texts, `pseudonymize(texts)` equals `pseudonymize(texts, identifiers=(),
  tool_names=())`, and equals the output with identifiers and tool names that share no key with
  any word of the texts.
- property: for a person drawn from a pool and identifiers drawn from its name words, every
  occurrence of an identifier word on its own that starts in lower case stays as written, and
  every one that starts in upper case is replaced.

`test_audit.py`

- With `whole_fields=("model",)` and an entity `Claude`: `{"model": "claude-sonnet-5-5"}` is
  clean; `{"model": "Claude"}`, `{"model": "CLAUDE"}` and full-width letters are found; a nested
  `{"x": {"model": "claude-x"}}` and a top-level list `{"model": ["claude"]}` are found; a
  payload that is not an object is searched as before. Without `whole_fields`, the first payload
  is found, as today.

Proxy tests (`test_app.py`, `test_app_anthropic.py`), both routes, with a contextual
`WordListDetector` passed as `contextual=`:

- A tool property `customer` described as `Customer name.`, the detector finding
  `Customer name`, and a call in the history with the argument key `customer`: 200, the
  upstream gets the description `[PERSON_1].` and the key `customer`.
- A system prompt naming the model, the detector finding the name (`You are GPT.` with
  `gpt-example` on OpenAI, `You are Claude.` with `claude-example` on Anthropic): 200, the
  upstream gets `You are [PERSON_1].` and the model unchanged. A request whose `model` equals
  the dictionary value `Juan Pérez` named in the text: 500 `leak_audit_failed`.
- A text `Call create_user first.` with the tool `create_user` defined and called, the detector
  finding `create_user`: 200, the text unchanged. The same with `CreateUser`: 500
  `leak_audit_failed`.

`test_gliner_real.py` (marked `ml`)

- With the real model and the default settings, `Customer name.` and a label `customer` with
  identifiers `{"customer"}` give `[PERSON_1].` and `customer` (under v0.9.0 the label became
  `[PERSON_1_B]`), and `Call create_user first.` with tool names `{"create_user"}` is unchanged.

Evaluation: every gate in `tests/eval` passes unchanged. Record in the pull request that the
evaluation reports, with and without the ML layer, are the same as before.

Mutation: in turn, ignore identifiers for persons, for organisations, drop spans whose key is an
identifier, filter tool names for every detector, drop tool names without the underscore test,
compare tool names without `normalize_key`, skip `model` entirely in the audit, compare `model`
nested, and leave out each keyword in the proxy. Confirm that a test fails each time.

## Acceptance checklist

- [ ] Every row of the reproduction table behaves as the prototype column says, on both routes,
      with the real model (record the counts in the pull request).
- [ ] The dialects report the listed identifiers and tool names, whatever the policy, and their
      slots are unchanged.
- [ ] Identifiers are never lower-case eligible; no span is dropped because of one.
- [ ] A contextual span equal to a tool name with an underscore is dropped before overlap
      resolution; other detectors and longer spans are kept.
- [ ] The audit compares the top-level `model` string as a whole value, and nothing else.
- [ ] Every pre-existing test passes unchanged; only the test pseudonymizer's signature changes.
- [ ] The evaluation reports are unchanged, with and without the ML layer.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, usage, threat model, slices 10, 17 and 19, backlog §17 and CHANGELOG are
      updated in the same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- A property name that the model takes on its own (`manager`), a tool name without an
  underscore (`CreateUser`, `searchOrders`), and a dictionary term that is a role word: they
  stay rejections, with the allow list as the workaround (backlog §17).
- Renaming tool names, property names or `required` entries.
- Other fields forwarded unchanged (ids, `type` values, provider options).
- Telling the operator which word or field made the audit reject a request.
- Changes to the detectors, the mapping, the configuration, the CLI or the evaluation corpora.
