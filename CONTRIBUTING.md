# Contributing

Thank you for helping. This is a security-sensitive project, so the process is strict on a few
points and relaxed on the rest.

## Setup

Install [uv](https://docs.astral.sh/uv/), then:

```bash
uv sync
```

## Checks

All of these run in CI and must pass:

```bash
uv run ruff format --check .
uv run ruff check .
uv run mypy
uv run pytest --cov -m "not ml"
```

## Rules

The working rules in [AGENTS.md](AGENTS.md) apply to every contribution, whoever or whatever
writes it. The most important ones:

- synthetic data only, in tests, examples and issues;
- no request or response text in logs;
- fail closed;
- one slice or one focused change per pull request, with tests.

With Claude Code, the skills in `.claude/skills/` walk through these rules: `/slice` takes one
backlog item to a merged pull request and `/release` prepares and publishes a version. The
agents in `.claude/agents/` do the checks of a slice's verify step: `security-reviewer` reviews
a diff against the hard rules of AGENTS.md and the threat model (read-only), `mutation-tester`
runs the mutation checks, and `verifier` reports the stress, ML, evaluation and leak-probe
numbers on `main` and the branch.

Two tools work without Claude Code:

- `uv run python tools/leak_probe.py [CANDIDATE ...] [--ml]` sends synthetic values in many forms
  and places through an in-process gateway with both upstreams mocked, and counts the requests
  whose upstream body still lets a reader recover a value (`--list` names the candidates);
- `uv run python tools/mutants.py MUTANTS.toml` applies one mutant at a time, runs the tests
  that should kill it and restores the file byte for byte; a surviving mutant fails the run.

## Pull requests

- Branch from `main`, use [Conventional Commits](https://www.conventionalcommits.org/).
- Describe what changed, why, and how you tested it.
- If the change touches detection, include before and after numbers from the leak probe and
  the [evaluation harness](docs/evaluation.md) (`uv run python -m aliasgate.eval
  tests/eval/corpus/synthetic.*.jsonl`, for person names `uv run python -m aliasgate.eval
  --config tests/eval/corpus/persons.yaml tests/eval/corpus/persons.*.jsonl`, and for
  organisation names `uv run python -m aliasgate.eval --config tests/eval/corpus/orgs.yaml
  tests/eval/corpus/orgs.*.jsonl`).
- If the change touches a security invariant listed in
  [docs/threat-model.md](docs/threat-model.md), say so explicitly.

## Reporting a detection miss

A value that should have been pseudonymised and was not is a bug. Open an issue with a
**synthetic** example that reproduces it. Never paste real data into an issue.

## Security vulnerabilities

Do not open a public issue. See [SECURITY.md](SECURITY.md).
