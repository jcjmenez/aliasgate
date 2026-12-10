---
name: slice
description: Take one aliasgate backlog item from choice to a merged pull request - reproduce, decide, specify, test first, implement, verify, ship. Use when asked to continue with the next slice, to specify or implement a slice, or to fix a detection gap from docs/plan/backlog.md.
argument-hint: "[slice number or backlog item; empty = the next step]"
---

# Slice workflow

Argument: $ARGUMENTS (empty means: find the next step).

[AGENTS.md](../../../AGENTS.md) is the law; this skill is how we apply it. A bug here is a data
leak, so prefer the boring, obviously correct step. Talk to the maintainer in Spanish; write
code, docs, commits and pull requests in English.

## Gates (the maintainer's call, do not skip)

- **Ask before**: pushing, opening a pull request, merging, tagging. A bare "sigue" is not a
  merge go-ahead; "mergea y sigue" is.
- **Ask with one AskUserQuestion** (up to four questions, the recommended option first, with a
  one-line reason) for: which backlog item comes next, and every decision the slice file leaves
  open or a fact contradicts (AGENTS.md "When you are unsure").
- Existing tests that the decided behaviour changes are listed in the slice file under "Changed
  by this slice" with the reason, and told in the closing message and the pull request. Never
  edit an expectation silently (AGENTS.md rule 9).

## 1. Choose

1. Read [docs/plan/README.md](../../../docs/plan/README.md) and the backlog item. Check that no
   open pull request is something this slice depends on; if one is, say so and offer to merge
   it first.
2. No slice planned and no item named: probe every open backlog candidate
   (`uv run python tools/leak_probe.py`, see 2), then ask which item comes next.

## 2. Reproduce (before writing anything)

- Probe with `tools/leak_probe.py`. It builds the gateway in process from real settings (the
  default rules and a dictionary of three synthetic terms), mocks both upstreams with respx, sends
  each candidate's synthetic forms in every place it names (pasted text, tool results, OpenAI
  tool-call arguments and metadata, Anthropic tool inputs and input examples, tool schema
  values) and counts, per place, the requests whose upstream body still lets a reader recover
  the value:
  ```bash
  uv run python tools/leak_probe.py --list
  uv run python tools/leak_probe.py <candidate>
  HF_HUB_OFFLINE=1 uv run --extra ml python tools/leak_probe.py --ml <candidate>
  ```
  "main N leaks of M" is the number the slice must take to 0 (or to a stated remainder). A
  leaked control (a form the gateway already finds) means the probe is broken: exit 1.
- An item no candidate covers gets a `Candidate` in `tools/leak_probe.py` in the slice's pull
  request (forms, places, folded fragments that alone identify each value, and a control), so
  the reproduction stays runnable; `tests/test_leak_probe.py` checks that every candidate
  builds and that the oracle can read every form as written.
- To measure another tree (a prototype, or `main` while on the branch), run the probe of the
  current checkout against that tree's code:
  `git archive <ref> src | tar -x -C <scratch>`, then
  `PYTHONPATH=<scratch>/src uv run --no-sync python tools/leak_probe.py <candidate>`.
- What the probe does not cover (streaming answers, restoration, a new route) needs a scratchpad
  script built the same way; record the numbers and the recipe in the slice file, not only the
  script.
- Prototype on a throwaway branch `proto-NN`. Commit the prototype there before switching
  branches: `git switch` carries uncommitted changes.
- Stress the prototype's properties at 2,000 examples before writing "Changed by this slice":
  properties drawing any Unicode pass at 100-300 examples by chance and fail later.

## 3. Specify

1. Branch `slice-NN-short-name` from an up-to-date `main`.
2. Write `docs/plan/slice-NN-short-name.md` in the format of docs/plan/README.md, plus the
   sections recent slices use: "Decisions taken with the maintainer before implementation
   (date)", "Decisions made while writing this spec", "Found while specifying" (repro numbers,
   synthetic data only), "Changed by this slice" and "New tests".
3. Add the slice row (`planned`) to docs/plan/README.md and the roadmap table of README.md.
4. Commit `docs: specify slice NN, <short description>`.

## 4. Test first, then implement

1. Write every test the slice file lists. Run them and watch them fail for the right reason.
2. To check which existing expectations change: `git stash push -q -- tests`, run pytest on the
   new code, `git stash pop`. Only the expectations the slice file lists may fail.
3. Implement. Core modules never import `dialects` or `proxy`; dialects do no I/O; nothing
   reversible on disk; no text, value or mapping in any log line or exception message.
4. Docs in the same commit: docs/architecture.md if a contract changed (AGENTS.md rule 6),
   docs/usage.md if behaviour visible to users changed, and an entry under `## [Unreleased]` in
   CHANGELOG.md (`### Fixed`, `### Changed` or `### Added`, plain language, synthetic examples).
5. Record "Decisions made while implementing" in the slice file.

## 5. Verify

Commit the implementation first (the `fix:` or `feat:` commit of step 6; amend it later). The
verifier and the agents below work on commits, each in its own worktree with its own
environment, so the main checkout stays usable and its uncommitted changes are invisible to them.

- The four checks, here. Before committing a slice that adds a module, run ruff without its
  cache:
  ```bash
  uv run ruff format --no-cache --check .
  uv run ruff check --no-cache .
  uv run mypy
  uv run pytest --cov -m "not ml"
  ```
  Coverage is 100% (branch); keep it there.
- Then start, together and in the background, the verifier and the two project agents of
  `.claude/agents/`, and report their numbers in the pull request:
  - **`tools/verify.py`** (a script, no model): a background Bash command with the property
    tests the slice touches and the slice's leak-probe candidate,
    ```bash
    uv run --no-sync python tools/verify.py --base <main's commit> --head <the branch's commit> \
      --stress <property tests> --probe <candidate> --json <scratchpad>/verify.json
    ```
    It stresses those properties at 20,000 examples, runs the ML tests, compares the six
    evaluation reports of docs/evaluation.md (three with ML) and the probe's counts on `main`
    and the branch, and prints numbers only. `Runs: complete` (exit 0) says only that every
    command ran, no test failed and no probe control leaked; `Runs: FAILED` (exit 1) that one
    did not; exit 2 that the trees could not be prepared. Read every number when it finishes: a
    probe place marked `more leaked on head` or an evaluation number that got worse is a
    finding, whatever the exit code. The JSON file holds every command line for the pull
    request. Detection changes report before and after numbers (CONTRIBUTING.md).
  - **`mutation-tester`** (Sonnet), with `HEAD`, the slice file's "Mutation" paragraph and the
    slice's test files. It writes the mutants for `tools/mutants.py` and reports `KILLED` or
    `SURVIVED` per mutant. A survivor needs a test or a stated reason (equivalent mutant).
  - **`security-reviewer`** (Opus, read-only): save the diff with
    `git diff main...HEAD > <scratchpad>/review.diff` and give it that path and the slice file.
    It checks the hard rules of AGENTS.md and the invariants of docs/threat-model.md. Fix every
    blocker before asking to push; answer every concern in the pull request.
- After a fix that follows a finding, commit and run the verifier or the agent concerned again
  on the new commit.
- By hand, without the agents: the stress plugin is `STRESS_PLUGIN` in `tools/verify.py`, and a
  mutation run is (the file format is in the tool's docstring)
  ```bash
  uv run python tools/mutants.py <mutants.toml> --pytest-arg=-m --pytest-arg="not ml"
  ```
  In the main checkout, start nothing else that imports `src` while it runs; ML runs need
  `uv sync --extra ml`, which a plain `uv sync` or `uv run` removes again.
- Worst-case timing of any new scanning code on adversarial input. CI is about 4x slower than a
  local run, so keep timing bounds far from both cases.

## 6. Ship

1. Set the slice status to `done` in docs/plan/README.md and README.md, in the `fix:` or
   `feat:` commit `<what users get> (slice NN)` made at step 5 (amend it).
2. Draft the pull request body in the scratchpad: what is new, deviations from the slice file
   with reasons, the acceptance checklist ticked, external facts verified with versions and
   date, verification numbers, notes for later slices.
3. Ask to push and open the pull request. Then `git push -u origin <branch>` and
   `gh pr create --body-file <draft>`; bind it if the app did not.
4. The maintainer asks for Auto-fix per pull request; turn it on with `set_monitor`.
5. Merge only on the maintainer's word, after both checks are green on the current head SHA:
   `gh pr merge N --squash --subject "<PR title> (#N)" --match-head-commit <sha>`, then
   `git switch main && git pull --ff-only && git fetch --prune`, `git branch -D` the slice and
   `proto-NN` branches, remove scratch worktrees.
6. Update the project-status memory in a few lines: main's commit, what is in `Unreleased`, the
   next step. Facts that matter later go in the slice file, not in memory.
7. Release when `Unreleased` holds 2-3 slices or a theme is closed: `/release`.

## Tooling traps already paid for

- Tool inputs may arrive with backslash-u escapes decoded (Write, Edit and Bash heredocs alike).
  After writing anything with escapes, scan the file for real invisible, space or dash
  characters and rebuild escapes with `chr(92)`. Test sources build non-ASCII characters with the
  helpers in tests/test_forms.py.
- `st.characters(...)` with any argument yields lone surrogates; add `codec="utf-8"`.
- Check that a new property's generator reaches its target case (count it with a probe
  `@given`) before trusting it.
- `pytest -k` filters every file given, silently; check the "N passed" count.
- `uv run --python 3.12` recreates the project `.venv`; use `UV_PROJECT_ENVIRONMENT=<dir>` for
  another interpreter.
- Never name a scratch helper after a stdlib module (`numbers.py` broke an import).
- `gh pr checks --watch` and `gh run watch` can exit early; wait on a run id with an until-loop
  in the background. `gh run list --commit` needs the full SHA.
- GitHub 500s on `gh pr create` or merge: retry in a background loop that first checks whether
  the pull request already exists or is already merged.
- macOS has no `timeout`; use the Bash tool's timeout parameter.
