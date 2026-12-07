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
2. No slice planned and no item named: probe the open backlog candidates through the gateway
   with synthetic values (see 2), then ask which item comes next.

## 2. Reproduce (before writing anything)

- Build the pseudonymizer once with `build_pseudonymizer(load_settings(...))`, pass it to
  `create_app(settings, pseudonymizer=..., http_client=...)`, mock both upstreams with respx,
  and send synthetic values (the table in docs/plan/README.md) in every form the item covers
  times every route (pasted text, tool arguments, tool results, streaming).
- Count what reaches the upstream: "main N leaks of M" is the number the slice must take to 0
  (or to a stated remainder). Measure with ML too
  (`HF_HUB_OFFLINE=1 uv run --extra ml ...`, `ALIASGATE_DETECTION__ML__ENABLED=true`).
- Scripts live in the scratchpad and die with the session; record the numbers and the recipe in
  the slice file, not only the script.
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

All of these, and report the numbers in the pull request:

- The four checks. Before committing a slice that adds a module, run ruff without its cache:
  ```bash
  uv run ruff format --no-cache --check .
  uv run ruff check --no-cache .
  uv run mypy
  uv run pytest --cov -m "not ml"
  ```
  Coverage is 100% (branch); keep it there.
- ML tests: `uv sync --extra ml`, then `HF_HUB_OFFLINE=1 uv run pytest -m ml -q`. A plain
  `uv sync` removes the extra again.
- Stress every property the slice touches at 20,000 examples, with a throwaway plugin in the
  scratchpad loaded with `-p` (put its directory on `PYTHONPATH`):
  ```python
  from hypothesis import settings

  _init = settings.__init__

  def _stress(self, *args, **kwargs):  # explicit @settings(max_examples=...) override profiles
      kwargs["max_examples"] = 20_000
      kwargs["deadline"] = None
      _init(self, *args, **kwargs)

  settings.__init__ = _stress
  ```
- Mutation check every safety property: a scratchpad script with (name, file, old, new) tuples
  applies one mutant, runs the slice's test files with `-x`, restores in `finally`, and reports
  survivors. Anchors must match the code after `ruff format`. Keep a `.bak` copy and compare it
  after the run. While it runs, start nothing else that imports `src`. A survivor needs a test
  or a stated reason (equivalent mutant).
- Evaluation: the six `python -m aliasgate.eval` commands of docs/evaluation.md (three with ML)
  on `main` and on the branch, `--format json`, then compare. Detection changes report before
  and after numbers (CONTRIBUTING.md).
- The repro of step 2 again: the leak count after the fix.
- Worst-case timing of any new scanning code on adversarial input. CI is about 4x slower than a
  local run, so keep timing bounds far from both cases.

## 6. Ship

1. Set the slice status to `done` in docs/plan/README.md and README.md. Commit
   `fix:` or `feat:` `<what users get> (slice NN)`.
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
