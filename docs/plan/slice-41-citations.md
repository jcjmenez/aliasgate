# Slice 41: citations and audio transcripts of earlier answers never reach the provider

## Goal

A request no longer forwards the citations or the audio transcripts of earlier answers. The
gateway removes OpenAI `messages[].annotations`, the `transcript` of OpenAI
`messages[].audio` and the `citations` of Anthropic `text` blocks before it pseudonymises the
request, whatever the policy. The text the citations point into is still pseudonymised as
before. In an Anthropic stream, an `error` event now has its placeholders restored, as an
OpenAI stream's error chunk already has.

Before this slice both dialects walked the text of a message and ignored the citations beside
it. A client that sends an earlier answer back as it received it (the usual way to keep a
conversation) sends those citations too:
- OpenAI: `url_citation` objects with `title` and `url`;
- Anthropic: citation objects with `cited_text`, `document_title`, `title`, `url` and `source`.

The engine never read them, so a value that appeared only there reached the provider unchanged.
A value that also appeared in a text was found by the leak audit, and the request was rejected
with 500 `leak_audit_failed`. Found by the audit of 2026-12-10 (`reports/`, local). The security
review of this slice found the same gap in an OpenAI answer's `audio.transcript`, which the
gateway restores to real values in the answer and never read in a request (decision 4).

## Depends on

Slice 40 (merged). No pull request is open.

## Decisions taken with the maintainer before implementation (2026-12-11)

1. **OpenAI `annotations` are removed** from every message before forwarding, the way
   `user_location` is. The documented request shape of an assistant message has no
   `annotations` field (it lists `content`, `refusal`, `name`, `audio`, `tool_calls` and
   `function_call`): the field arrives only because clients echo the response message. Removing
   it leaves nothing to leak and cannot break the request's shape. A `url` cannot hold a valid
   placeholder (`format: uri`), so pseudonymising it was rejected. So was treating the field as
   uninspectable content, which would answer 422 to every web search conversation.
2. **Anthropic `citations` are removed** from every `text` block the dialect walks: `system`,
   message content and `tool_result` content. The block itself is still forwarded, with its text
   pseudonymised. Removing an optional field cannot make a request invalid. Pseudonymising
   `cited_text` could make a citation disagree with the document it cites, which
   `unsupported_content: pass` forwards unchanged. The cost: the model no longer sees which
   source an earlier answer cited (`cited_text` is not counted as input tokens when sent back,
   per the API reference). Rejected: pseudonymising the five strings, and treating citations as
   uninspectable content.
3. **The Anthropic stream restores an `error` event**, with `restore_all_strings` on the
   event's data, as `OpenAIChatStreamTransformer` does with an error chunk. Nothing leaks
   upstream either way; the client no longer sees `[EMAIL_1]` when a provider error repeats it.

## Decision taken with the maintainer after the security review (2026-12-11)

4. **OpenAI `audio.transcript` is removed** from every message, in this slice. The gateway
   restores the transcript of an audio answer to real values (slice 05), and a client that sends
   the answer back as it received it sends the transcript too: the same mechanism as
   `annotations`. The documented request shape of `audio` on an assistant message holds only
   `id` ("data about a previous audio response from the model"), so removing the transcript
   cannot break the request. The `id` is kept; it is how the provider finds the earlier audio.

## Decisions taken with the maintainer after the second security review (2026-12-11)

5. **An `audio` that is neither an object nor null is malformed**: 400 `malformed_request`
   naming `messages[N].audio`, nothing forwarded. Before, a string or a list there was forwarded
   unread (a value only there was sent; a value also in the text gave 500). The request shape
   allows only an object or null, so the provider rejects such a request anyway.
6. **A message's `audio` keeps only its `id`.** `transcript`, `data`, `expires_at` and any other
   key are removed. That is the documented request shape, and it fails closed: `data` is audio
   the gateway cannot read, which the default policy rejects everywhere else, and an application
   could store audio of its own there (its own speech of the restored answer) with real values.
   An `audio` object without an `id` becomes `{}`; the provider validates what is left.

## Decision taken with the maintainer after the third security review (2026-12-11)

7. **An `audio.id` that is not a string is malformed**: 400 `malformed_request` naming
   `messages[N].audio.id`. The `id` is the one key the gateway keeps, and a list or an object
   there was forwarded unread; the request shape has `id` as a string, so the provider rejects
   such a request anyway (the reasoning of decision 5, one level down). A string `id` is
   forwarded unchanged, like every other id.

## Decisions made while writing this spec

- **No policy switch.** Removal happens under every policy. A switch to forward citations
  would forward strings the engine never reads; pseudonymising them was rejected (decisions 1
  and 2). `unsupported_content: pass` does not change this: citations are strings the gateway
  could read, not content it cannot inspect.
- **OpenAI: every message, not only assistant ones.** The field means the same wherever it
  appears, and a message of another role holding it would forward it just as unread.
- **Anthropic: only `text` blocks.** A `document` or `search_result` block's
  `citations: {"enabled": true}` is a switch, not a citation. Those blocks are uninspectable
  content (rejected by default, forwarded unchanged under `pass`), so the dialect does not walk
  them. Thinking blocks are never touched.
- **Removed whatever their value**: `null`, a list, or any other JSON value. The dialect
  validates nothing else, and the provider validates what is left.
- **Removal happens during the walk**, after the block's or message's shape is checked. A
  malformed request still raises `MalformedRequestError` at the same position. A rejected
  request's body is discarded, so a partial removal before the error changes nothing.
- **Answers are unchanged.** Citations and annotations in a response still go to the client as
  the provider sent them. They point into the provider's sources (web pages, documents that
  `pass` forwarded unchanged), which hold no placeholders. Restoring them is left for when the
  gateway pseudonymises documents (see "Out of scope").
- **The error event keeps its place.** Held text is not flushed before it; it is still sent at
  `message_stop` or `end()`, as today and as the OpenAI transformer does. An error ends the
  message, and the held text is at most the start of a placeholder. An error event whose
  strings hold no placeholder is returned as the original object, like every other event this
  transformer leaves alone.
- **Nothing is logged about the removal.** A count would need a new log key; the request is
  already logged with its outcome.
- **Leak probe**: a `citations` candidate with three new places, `openai-annotation`,
  `openai-transcript` and `anthropic-citation`. Its controls are the same values in plain text
  places, because a value in a citation leaks on `main` whatever its form. That needs
  `Candidate.control_places`, a new optional field: the places of the control forms, when they
  differ from `places`.
- **Audio** (decisions 4 to 7): an object keeps only its `id`, which must be a string when
  present, `null` is left as it is, and anything else is malformed. Superseded: a first version
  removed only the transcript and kept `data` and `expires_at`, and left an `audio` of another
  type as it was. The answer's transcript is still restored, as before.

## Found while specifying (2026-12-11, synthetic data)

Recipe: a scratchpad script imports `tools/leak_probe.py` and uses its settings (default rules,
the three synthetic dictionary terms, no ML), its `run` and its oracle. It sends one request per
value, field and citation type:
- values: `juan.perez@example.com`, `+34 612 345 678`, `ES91 2100 0418 4502 0005 1332`,
  `Ana María López`;
- OpenAI: an assistant message between two user messages, with one `url_citation` holding the
  value in its `title` (`Profile of …`) or its `url` (`https://example.com/people/…`);
- Anthropic: an assistant `text` block with one citation of each of the five types
  (`char_location`, `page_location`, `content_block_location`, `web_search_result_location`,
  `search_result_location`), holding the value in one of its string fields.

Each request runs twice: with the value only in the citation, and with the value also in the
first user message.

On `main` (`51fc5e3`):
- value only in the citation: **56 of 56** requests reach the upstream with the value readable
  (OpenAI 8 of 8, title and url; Anthropic 48 of 48, every string field of every type), status
  200;
- value also in the text: **56 of 56** are rejected with 500 `leak_audit_failed`.

Provider shapes, checked on 2026-12-11 through Context7:
- OpenAI, `openai/openai-openapi`:
  - `ChatCompletionResponseMessage.annotations` items are
    `{type: "url_citation", url_citation: {start_index, end_index, url (format uri), title}}`;
  - the request's assistant message is `ChatCompletionRequestAssistantMessage`, whose
    documented fields are `content`, `refusal`, `name`, `audio`, `tool_calls` and
    `function_call`.
- Anthropic, the Messages API reference on platform.claude.com:
  - `TextBlockParam.citations` is an optional list or null of `char_location`,
    `page_location`, `content_block_location`, `web_search_result_location` and
    `search_result_location` objects;
  - their strings are `cited_text`, `document_title`, `title`, `url`, `encrypted_index` and
    `source`;
  - `cited_text` is "not counted toward input tokens when sent back in subsequent turns";
  - a stream reports a mid-stream error as `event: error` with data
    `{"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}`
    (shape also checked in slice 08).

## Found by the security review (2026-12-11, synthetic data)

Recipe: the same script, with an assistant message `{"content": null, "audio": {"id":
"audio_example", "transcript": "It is …."}}` between two user messages, for the same four
values. On the branch at `6d3fd9e`, before decision 4: value only in the transcript, **4 of 4**
reach the upstream readable (200); value also in the first user message, **4 of 4** rejected with
500 `leak_audit_failed`.

The request shape, checked on 2026-12-11 through Context7 (`openai/openai-openapi`):
`ChatCompletionRequestAssistantMessage.audio` is an object or null, with `id` required and no
other property ("Data about a previous audio response from the model"). The response's
`message.audio` holds `id`, `data`, `expires_at` and `transcript`.

## Found after implementing (2026-12-11, synthetic data)

- The reproduction above on the branch: **0 of 56** leaked with the value only in a citation,
  **0 of 56** rejected with it also in the text (all 200).
- `leak_probe.py citations`: 12 of 12 leaked on `main` (run with the branch's probe against
  `main`'s `src`), 0 of 12 on the branch; controls 0 of 12 on both.
- `main`'s tests against the new code: only `test_ping_and_error_events_pass_unchanged` fails,
  the expectation listed in "Changed by this slice".
- Both properties pass at 2,000 examples. Over 2,000 examples the generators gave 1,710
  messages with a `url_citation` annotation and 383 with a tool call (OpenAI), and 949 message,
  275 `system` and 168 `tool_result` text blocks with citations (Anthropic).
- After decision 4:
  - the transcript reproduction gives **0 of 4** leaked and **0 of 4** rejected (all 200);
  - `leak_probe.py citations` gives 18 of 18 on `main` and 0 of 18 on the branch, controls 0;
  - `main`'s tests against the new code still fail only on
    `test_ping_and_error_events_pass_unchanged`;
  - the extended OpenAI property passes at 2,000 examples, whose messages held 1,960 `audio`
    objects (751 with a non-empty string transcript, 889 with `data`, 361 on assistant
    messages).
- After decisions 5 to 7: the two reproductions and the leak probe give the same numbers (0 of
  56, 0 of 4, 0 of 18), `main`'s tests still fail only on the listed expectation, and the OpenAI
  property passes at 2,000 examples.

## Decisions made while implementing

- OpenAI: `_Collector.message` removes `annotations`, then calls `_Collector.audio`, as its
  last steps, after every other check of the message, so a malformed message is reported
  exactly as before. The function call's position gets its own local name, so that the audio
  error names `messages[N].audio`, not a position under `function_call`.
- Security review: both properties carry `@settings(max_examples=300)`, as this file asks; the
  OpenAI property was extended with audio objects after decision 4 and renamed
  `test_property_removing_annotations_and_transcripts_is_the_only_change`.
- Anthropic: `_Collector.text` is the one place a `text` block is walked (`system` and `block`
  call it). It adds the text slot, then removes `citations`.
- The error event: `restore_all_strings` returns a new object, so comparing it with the parsed
  data tells whether anything was restored; the original event is returned when nothing was.
- Leak probe: both new places share `_answered` (an earlier answer between two user messages).
  The candidate's control forms are the same six values, sent to the plain text places through
  `control_places`.

## Dependencies to add

None.

## Files

- `src/aliasgate/dialects/openai_chat.py`: remove `annotations` and `audio.transcript` from
  every message; module and `prepare_request` docstrings.
- `src/aliasgate/dialects/anthropic_messages.py`: remove `citations` from walked `text` blocks;
  restore `error` events in `AnthropicStreamTransformer`; module, `prepare_request` and
  transformer docstrings.
- `tools/leak_probe.py`: places `openai-annotation`, `openai-transcript` and
  `anthropic-citation`, `Candidate.control_places`, candidate `citations`.
- `tests/dialects/test_openai_chat.py`, `tests/dialects/test_anthropic_messages.py`,
  `tests/dialects/test_anthropic_stream.py`, `tests/proxy/test_app_citations.py` (new),
  `tests/test_leak_probe.py`.
- `docs/architecture.md` (§6, §6.1, §7 error responses, decisions table),
  `docs/threat-model.md` (residual risk 9), `docs/usage.md` (§7 "Fields forwarded
  unchanged"), `docs/plan/backlog.md` (§4 note on annotation indices), `docs/plan/README.md`,
  `README.md`, `CHANGELOG.md`.

## Specification

### OpenAI (`dialects/openai_chat.py`)

`_Collector.message` removes the key `annotations` from the message object after it has walked
the message (name, content, refusal, tool calls, function call). Then its `audio`: `null` or
absent is left as it is; an object is replaced by one holding only its `id`, if it had one, and
an `id` that is not a string raises `MalformedRequestError("messages[N].audio.id: expected a
string")`; anything else raises
`MalformedRequestError("messages[N].audio: expected an object or null")`. No policy reads
either.

### Anthropic (`dialects/anthropic_messages.py`)

Wherever the collector walks a `text` block (each `system` block, each block of a message's
`content`, each block of a `tool_result`'s `content`), it checks the block's `text` as today and
then removes the key `citations` from the block. No policy reads it.

`AnthropicStreamTransformer.feed`: an event whose data is an object with `"type": "error"` is
answered with `restore_all_strings(data, mapping)`, sent as
`SSEEvent(event.event, json, event.raw_fields)`. When the restored data equals the original, the
original event object is returned. Unresolved placeholders in an error event are not counted,
as in the OpenAI transformer and the non-streamed error path.

### Leak probe (`tools/leak_probe.py`)

- Place `openai-annotation` (route `openai`, kind `text`): a user message, an assistant message
  with content `Here it is.` and one `url_citation` annotation whose `title` is the text and
  whose `url` is `https://example.com/` followed by the text, then a user message.
- Place `openai-transcript` (route `openai`, kind `text`): the same three messages, the
  assistant message with `content: null` and `audio: {"id": "audio_example", "transcript":
  <the text>}`.
- Place `anthropic-citation` (route `anthropic`, kind `text`): the same three messages, the
  assistant's content a `text` block with one citation of each of the five types, every string
  field the text (`encrypted_index` a fixed synthetic string, `url` and `source` as above).
- `Candidate.control_places: tuple[str, ...] | None = None`. `cases()` sends a control form to
  `control_places` when it is set, and to `places` otherwise.
- Candidate `citations`: forms `email` (`ana.vidal-ortiz@example.org`), `card`
  (`4111 1111 1111 1111`), `iban` (`ES91 2100 0418 4502 0005 1332`), `phone`
  (`+34 612 345 678`), `person` (`Ana María López`) and `organisation`
  (`Logística Norte Sur S.L.`) in the three new places; the same six values as controls in
  `openai-text` and `anthropic-text`. Expected: 18 of 18 leaked on `main`, 0 after.

### Architecture (`docs/architecture.md`)

- §6: `prepare_request` "also removes end-user identifiers when the policy says so" gains "and,
  under every policy, the citations and audio transcripts of earlier answers (§6.1)".
- §6.1: a row "Citations and audio transcripts of earlier answers (OpenAI
  `messages[].annotations` and `messages[].audio.transcript`, the `citations` of Anthropic
  `text` blocks) | removed, under every policy | citations untouched (they point into the
  provider's sources); the transcript restored, as before".
- §7, upstream error responses: error events inside a stream (an OpenAI chunk holding `error`,
  an Anthropic `error` event) are restored the same way.
- Decisions table: removing citations and audio transcripts; rejected: pseudonymising their
  strings, rejecting them as uninspectable content, forwarding them.

### Threat model (`docs/threat-model.md`)

Residual risk 9: the citations and audio transcripts of earlier answers are removed, not
forwarded.

### Documentation

- `usage.md` §7, "Fields forwarded unchanged": a paragraph saying that citations and audio
  transcripts of earlier answers are removed, and that the model then no longer sees which
  source an earlier answer cited; the answer's own citations reach the client unchanged, and
  its transcript is restored.
- `backlog.md` §4 (or §10): after an OpenAI answer's content is restored, the `start_index`
  and `end_index` of its annotations still count characters of the text with placeholders.
- CHANGELOG `## [Unreleased]`:
  - `### Fixed`: a value that appeared only in the citations or the audio transcript of an
    earlier answer reached the provider; one that also appeared in the text made the request
    fail with `leak_audit_failed`.
  - `### Fixed`: an Anthropic stream's `error` event kept its placeholders.
  - `### Changed`: citations and audio transcripts of earlier answers are removed from
    requests.

## Tests

Synthetic values only (`example.com`, `example.org`, the shared test data of the plan README).

### Changed by this slice

- `tests/dialects/test_anthropic_stream.py`:
  - `test_ping_and_error_events_pass_unchanged` asserts that an `error` event holding
    `[PERSON_1]` is returned as the same object. Decision 3 changes that behaviour.
  - The test is renamed `test_ping_events_pass_unchanged` and keeps its `ping` assertion. The
    error event is covered by the new tests below.

No other existing expectation changes. The request fixtures of both dialects hold no
citations, and the OpenAI one's `audio` holds only an `id`, which stays. The response tests
that check citations and annotations (`test_text_blocks_are_restored_and_citations_left_unchanged`,
`test_logprobs_usage_annotations_and_ids_are_unchanged`) still hold, since answers are
unchanged.

### New tests

`tests/dialects/test_openai_chat.py`

- `test_annotations_are_removed_from_an_assistant_message`: a `url_citation` holding an email
  address in `title` and `url`; the prepared body has no `annotations`, the content slot is
  still there, and the other message fields are unchanged.
- `test_annotations_are_removed_whatever_their_value`, parametrised: `[]`, `null`, a list of
  two annotations, an object, a string.
- `test_annotations_are_removed_from_a_message_of_any_role`: user, system, developer, tool,
  function.
- `test_annotations_are_removed_under_every_policy`: `tool_definitions` off,
  `unsupported_content: pass`, both strip flags off.
- `test_a_malformed_message_with_annotations_is_reported_at_its_position`: `content` 7 next to
  annotations raises `MalformedRequestError` naming `messages[1].content`, and the error holds
  no annotation text.
- `test_an_earlier_answers_audio_keeps_only_its_id`: `audio` with `id`, `data`, `expires_at`
  and a transcript holding an email address becomes `{"id": …}`; one without an `id` becomes
  `{}`.
- `test_a_null_audio_is_left_as_it_is`.
- `test_an_audio_id_that_is_not_a_string_is_malformed`, parametrised: a list and an object
  holding an email address, a number, `null`; the error names `messages[1].audio.id` and holds
  no value.
- `test_an_audio_that_is_not_an_object_or_null_is_malformed`, parametrised: a string holding an
  email address, a list, a number, `true`; the error names `messages[1].audio` and holds no
  value, also when the message has a `function_call`.
- `test_an_audio_keeps_only_its_id_for_any_role_and_under_every_policy`: every role,
  `function` included, and every policy.
- `test_property_removing_annotations_and_transcripts_is_the_only_change`, 300 examples: for
  any list of messages built from text, parts, names, tool calls, arbitrary JSON annotations
  and audio objects, preparing the request with annotations and full audio objects gives the
  same slot texts, the same labels and keys, and the same body after `apply`, as preparing it
  without annotations and with audio objects holding only their `id`.

`tests/dialects/test_anthropic_messages.py`

- `test_citations_are_removed_from_text_blocks`, parametrised over the five citation types,
  each with an email address in every string field; the text slot is still there.
- `test_citations_are_removed_from_system_message_and_tool_result_text_blocks`: one text block
  with citations in each place, in one request.
- `test_citations_are_removed_whatever_their_value`: `[]`, `null`, an object, a string.
- `test_citations_are_removed_under_every_policy`.
- `test_document_and_search_result_blocks_keep_their_citations_switch`: under `pass`, a
  `document` block and a `search_result` block with `citations: {"enabled": true}` are forwarded
  unchanged.
- `test_thinking_blocks_are_untouched_next_to_removed_citations`.
- `test_a_text_block_without_text_is_reported_at_its_position_even_with_citations`.
- Property, 300 examples: the same as the OpenAI one, over `system`, message content and
  `tool_result` content.

`tests/dialects/test_anthropic_stream.py`

- `test_ping_events_pass_unchanged` (renamed, see above).
- `test_an_error_event_is_restored`: `About [PERSON_1] at [EMAIL_1]` comes back with the
  values; the event name and raw fields are kept.
- `test_an_error_event_without_placeholders_is_the_original_object`.
- `test_an_error_event_does_not_flush_held_text`: a text block holds `[PERS`; the error event
  is sent alone, and `end()` still sends the held text.
- `test_an_error_event_does_not_count_unresolved_placeholders`: `[PERSON_9]` leaves
  `unresolved` as it was.

`tests/proxy/test_app_citations.py` (new)

- `test_annotations_never_reach_the_openai_upstream`: a value only in an annotation; 200, and
  the upstream body has no `annotations` and does not hold the value.
- `test_an_audio_transcript_never_reaches_the_openai_upstream`: the same with a transcript; the
  `id` reaches the upstream.
- `test_an_audio_that_is_not_an_object_is_rejected_without_calling_the_upstream`: 400
  `malformed_request`, no upstream call, the body holds no value.
- `test_citations_never_reach_the_anthropic_upstream`, on `POST /v1/messages` and
  `POST /v1/messages/count_tokens`.
- `test_a_value_also_in_the_text_is_replaced_instead_of_rejected`, an annotation, a transcript
  and an Anthropic citation: the request that gave 500 `leak_audit_failed` on `main` gives 200,
  with the value replaced in the text.
- `test_a_streamed_answer_with_citations_is_restored_and_keeps_them`: the answer's citations
  reach the client unchanged, its text restored.
- `test_a_streamed_error_event_reaches_the_client_restored`: an Anthropic stream that ends in
  an `error` event repeating the email address's placeholder.

`tests/test_leak_probe.py`

- `test_control_forms_go_to_control_places_when_a_candidate_names_them`.
- `test_the_citation_places_hold_the_value_in_every_string_field`, the transcript place
  included.

Mutation:
- keep `annotations` in the OpenAI message;
- remove `annotations` only from assistant messages;
- keep the audio `transcript`;
- keep the audio `data`;
- remove the whole `audio` object;
- leave an `audio` that is not an object unchanged;
- keep an `audio.id` that is not a string;
- name the audio error under `function_call` (reuse the reassigned position);
- keep `citations` in system text blocks;
- keep `citations` in `tool_result` text blocks;
- remove `citations` before the `text` check;
- return the original error event without restoring;
- restore the error event but drop its raw fields;
- flush held text before the error event.

Timing: none. Removing a key is constant time per walked object.

## Acceptance checklist

- [ ] The reproduction gives 0 of 56 leaked and 0 of 56 rejected, and the transcript's 0 of 4
      and 0 of 4 (recorded in the pull request).
- [ ] `leak_probe.py citations` gives 18 of 18 on `main` and 0 of 18 on the branch, controls 0.
- [ ] Every existing test passes, apart from the expectation listed in "Changed by this slice".
- [ ] The six evaluation reports and the other candidates' counts are identical to `main`'s.
- [ ] The mutation checks are done and recorded in the pull request.
- [ ] Architecture, threat model, usage, backlog, plan README, README and CHANGELOG are
      updated in the same pull request.
- [ ] Definition of done in `docs/plan/README.md` is met.

## Out of scope

- Pseudonymising documents, search results or their citations in answers (they stay
  uninspectable content).
- Correcting the `start_index` and `end_index` of an OpenAI answer's annotations after its text
  is restored (noted in the backlog).
- The OpenAI Responses API (`backlog §4`).
- Restoring JSON with escaping under structured outputs (`backlog §10`).
- Other nits of the audit (`isinstance(..., int)` accepting `bool` in the OpenAI stream, the
  recursive walks).
