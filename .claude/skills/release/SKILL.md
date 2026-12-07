---
name: release
description: Prepare, merge, tag and smoke-test an aliasgate release from the Unreleased changelog entries.
argument-hint: "[X.Y.Z]"
disable-model-invocation: true
---

# Release

Version: $ARGUMENTS (empty: the next minor version, 0.Y+1.0 while the project is alpha).

A version on PyPI can never be uploaded again, so the tag is the one step that cannot be undone.
Ask before pushing, opening the pull request, merging and tagging; the maintainer's words may
name several of these at once ("mergea y sube el tag").

## 1. Prepare (up to a local commit)

1. From an up-to-date `main`, with no slice pull request that should go in first, branch
   `release-X.Y.Z-prep`.
2. Read the `## [Unreleased]` entries and write the summary paragraph to a scratchpad file with
   the Write tool: the theme in one short sentence, then what is now found or done, in plain
   words. End with "(see Changed)" when a `### Changed` entry alters behaviour. Earlier
   sections of CHANGELOG.md show the tone.
3. Set the version in the ten files and date the changelog section:
   ```bash
   uv run python tools/prepare_release.py X.Y.Z --summary-file <scratchpad>/summary.md
   ```
   It writes nothing if any file does not hold the text it expects; read its message and fix the
   cause rather than editing by hand.
4. Check: `uv lock --check`; `git diff --stat` lists the ten files; run the awk program of the
   "Changelog section" step of .github/workflows/release.yml locally with `VERSION=X.Y.Z` and
   confirm it prints the summary and the entries; the four checks.
5. Commit `chore: prepare release X.Y.Z`, with a body saying what moved where.

## 2. Pull request and merge

1. On the maintainer's word: push, `gh pr create --body-file <draft>` (the summary paragraph and
   the list of slices), bind it, and turn on Auto-fix when asked.
2. Merge on the maintainer's word, after both checks are green on the head SHA:
   `gh pr merge N --squash --subject "chore: prepare release X.Y.Z (#N)" --match-head-commit
   <sha>`, update `main`, delete the branch.

## 3. Tag and publish

1. Wait until the CI run on the merge commit in `main` is green (find it by the full SHA).
2. Ask before tagging unless the maintainer's words already named the tag. Then:
   ```bash
   git tag -a vX.Y.Z -m "aliasgate X.Y.Z"
   git push origin vX.Y.Z
   ```
3. Watch release.yml in the background on its run id with an until-loop on
   `gh run view <id> --json status -q .status`; `gh run watch` can exit early. Then read the
   conclusion and every job.

## 4. Smoke tests

Run from the scratchpad, not from the repository:

- `uvx --no-cache --refresh aliasgate==X.Y.Z version` prints X.Y.Z. Right after publishing it
  can say "unsatisfiable" for a few minutes: retry every 30 seconds.
- `docker run --rm ghcr.io/jcjmenez/aliasgate:X.Y.Z version` prints X.Y.Z (the `-ml` image too
  if there is time; it is large).
- `gh api repos/jcjmenez/aliasgate/releases/latest -q .tag_name` is `vX.Y.Z`.

Then update the project-status memory: the latest release, an empty `Unreleased`, the next step.
