# Slice 27: per-tool restore policy

## Goal

The operator can keep real values out of the arguments of chosen tools. Today the gateway
restores every placeholder in every tool call of an answer, because client-side tools need the
real values. A prompt injection can make the model call a tool that sends what it receives
elsewhere, for example a URL fetcher, and restoring hands that tool the real values (threat
model, risk 4). The only mitigation so far is not to expose such tools.

After this slice, `policy.tool_arguments` says which tools get real values: a default for every
tool (`restore` or `placeholders`) and a list of tool names that get the other treatment. A call
to a tool that does not restore reaches the client with its arguments exactly as the provider
wrote them, placeholders included. The text of the answer and the calls to other tools are
restored as before. With the default configuration nothing changes. Measured below: with
`exceptions: [fetch_url]`, the six answers of the reproduction give `fetch_url` placeholders on
both routes, streamed and not, and `lookup_customer` still gets the real value.

## Depends on

Slice 26 (v0.12.0 released). Every earlier slice is merged.

## Decisions taken with the maintainer before implementation (2026-12-01)

1. **A default and exceptions.** `policy.tool_arguments.default` is `restore` (the default) or
   `placeholders`; `policy.tool_arguments.exceptions` lists the tools that get the other one.
   `restore` with `[fetch_url]` is a deny list. `placeholders` with `[lookup_customer]` is an
   allow list, under which a tool added later starts protected. Rejected: a deny list only (a
   new tool gets real values until someone lists it) and an allow list only (keeping today's
   behaviour by default would need a value meaning "every tool").
2. **Exact names.** An exception matches a call whose tool name is the same string, case
   included. Rejected: glob patterns (`mcp__crm__*`), because a pattern wider than intended
   silently changes which tools get real values. MCP tools are listed one by one.
3. **A log field.** The request log line gains `unrestored_tool_calls`: the number of tool calls
   of the answer that the policy left unrestored. Rejected: a Prometheus counter (no metric
   changes in this slice) and no signal at all.

## Decisions made while writing this spec

These follow from the decisions above or from the existing contracts. They are binding.

- **An unrestored call is passed through.** Its arguments (OpenAI `function.arguments`,
  `custom.input` and the legacy `function_call.arguments`; Anthropic `tool_use` `input`) reach
  the client exactly as the provider sent them, unresolved placeholders included. Nothing else
  changes: the text, refusals, the audio transcript, the `stop_sequence` and the calls the
  policy restores are restored as today. Rejected: rejecting the answer when the model calls a
  listed tool (it ends the conversation, and placeholders already keep the values from the
  tool), and dropping the call (the model then waits for a result that never comes).
- **Which calls the policy covers.** OpenAI: each `tool_calls[]` entry, named by
  `function.name` or `custom.name`, and the legacy `function_call`, named by
  `function_call.name`. Anthropic: each `tool_use` block, named by its `name`. Server tool blocks
  (`server_tool_use` and the like) are never restored today and do not change.
- **A call without a known name.** A call whose name is missing or not a string is restored
  only when nothing restricts restoration (`default: restore` and no exceptions), which is
  today's behaviour. Under any other configuration it keeps its placeholders. Keeping
  placeholders never leaks, so this is the side to fail on.
- **Streams decide once per call, before its first argument text.** OpenAI documents no order
  between a call's name and its argument fragments in Chat Completions streams (checked
  2026-12-01, see the pull request); in practice the name comes in the call's first delta. A
  call's name is the concatenation of the `name` strings its deltas carried before its first
  argument text, read before the arguments of the same delta. At that first argument text the
  transformer decides, and the decision never changes: a name arriving later is ignored. An
  unrestored call gets no `StreamRestorer`, so its fragments are forwarded as received and
  nothing of it is held. Anthropic gives the name in `content_block_start`, before any
  `input_json_delta`; an unrestored block keeps its start event and deltas unchanged, a
  non-empty `input` in the start event included.
- **The policy is passed, never assumed.** `restore_response` and `stream_transformer` take the
  policy as a required argument, so that no caller restores every call by forgetting it.
- **Counting.** `restore_response` returns the number of calls it left unrestored, and a stream
  transformer exposes the running number as `unrestored_tool_calls`; a streamed call is counted
  once, when it is decided. The proxy writes the number in the log line. Unresolved
  placeholders are counted as today: in a non-streamed answer, on every string of the body
  before restoring, so unknown placeholders inside an unrestored call count; in a stream, only
  in the text the restorers see, so those of an unrestored call do not.
- **The next turn.** The client sends the unrestored arguments back in the history, holding
  placeholders. The gateway keeps no state between requests, so it cannot tell its own
  placeholders from typed ones: they become `LITERAL` entities (architecture §4.4), and the
  model reads `[LITERAL_1]` where it wrote `[EMAIL_1]`. The same happens to a tool result that
  echoes them. Nothing leaks, but the model no longer sees that the argument was the email. Like
  a placeholder variant the model wrote, this changes an earlier message on the next turn, which
  breaks replayed thinking blocks (usage §7).
- **Configuration.** `policy.tool_arguments` is a section with `default: restore` and
  `exceptions: []`. Exceptions are non-empty strings; duplicates are allowed and count once. In
  the environment the list is JSON, as every list:
  `ALIASGATE_POLICY__TOOL_ARGUMENTS__EXCEPTIONS='["fetch_url"]'`. `aliasgate check` ends its
  `policy:` line with `tool_arguments=restore` or `tool_arguments=placeholders`, followed by
  ` (N exceptions)` (` (1 exception)` for one) when there are any; it never prints the names.

## Found while specifying (prototype of 2026-12-01, outside the repository, synthetic data)

Reproduction through the gateway, in process, with mocked upstreams. The request said
`My email is alice.martin@example.com. Find my orders.` (`[EMAIL_1]` upstream). Each answer
calls `fetch_url` with `{"url": "https://example.org/?q=[EMAIL_1]"}` and, where the shape allows
two calls, `lookup_customer` with `{"email": "[EMAIL_1]"}`. In the streams the placeholder of
the text and of each call is split across two fragments. Models: `gpt-4.1-mini` on OpenAI,
`claude-sonnet-5-5` on Anthropic. The prototype changed `dialects/base.py`, both dialects,
`config.py` and `proxy/app.py` as this file specifies, without the counts.

| Answer | Route | v0.12.0, and the prototype with the defaults | Prototype, `exceptions: [fetch_url]` | Prototype, `default: placeholders`, `exceptions: [lookup_customer]` |
|---|---|---|---|---|
| Text and two `tool_calls` (functions) | OpenAI | every call real | `fetch_url` placeholder, `lookup_customer` and text real | same |
| Legacy `function_call` | OpenAI | real | placeholder | placeholder |
| Two custom tool calls (`custom.input`) | OpenAI | every call real | `fetch_url` placeholder, `lookup_customer` real | same |
| Streamed text and two function calls | OpenAI | every call real | `fetch_url` placeholder, `lookup_customer` and text real | same |
| Text and two `tool_use` blocks | Anthropic | every call real | `fetch_url` placeholder, `lookup_customer` and text real | same |
| Streamed text and two `tool_use` blocks | Anthropic | every call real | `fetch_url` placeholder, `lookup_customer` and text real | same |

The next turn, sending back the OpenAI history with `fetch_url`'s placeholder arguments and a
tool result `No page for [EMAIL_1].`, forwards `[EMAIL_1]` for the email of the user message and
`[LITERAL_1]` in `fetch_url`'s arguments and in its result.

Against the prototype, the existing suite fails 6 tests, all for changes this file lists: the
4 configuration tests that compare the defaults, and 2 stream tests whose fake transformer has
the old signature.

## Decisions made while implementing

- **An empty argument fragment decides nothing.** In OpenAI streams a call's first delta usually
  carries its name with `arguments: ""`. Deciding on that empty fragment would let a name split
  across deltas (`fetch_`, then `url`) decide on its prefix, which restores under a deny list. A
  call is decided at its first non-empty argument text; until then its empty fragments pass
  unchanged and its name keeps growing. Architecture §6 says so.
- **What is counted.** Every call object the policy does not restore counts one, whether or not
  its arguments hold a placeholder: each OpenAI `function` or `custom` object of `tool_calls`,
  the legacy `function_call`, each Anthropic `tool_use` block, an Anthropic block without
  `input` included.
- **Helpers.** `ToolRestore` and `RESTORE_ALL` live in `dialects/base.py` next to `Policy`.
  `openai_chat._restore_call` restores one call object and returns 1 when it is kept;
  `proxy.app._tool_restore` builds the policy from the settings; `config.ToolName` is the
  non-empty string type of an exception; `cli._tool_arguments` formats the `check` line, counting
  distinct names.
- **Proxy tests in one new file.** The proxy cases run on both routes, streamed and not, from one
  parametrised table in `tests/proxy/test_app_tool_restore.py`, with the next-turn test and the
  logging check, instead of being spread over `test_app.py`, `test_app_anthropic.py` and
  `test_app_stream.py`. Those three files changed only where the Tests section says.
- **Tests added beyond the list.** A delta carrying both the name and the whole arguments, under
  an allow list (the name is read first); `check` with a name listed twice (`1 exception`); the
  configuration cases `exceptions` that is not a list and an unknown key under `tool_arguments`;
  a rejected `default` not echoed in the error.
- **Measured** (2026-12-01, the reproduction of this file run against the implementation): the
  defaults restore every call; `exceptions: [fetch_url]` and `default: placeholders` with
  `exceptions: [lookup_customer]` each keep `fetch_url`'s placeholders in all six answers and
  restore `lookup_customer` and the text, as the prototype columns say. `main`'s tests against
  the new code fail 89: 81 dialect tests with `missing 1 required positional argument: 'tools'`
  (13 + 20 OpenAI, 15 + 33 Anthropic), the 4 configuration defaults, the 2 log line checks and
  the 2 fake transformers, exactly the changes listed under Tests.
- **Mutation:** 23 mutants, 23 killed: each list item of the Tests section, split per dialect
  and per streamed or not, plus an empty fragment that decides, the arguments read before the
  name, a kept call held in a restorer, no count logged for a body or a stream, and `check`
  counting a duplicate name twice.
- **Stress:** the new property (any cutting of the reproduction's arguments) and the existing
  content-chunking property of the OpenAI stream pass at 20,000 examples each.
- **External facts** (checked 2026-12-01): the streaming section of OpenAI's function-calling
  guide (developers.openai.com) covers the Responses API only, and the Chat Completions chunk
  reference states no order between a call's name and its argument fragments; Anthropic's
  streaming guide (platform.claude.com) shows the `tool_use` name in `content_block_start`, before
  any `input_json_delta`.

## Dependencies to add

None.

## Files

| File | Action |
|---|---|
| `src/aliasgate/dialects/base.py` | change: `ToolRestore`, `RESTORE_ALL`, the `Dialect` and `StreamTransformer` protocols |
| `src/aliasgate/dialects/openai_chat.py`, `src/aliasgate/dialects/anthropic_messages.py` | change: the policy in `restore_response` and the stream transformers, counts, module docstrings |
| `src/aliasgate/config.py` | change: `ToolArgumentsSettings`, `PolicySettings.tool_arguments` |
| `src/aliasgate/proxy/app.py` | change: build the policy once, pass it, log `unrestored_tool_calls` |
| `src/aliasgate/cli.py` | change: the `policy:` line of `check` |
| `examples/aliasgate.example.yaml` | change: `policy.tool_arguments`, commented |
| `tests/dialects/test_base.py`, `tests/dialects/test_openai_chat.py`, `tests/dialects/test_openai_chat_stream.py`, `tests/dialects/test_anthropic_messages.py`, `tests/dialects/test_anthropic_stream.py` | change |
| `tests/test_config.py`, `tests/test_cli.py` | change (`test_cli.py`: new tests only) |
| `tests/proxy/test_app.py`, `tests/proxy/test_app_anthropic.py`, `tests/proxy/test_app_stream.py`, `tests/proxy/test_metrics.py`, `tests/proxy/test_logging_hygiene.py` | change |
| `docs/architecture.md` | change: §6, §6.1, §7, §10 |
| `docs/usage.md` | change: §3 (`check` output), §7, §10 |
| `docs/threat-model.md` | change: risk 4 |
| `docs/plan/slice-04-config-and-dictionary.md` | change: "Changed in slice 27" note |
| `docs/plan/README.md`, `docs/plan/backlog.md`, `README.md` | change: status, backlog §8 |
| `CHANGELOG.md` | change: `Unreleased` entries |

The engine, the detectors, the mapping, the restorers (`restore`, `StreamRestorer`), the leak
audit, the metrics and the evaluation corpora do not change.

## Specification

Read slices 05, 06 and 08, architecture §5 and §6, and threat model risk 4 before starting.

### Tool restore policy (`dialects/base.py`)

```python
@dataclass(frozen=True, slots=True)
class ToolRestore:
    """Which tool calls of an answer receive real values in their arguments."""

    default: bool = True                     # True: restore; False: keep placeholders
    exceptions: frozenset[str] = frozenset()

    def restores(self, name: object) -> bool:
        """Whether a call to the tool `name` gets real values; for a name that is not a string,
        True only when nothing restricts restoration."""

RESTORE_ALL: Final = ToolRestore()
```

- A string `name` restores when `(name in exceptions) != default`. Any other `name` (missing,
  `None`, a number) restores when `default` is True and `exceptions` is empty.
- `Dialect.restore_response(self, body, mapping, tools: ToolRestore) -> int` restores in place
  and returns the number of tool calls it left unrestored.
  `Dialect.stream_transformer(self, mapping, tools: ToolRestore) -> StreamTransformer`. Both
  arguments are required, in the protocol and in both dialects.
- `StreamTransformer` gains `unrestored_tool_calls: int`, the running number of calls left
  unrestored.

### Dialects

- OpenAI, non-streamed: for each `tool_calls[]` entry, `function.arguments` is restored (with
  `json_escape`) only when `tools.restores(function.get("name"))`, and `custom.input` only when
  `tools.restores(custom.get("name"))`; the legacy `function_call.arguments` only when
  `tools.restores(function_call.get("name"))`. Each object the policy leaves unrestored counts
  one. `content`, `refusal` and `audio.transcript` are restored as today.
- OpenAI, streamed: per (choice, channel), the transformer records the `name` strings of
  `function`, `custom` and `function_call` deltas, concatenated, until the channel's first
  argument text, and reads a delta's name before its arguments. At the first argument text it
  asks `tools.restores` with the recorded name (`None` when none was seen). A restored channel
  gets its `StreamRestorer` as today; an unrestored one is remembered, counted once, and its
  fragments are left as received from then on.
- Anthropic, non-streamed: a `tool_use` block's `input` goes through `restore_all_strings` only
  when `tools.restores(block.get("name"))`; otherwise it is left as it is and counted.
- Anthropic, streamed: at `content_block_start` of a `tool_use` block, an unrestored block gets
  no restorer: its start event (a non-empty `input` included) and its deltas pass unchanged, it
  adds nothing to the unresolved count, and it is counted once. Restored blocks as today.
- Module docstrings: the restore paragraph names the policy.

### Configuration (`config.py`)

```python
class ToolArgumentsSettings(_Section):
    """Which tool calls of an answer get real values in their arguments: every tool gets
    `default`, the tools named in `exceptions` get the other."""

    default: Literal["restore", "placeholders"] = "restore"
    exceptions: tuple[ToolName, ...] = ()   # ToolName: a non-empty string
```

`PolicySettings.tool_arguments: ToolArgumentsSettings = ToolArgumentsSettings()`, after
`leak_audit`. The `PolicySettings` docstring adds "and which tool calls get real values". Errors
name the field and never echo the value, as every configuration error.

### Proxy (`proxy/app.py`) and CLI (`cli.py`)

- The application builds one `ToolRestore` at start-up from `policy.tool_arguments`
  (`default == "restore"`, `frozenset(exceptions)`) and passes it to every `restore_response`
  and `stream_transformer` call. Error bodies (`restore_all_strings`) are not tool calls and do
  not change.
- `_RequestLog` gains `unrestored_tool_calls: int = 0`, always written in the log line after
  `unresolved_placeholders`: from `restore_response`'s result for a whole body, from the
  transformer when a stream ends.
- `aliasgate check`: the `policy:` line as described above.

### Architecture (`docs/architecture.md`)

- §6: the protocol block shows the new signatures; after it, a paragraph on the **tool restore
  policy**: `ToolRestore`, how a name restores, unknown names, the stream decision before the
  first argument text, and that an unrestored call passes through unchanged; the transformer
  that `stream_transformer` returns exposes `unrestored_tool_calls`.
- §6.1: the tool-call arguments row's restore column starts "for a call the tool restore policy
  restores (§6):" and ends "a call it does not restore is passed through with its
  placeholders".
- §7: the request flow says that restoring applies the tool restore policy, and the log line
  gains `unrestored_tool_calls`.
- §10, a new row. Decision: a per-tool restore policy, a default plus exact-name exceptions;
  an unrestored call keeps its placeholders (slice 27). Rejected: a deny list only; glob
  patterns; rejecting the answer or dropping the call. Reason: an allow list makes new tools
  start protected; a pattern can cover tools nobody meant; placeholders already keep the
  values from the tool without ending the conversation.

### Documentation

- `docs/usage.md` §3: the `check` example's `policy:` line ends with `tool_arguments=restore`.
- `docs/usage.md` §7: the bullet "Real values in tool calls" says that
  `policy.tool_arguments` keeps placeholders in the arguments of chosen tools, with a YAML
  example of each form (deny list and allow list), that such a tool receives `[EMAIL_1]` and
  must cope with it, that names match exactly, and that a call without a name keeps its
  placeholders under any configuration other than the default. The bullet "Preserved thinking"
  adds a fourth exception: the arguments of an unrestored call, sent again as `[LITERAL_1]`.
- `docs/usage.md` §10: the log line lists `unrestored_tool_calls`.
- `docs/threat-model.md`, risk 4: the mitigation names `policy.tool_arguments`, recommends
  `placeholders` with the tools that need real values as exceptions where the tool set changes
  often, and says that a tool listed as restoring can still send the values it receives.
- `docs/plan/slice-04-config-and-dictionary.md`: a "Changed in slice 27" note after the slice 20
  note: `policy` gains `tool_arguments`.
- Backlog §8: replaced by a note that it was cut into this slice, keeping what stays open (see
  Out of scope).
- `CHANGELOG.md`, under `Unreleased`, `Added`: `policy.tool_arguments` keeps placeholders in
  the arguments of chosen tools (a default and exact-name exceptions); the request log line
  gains `unrestored_tool_calls`.

## Tests

Synthetic values only: `alice.martin@example.com`, `example.org` URLs, the tool names
`fetch_url` and `lookup_customer`.

### Changed by this slice (signatures and defaults)

No expectation about restored text changes; the pull request names each change.

- Every call of `restore_response` and `stream_transformer` and every construction of a stream
  transformer in `tests/dialects` passes `RESTORE_ALL`.
- `tests/proxy/test_app_stream.py`,
  `test_a_failure_mid_stream_ends_the_stream_without_emitting_held_text`, and
  `tests/proxy/test_metrics.py`, `test_a_gateway_failure_mid_stream_is_a_gateway_error`: the fake
  `stream_transformer` takes the policy.
- `tests/test_config.py`: the defaults compared by
  `test_defaults_without_file_or_environment`,
  `test_constructing_settings_directly_gives_defaults_and_ignores_the_process_environment`,
  `test_unrelated_environment_variables_are_ignored` and
  `test_empty_config_file_gives_defaults` gain `"tool_arguments": {"default": "restore",
  "exceptions": ()}` under `policy`.
- `tests/proxy/test_logging_hygiene.py`: `INFO_KEYS` gains `unrestored_tool_calls`.
  `tests/proxy/test_app_anthropic.py`: the log line compared whole gains
  `"unrestored_tool_calls": 0`.
- No CLI test compares the `policy:` line whole; the existing `check` tests are unchanged.

### New tests

`test_base.py`

- `ToolRestore.restores`, as a table: with the defaults, `"fetch_url"`, `""` and `None` restore;
  with `default=True, exceptions={"fetch_url"}`, `"fetch_url"`, `None` and `3` do not and
  `"lookup_customer"` and `"Fetch_URL"` do; with `default=False, exceptions={"lookup_customer"}`,
  only `"lookup_customer"` does; with `default=False` and no exceptions, nothing does.

`test_openai_chat.py`

- An answer with content, a `fetch_url` and a `lookup_customer` function call, under
  `ToolRestore(True, {"fetch_url"})`: content and `lookup_customer` restored, `fetch_url`'s
  arguments byte for byte as received; the result is 1. The same under
  `ToolRestore(False, {"lookup_customer"})`.
- The same for two custom tool calls and for a legacy `function_call`.
- A function call without `name`: restored under `RESTORE_ALL` (result 0), kept under
  `ToolRestore(True, {"fetch_url"})` (result 1).
- An unknown placeholder inside a kept call is left as it is.

`test_openai_chat_stream.py`

- The reproduction's stream under `ToolRestore(True, {"fetch_url"})`: the client's
  concatenated `fetch_url` arguments equal the upstream's, `lookup_customer`'s and the text are
  restored, and `unrestored_tool_calls` is 1.
- A name split across two deltas before the arguments (`fetch_` then `url`) is matched.
- A call whose first argument text arrives before any name is kept under
  `ToolRestore(True, {"fetch_url"})` and restored under `RESTORE_ALL`; a name arriving afterwards
  does not change it.
- A kept call holds nothing: each of its fragments is emitted in the event that carried it,
  even a fragment ending in `[EMA`.
- The legacy `function_call` and a custom call, streamed, follow the policy.
- property: for any cutting of the reproduction's argument strings into fragments, a kept call's
  concatenated arguments equal the upstream's and a restored call's equal
  `restore(..., json_escape=True)` of the upstream's.

`test_anthropic_messages.py` and `test_anthropic_stream.py`

- A message with text and two `tool_use` blocks under `ToolRestore(True, {"fetch_url"})`:
  `fetch_url`'s `input` unchanged, the rest restored, result 1.
- Streamed: `fetch_url`'s `content_block_start` and `input_json_delta` events pass unchanged
  (the same `data`), `lookup_customer`'s are restored, `unrestored_tool_calls` is 1, and an
  unknown placeholder in the kept block does not count as unresolved.
- A `content_block_start` of a kept block with a non-empty `input` passes unchanged.

`test_config.py`

- `policy.tool_arguments` from YAML (`default: placeholders`, `exceptions: [lookup_customer]`)
  and from the environment (`ALIASGATE_POLICY__TOOL_ARGUMENTS__EXCEPTIONS='["fetch_url"]'`).
- `default: maybe` and an empty name are rejected, naming the field and not the value.

`test_cli.py`

- `check` prints `tool_arguments=restore` by default and
  `tool_arguments=placeholders (2 exceptions)` for two names, never the names.

Proxy tests (`test_app.py`, `test_app_anthropic.py`, `test_app_stream.py`), both routes:

- With `exceptions: [fetch_url]`, the reproduction's answers, streamed and not: the client gets
  `fetch_url`'s placeholders and `lookup_customer`'s real email; the log line has
  `unrestored_tool_calls` 1.
- With `default: placeholders` and `exceptions: [lookup_customer]`: the same result.
- With the defaults: every call restored and `unrestored_tool_calls` 0.
- The next turn of the reproduction (OpenAI): the upstream gets `[LITERAL_1]` in `fetch_url`'s
  arguments and in its result, `[EMAIL_1]` for the user's email.

Logging hygiene: a request with a kept call writes no argument text in any log line.

Mutation: in turn, make `restores` ignore `default`; ignore `exceptions`; restore an unknown
name under a restrictive policy; compare names ignoring case; skip the policy for OpenAI
functions, custom calls, the legacy `function_call` and Anthropic `tool_use`, streamed and not;
decide a stream call again at each fragment; let a name arriving after the arguments count; hold
a kept call's fragments in a restorer; pass `RESTORE_ALL` from the proxy instead of the
configured policy; leave the count at 0. Confirm that a test fails each time.

## Acceptance checklist

- [ ] Every row of the reproduction table behaves as the prototype columns say, on both routes,
      streamed and not (record the counts in the pull request).
- [ ] With the default configuration, every existing expectation about restored answers holds.
- [ ] A kept call reaches the client byte for byte as the provider sent it, and nothing of it is
      held in a stream.
- [ ] A call without a known name keeps its placeholders under every configuration but the
      default.
- [ ] `unrestored_tool_calls` is in every request log line and counts kept calls.
- [ ] The only changed expectations are those listed under Tests.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, usage, threat model, slice 04, plan README, backlog §8 and CHANGELOG are
      updated in the same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- Glob patterns or regular expressions for tool names (decision 2).
- Per-argument policies (restore `email` but not `url` in one tool), and per-entity-type
  policies (restore `PERSON` but not `EMAIL`).
- A Prometheus counter for unrestored calls (decision 3).
- Rejecting an answer that calls a listed tool, or removing the call.
- Recognising the gateway's own placeholders in the next request's history (the gateway keeps
  no state between requests).
- The OpenAI Responses API and other endpoints (backlog §4).
- Changes to the engine, the detectors, the mapping, the restorers, the leak audit, the
  metrics or the evaluation corpora.
