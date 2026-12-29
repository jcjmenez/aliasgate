# Implementation plan

The work is cut into **vertical slices**. Each slice is one pull request, leaves `main` green,
and adds behaviour that can be tested on its own. Slices are written to be implemented by a
coding agent with no memory of earlier sessions: every slice file states its inputs, the exact
interfaces to create, the behaviour, the tests, and what is out of scope.

Read [AGENTS.md](../../AGENTS.md) first. Its rules apply to every slice.

## Slices

| # | File | Deliverable | Depends on | Status |
|---|---|---|---|---|
| 00 | (this repository) | Scaffold, tooling, CI | – | done |
| 01 | [slice-01-core-types.md](slice-01-core-types.md) | Spans, placeholder codec, mapping | 00 | done |
| 02 | [slice-02-rule-detectors.md](slice-02-rule-detectors.md) | Regex and checksum detectors | 01 | done |
| 03 | [slice-03-engine.md](slice-03-engine.md) | Overlap resolution, engine, `restore` | 01 | done |
| 04 | [slice-04-config-and-dictionary.md](slice-04-config-and-dictionary.md) | Configuration, company dictionary, allow list | 02, 03 | done |
| 05 | [slice-05-openai-chat-dialect.md](slice-05-openai-chat-dialect.md) | OpenAI Chat Completions payloads (non-streaming) | 03 | done |
| 06 | [slice-06-http-proxy.md](slice-06-http-proxy.md) | Working gateway, non-streaming | 04, 05 | done |
| 07 | [slice-07-streaming.md](slice-07-streaming.md) | Stream restorer, SSE, OpenAI streaming | 06 | done |
| 08 | [slice-08-anthropic-dialect.md](slice-08-anthropic-dialect.md) | Anthropic Messages, streaming included | 07 | done |
| 09 | [slice-09-ml-detector.md](slice-09-ml-detector.md) | GLiNER detector, detection cache | 04 | done |
| 10 | [slice-10-audit-policy-metrics.md](slice-10-audit-policy-metrics.md) | Leak audit, metrics, logging invariant | 08 | done |
| 11 | [slice-11-evaluation.md](slice-11-evaluation.md) | Evaluation harness and CI recall gate | 04 | done |
| 12 | [slice-12-cli-docker-release.md](slice-12-cli-docker-release.md) | CLI, Docker image, usage docs, v0.1.0 | 09, 10, 11 | done |
| 13 | [slice-13-dictionary-aliases.md](slice-13-dictionary-aliases.md) | Dictionary aliases, variant placeholders | 12 | done |
| 14 | [slice-14-rule-gaps.md](slice-14-rule-gaps.md) | Rule coverage gaps | 13 | done |
| 15 | [slice-15-person-evaluation.md](slice-15-person-evaluation.md) | Person mentions evaluation set, link scores | 14 | done |
| 16 | [slice-16-person-tokens.md](slice-16-person-tokens.md) | Person name tokens and linking | 15 | done |
| 17 | [slice-17-person-forms.md](slice-17-person-forms.md) | Lower-case, one-word, hyphenated and `Don` person forms | 16 | done |
| 18 | [slice-18-org-evaluation.md](slice-18-org-evaluation.md) | Organisation mentions evaluation set | 17 | done |
| 19 | [slice-19-org-forms.md](slice-19-org-forms.md) | Organisation name forms and linking | 18 | done |
| 20 | [slice-20-request-fields.md](slice-20-request-fields.md) | Request fields forwarded unchanged | 19 | done |
| 21 | [slice-21-object-keys.md](slice-21-object-keys.md) | Object keys and label slots | 20 | done |
| 22 | [slice-22-schema-values.md](slice-22-schema-values.md) | Schema values (`enum`, `const`, `default`, `examples`, `title`) | 21 | done |
| 23 | [slice-23-role-words.md](slice-23-role-words.md) | Role words never replaced on their own | 22 | done |
| 24 | [slice-24-identifiers.md](slice-24-identifiers.md) | Parameter, tool and model names not taken for names | 23 | done |
| 25 | [slice-25-rule-leftovers.md](slice-25-rule-leftovers.md) | URL overlaps, bare SSNs in a text, joined PEM keys | 24 | done |
| 26 | [slice-26-json-numbers.md](slice-26-json-numbers.md) | JSON numbers in tool calls, tool inputs, examples and schema values | 25 | done |
| 27 | [slice-27-tool-restore-policy.md](slice-27-tool-restore-policy.md) | Per-tool restore policy | 26 | done |
| 28 | [slice-28-json-escapes.md](slice-28-json-escapes.md) | Values written with JSON escapes | 27 | done |
| 29 | [slice-29-encodings.md](slice-29-encodings.md) | Values written with percent-encoding, HTML references or Unicode spaces | 28 | done |
| 30 | [slice-30-dashes.md](slice-30-dashes.md) | Values whose groups are joined by a hyphen or a dash | 29 | done |
| 31 | [slice-31-invisible-characters.md](slice-31-invisible-characters.md) | Values with an invisible character inside | 30 | done |
| 32 | [slice-32-adjacent-numbers.md](slice-32-adjacent-numbers.md) | Values next to another number | 31 | done |
| 33 | [slice-33-other-forms.md](slice-33-other-forms.md) | Values written with other forms of digits and letters | 32 | done |
| 34 | [slice-34-plus-in-queries.md](slice-34-plus-in-queries.md) | Values written with `+` for spaces in a URL query or a form body | 33 | done |
| 35 | [slice-35-ssn-under-a-key.md](slice-35-ssn-under-a-key.md) | A US SSN without hyphens as the value of a key that names it | 34 | done |
| 36 | [slice-36-plus-in-prose.md](slice-36-plus-in-prose.md) | Values written with `+` for spaces in prose or a log line | 35, 37 | done |
| 37 | [slice-37-terms-inside-values.md](slice-37-terms-inside-values.md) | A dictionary term inside an email, a secret or an IBAN | 35 | done |
| 38 | [slice-38-iban-length.md](slice-38-iban-length.md) | An IBAN at its country's length, and a value glued to a number | 36, 37 | done |
| 39 | [slice-39-glued-to-propagated.md](slice-39-glued-to-propagated.md) | A value glued to an occurrence that only propagation finds | 38 | done |
| 40 | [slice-40-forwarded-headers.md](slice-40-forwarded-headers.md) | Only provider headers reach the provider | 39 | done |
| 41 | [slice-41-citations.md](slice-41-citations.md) | Citations and audio transcripts of earlier answers never reach the provider | 40 | done |
| 42 | [slice-42-common-credentials.md](slice-42-common-credentials.md) | Keys of common providers, passwords in URLs and Authorization credentials | 41 | done |
| 43 | [slice-43-named-secrets.md](slice-43-named-secrets.md) | A password, a key or a token under a name that names it | 42 | done |
| 44 | [slice-44-url-passwords.md](slice-44-url-passwords.md) | A URL password written again after the URL | 43 | done |
| 45 | [slice-45-named-secret-leftovers.md](slice-45-named-secret-leftovers.md) | A named secret in XML with attributes, and credentials of letters only after an `Authorization` name | 44 | done |
| 46 | [slice-46-keys-read-decoded.md](slice-46-keys-read-decoded.md) | A key that names an SSN or a secret, read as a text is read | 45 | done |
| 47 | [slice-47-fields-still-forwarded.md](slice-47-fields-still-forwarded.md) | Keys inside schema values, custom tool grammars, Anthropic metadata and the query string | 46 | done |
| 48 | [slice-48-backslashes.md](slice-48-backslashes.md) | Values written with a backslash before their punctuation or their spaces | 47 | done |
| 49 | [slice-49-markdown-marks.md](slice-49-markdown-marks.md) | Values and named secrets between Markdown's marks of emphasis and code | 48 | done |
| 50 | [slice-50-cut-values.md](slice-50-cut-values.md) | A value that another one cuts is replaced whole | 49 | planned |

Slices 02 and 03 can be done in either order. Slices 09 and 11 can be done any time after 04.
The first usable end-to-end product exists after slice 06; the first one worth deploying, after
slice 10.

Slices after 12 are cut from [backlog.md](backlog.md), one item at a time.

## Slice file format

Every slice file has the same sections:

- **Goal**: one paragraph, what exists after the slice that did not exist before.
- **Depends on**: slices that must be merged first.
- **Dependencies to add**: the only packages you may add, with the exact `uv add` command.
- **Files**: the files to create or change. Do not create others without a reason you can state.
- **Specification**: interfaces and behaviour. Signatures are binding. Regular expressions given
  as "starting point" may be changed as long as the tests pass.
- **Tests**: the minimum set. Each bullet is at least one test. Add more.
- **Acceptance checklist**: copy it into the pull request description and tick every item.
- **Out of scope**: things you must not do in this slice, even if they look easy.

## Definition of done (every slice)

- [ ] All tests listed in the slice file exist and pass.
- [ ] `uv run ruff format --check .`, `uv run ruff check .`, `uv run mypy` and
      `uv run pytest --cov -m "not ml"` pass locally and in CI.
- [ ] Coverage stays at or above the threshold in `pyproject.toml` (90%, branch).
- [ ] No rule in AGENTS.md is broken. In particular: synthetic data only, no text in logs.
- [ ] Public functions and classes have a docstring that states what they guarantee.
- [ ] `docs/architecture.md` still describes the code. If the slice changed a contract, the
      document is updated in the same pull request.
- [ ] Slice status set to `done` here and in the roadmap table of the root `README.md`.

## Shared test data

Use these synthetic values across slices so tests read consistently. All checksums below are
valid unless the column says otherwise.

| Type | Valid | Invalid (same shape, wrong checksum or range) |
|---|---|---|
| `EMAIL` | `juan.perez@example.com`, `a.b+tag@mail.example.org`, `josé@example.com`, `o'connor@example.com`, `juan@bücher.example` | `juan.perez@`, `@example.com` |
| `IBAN` | `ES91 2100 0418 4502 0005 1332`, `ES9121000418450200051332`, `DE89 3704 0044 0532 0130 00`, `GB82 WEST 1234 5698 7654 32` | `ES91 2100 0418 4502 0005 1333` |
| `CREDIT_CARD` | `4111 1111 1111 1111`, `5555-5555-5555-4444`, `378282246310005` | `4111 1111 1111 1112` |
| `NATIONAL_ID` (ES DNI) | `12345678Z`, `12.345.678-Z` | `12345678A`, `12.345.678-A` |
| `NATIONAL_ID` (ES NIE) | `X1234567L`, `X-1.234.567-L` | `X1234567A`, `X-1.234.567-A` |
| `NATIONAL_ID` (US SSN) | `078-05-1120`, and `078051120` in a text that names the keyword `SSN` | `000-12-3456`, `666-12-3456`, `900-12-3456` |
| `TAX_ID` (ES CIF) | `A58818501`, `B-58818501`, `B 58818501`, `B-58.818.501`, `P2800000H` | `A58818502`, `B-58.818.502` |
| `PHONE` | `+34 612 345 678`, `+1 415 555 2671` | `+34 12`, `12345` |
| `IP_ADDRESS` | `192.0.2.44`, `2001:db8::8a2e:370:7334` | `999.1.1.1` |
| `PERSON` (for fakes and dictionary tests) | `Juan Pérez`, `Alice Johnson`, `María-José O'Connor` | – |
| `ORG` | `ACME Corporation`, `Globex S.L.` | – |

**Secrets.** Never write a string shaped like a real credential in a source file, because secret
scanners will block the push. Build such test values at run time, for example
`"ghp_" + "a" * 36`.
