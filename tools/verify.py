"""Measure a change on two commits, numbers only: stress, ML tests, evaluation and leak probe.

Usage: uv run --no-sync python tools/verify.py --base REV --head REV [--stress TEST ...]
       [--probe CANDIDATE ...] [--no-ml] [--timeout SECONDS] [--json PATH] [--root DIR]

HEAD is checked out in a temporary git worktree with its own environment (`uv sync --locked
--extra ml`). The `src` and `tests/eval/corpus` of BASE are copied out of `git archive` into a
temporary directory, and a command runs on BASE with `PYTHONPATH=<copy>/src`. Nothing is
measured until Python has been seen to import HEAD's `src` from the worktree's environment, and
the copy with that PYTHONPATH. The main checkout is not used: commit what you measure.

1. Stress, on HEAD: each --stress target (a test file or node id) runs with a plugin that gives
   every Hypothesis property 20,000 examples and no deadline.
2. ML tests, on HEAD: `pytest -m ml` with `HF_HUB_OFFLINE=1`.
3. Evaluation, on BASE and HEAD: the synthetic, persons and orgs corpora of docs/evaluation.md,
   without and with the ML layer, compared number by number.
4. Leak probe, on BASE and HEAD: the --probe candidates with HEAD's tools/leak_probe.py, without
   and with --ml.

--no-ml leaves out every ML run. Each command gets --timeout seconds (default 3600). The report
goes to standard output, numbers only, a probe place that leaks more on HEAD marked; --json also
writes it with every command line, exit code and duration. It ends with `Runs: complete` (exit
0) when every command ran, every test passed and no probe control leaked, else `Runs: FAILED`
(exit 1); exit 2 when the trees cannot be prepared. An exit 0 says nothing about the numbers:
read them. The worktree and the copies are removed whatever happens, SIGTERM and SIGHUP included.
"""

import argparse
import contextlib
import dataclasses
import json
import os
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import FrameType
from typing import Any

from mutants import stop

STRESS_EXAMPLES = 20_000
# Loaded with `-p stress_plugin`. Explicit @settings(max_examples=...) override profiles, so the
# constructor is patched; tests without their own @settings use the loaded profile.
STRESS_PLUGIN = """\
from hypothesis import settings

_init = settings.__init__


def _stress(self, *args, **kwargs):
    kwargs["max_examples"] = 20_000
    kwargs["deadline"] = None
    _init(self, *args, **kwargs)


settings.__init__ = _stress
settings.register_profile("stress", max_examples=20_000, deadline=None)
settings.load_profile("stress")
"""
PYTHON = ("uv", "run", "--no-sync", "python")
PYTEST = ("uv", "run", "--no-sync", "pytest")
# Prints where `aliasgate` comes from and which environment runs it.
_WHICH = (*PYTHON, "-c", "import sys, aliasgate; print(aliasgate.__file__); print(sys.prefix)")
DEFAULT_TIMEOUT = 3600.0
CORPUS = "tests/eval/corpus"
OFFLINE = {"HF_HUB_OFFLINE": "1"}
ML_ON = {**OFFLINE, "ALIASGATE_DETECTION__ML__ENABLED": "true"}
# Variables that would point a command at another project, environment or tree, change how uv
# syncs, or narrow a pytest run; ALIASGATE_* settings and GIT_* go too, so that only the
# variables set here change the gateway and git acts on the repository it is given.
_DROPPED = frozenset(
    {
        "VIRTUAL_ENV",
        "UV_PROJECT",
        "UV_PROJECT_ENVIRONMENT",
        "UV_ENV_FILE",
        "UV_FROZEN",
        "UV_LOCKED",
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTEST_ADDOPTS",
        "PYTEST_PLUGINS",
    }
)
_DROPPED_PREFIXES = ("ALIASGATE_", "GIT_")
# How Hypothesis introduces the failing case it found (newer, then older versions).
_CASE_HEADERS = ("Failing test case:", "Falsifying example:")
# Characters of a failing case shown in the text report; the JSON report keeps it whole.
_CASE_SHOWN = 2000
# pytest exit codes: 0 all passed, 1 some failed, 5 no test collected.
_NO_TESTS = 5


class SetupError(Exception):
    """The trees cannot be prepared; nothing has been measured."""


@dataclass(frozen=True, slots=True)
class Corpus:
    """One evaluation report: the corpus files matching `pattern`, read with `config` if any."""

    name: str
    pattern: str
    config: str | None


CORPORA = (
    Corpus("synthetic", "synthetic.*.jsonl", None),
    Corpus("persons", "persons.*.jsonl", "persons.yaml"),
    Corpus("orgs", "orgs.*.jsonl", "orgs.yaml"),
)


@dataclass(frozen=True, slots=True)
class Outcome:
    """What one command did: its exit code (None when it timed out), output and duration."""

    command: tuple[str, ...]
    env: tuple[tuple[str, str], ...]
    code: int | None
    stdout: str
    stderr: str
    seconds: float


Runner = Callable[[Sequence[str], Path, Mapping[str, str], float | None], Outcome]


def run_command(
    command: Sequence[str], cwd: Path, env: Mapping[str, str], timeout: float | None
) -> Outcome:
    """Run a command in its own process group with `env` on top of an environment cleared of
    other projects, environments and gateway settings; stop the whole group on a timeout or
    interrupt."""
    full = {
        name: value
        for name, value in os.environ.items()
        if name not in _DROPPED and not name.startswith(_DROPPED_PREFIXES)
    }
    full.update(env)
    started = time.monotonic()
    process = subprocess.Popen(  # noqa: S603 - fixed command lines and the maintainer's arguments
        list(command),
        cwd=cwd,
        env=full,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
        start_new_session=True,
    )
    code: int | None
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        stop(process)
        stdout, stderr, code = "", f"timed out after {timeout} s", None
    except BaseException:
        stop(process)
        raise
    else:
        code = process.returncode
    seconds = time.monotonic() - started
    return Outcome(tuple(command), tuple(sorted(env.items())), code, stdout, stderr, seconds)


def _last_line(outcome: Outcome) -> str:
    for output in (outcome.stderr, outcome.stdout):
        lines = [line.strip() for line in output.splitlines() if line.strip()]
        if lines:
            return lines[-1]
    return ""


def _exit(outcome: Outcome) -> str:
    """How a command ended, for a report line."""
    if outcome.code is None:
        return outcome.stderr
    last = _last_line(outcome)
    return f"exit code {outcome.code}: {last}" if last else f"exit code {outcome.code}"


# --- pytest -------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Failure:
    """A failed or erroring test: its name, its message's first line, Hypothesis's cases."""

    name: str
    message: str
    cases: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TestRun:
    """The counts of one pytest run; `problem` says why the run itself did not complete."""

    target: str
    passed: int
    failed: int
    errors: int
    skipped: int
    seconds: float
    failures: tuple[Failure, ...]
    problem: str | None

    @property
    def ok(self) -> bool:
        """The run completed and no test failed or erred."""
        return self.problem is None and self.failed == 0 and self.errors == 0


def failing_cases(message: str) -> tuple[str, ...]:
    """The failing cases Hypothesis wrote into a failure message, header to closing parenthesis."""
    lines = message.splitlines()
    cases = []
    index = 0
    while index < len(lines):
        if lines[index].lstrip().startswith(_CASE_HEADERS):
            end = index
            if not lines[index].rstrip().endswith(")"):
                while end + 1 < len(lines) and lines[end].strip() != ")":
                    end += 1
            cases.append("\n".join(lines[index : end + 1]))
            index = end
        index += 1
    return tuple(cases)


def _failure(case: ET.Element, outcome: ET.Element) -> Failure:
    name = "::".join(part for part in (case.get("classname"), case.get("name")) if part)
    message = outcome.get("message") or ""
    first = message.splitlines()[0] if message.strip() else ""
    return Failure(name, first, failing_cases(message))


def read_tests(target: str, outcome: Outcome, report: Path) -> TestRun:
    """Read pytest's JUnit report of one run; a run that timed out, left no report, collected
    no test or ended with an unexpected exit code has a problem."""

    def problem(text: str) -> TestRun:
        return TestRun(target, 0, 0, 0, 0, outcome.seconds, (), text)

    if outcome.code is None:
        return problem(outcome.stderr)
    try:
        root = ET.parse(report).getroot()  # noqa: S314 - pytest's report of a run started here
    except (OSError, ET.ParseError):
        return problem(f"no pytest report, {_exit(outcome)}")
    suite = root if root.tag == "testsuite" else root.find("testsuite")
    if suite is None:
        return problem(f"no test suite in the pytest report, {_exit(outcome)}")
    tests, failed, errors, skipped = (
        int(suite.get(name, "0")) for name in ("tests", "failures", "errors", "skipped")
    )
    failures = tuple(
        _failure(case, child)
        for case in suite.iter("testcase")
        for child in case
        if child.tag in ("failure", "error")
    )
    issue = None
    if outcome.code == _NO_TESTS or tests == 0:
        issue = "no test ran"
    elif outcome.code not in (0, 1):
        issue = _exit(outcome)
    passed = max(tests - failed - errors - skipped, 0)
    seconds = float(suite.get("time", "0"))
    return TestRun(target, passed, failed, errors, skipped, seconds, failures, issue)


# --- evaluation ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Change:
    """One number that differs between BASE and HEAD; None on the side that lacks it."""

    language: str
    section: str
    entity_type: str
    metric: str
    before: object
    after: object


# Report sections that list one row per entity type.
_BY_TYPE = ("by_type", "linking")
_MISSING = object()


def _numbers(report: Mapping[str, Any]) -> dict[tuple[str, str, str, str], object]:
    numbers: dict[tuple[str, str, str, str], object] = {}
    for language, data in report.items():
        for key, value in data.items():
            if key in _BY_TYPE:
                for row in value:
                    for metric, number in row.items():
                        if metric != "entity_type":
                            numbers[(language, key, row["entity_type"], metric)] = number
            elif isinstance(value, list | dict):
                # Any other section is compared whole, so that a new one cannot hide a change.
                numbers[(language, "", "", key)] = json.dumps(value, sort_keys=True)
            else:
                numbers[(language, "", "", key)] = value
    return numbers


def compare_reports(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[Change]:
    """Every number of two `aliasgate.eval --format json` reports that differs, in key order."""
    old, new = _numbers(before), _numbers(after)
    changes = []
    for key in sorted(old.keys() | new.keys()):
        was, now = old.get(key, _MISSING), new.get(key, _MISSING)
        if was != now:
            changes.append(
                Change(
                    *key,
                    before=None if was is _MISSING else was,
                    after=None if now is _MISSING else now,
                )
            )
    return changes


@dataclass(frozen=True, slots=True)
class EvalResult:
    """BASE against HEAD for one evaluation report."""

    name: str
    changes: tuple[Change, ...]
    problem: str | None


# --- leak probe ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Counts:
    """Requests that leaked, were sent, and were rejected."""

    leaked: int
    requests: int
    rejected: int


@dataclass(frozen=True, slots=True)
class PlaceDelta:
    """The counts of one place on BASE and on HEAD; None on a side without that place."""

    place: str
    before: Counts | None
    after: Counts | None


@dataclass(frozen=True, slots=True)
class CandidateDelta:
    """One candidate's places (then their total) and controls, on BASE and on HEAD."""

    candidate: str
    places: tuple[PlaceDelta, ...]
    controls: PlaceDelta

    @property
    def control_leaked(self) -> bool:
        """A control leaked on either side: the probe itself is broken."""
        sides = (self.controls.before, self.controls.after)
        return any(side is not None and side.leaked > 0 for side in sides)


def _counts(data: Mapping[str, Any] | None) -> Counts | None:
    if data is None:
        return None
    return Counts(int(data["leaked"]), int(data["requests"]), int(data["rejected"]))


def compare_probes(
    before: Sequence[Mapping[str, Any]], after: Sequence[Mapping[str, Any]]
) -> tuple[CandidateDelta, ...]:
    """Pair the `leak_probe.py --json` summaries of BASE and HEAD by candidate and place."""
    old = {summary["candidate"]: summary for summary in before}
    new = {summary["candidate"]: summary for summary in after}
    deltas = []
    for name in [*new, *(name for name in old if name not in new)]:
        was, now = old.get(name), new.get(name)
        places = dict.fromkeys([*(now["places"] if now else ()), *(was["places"] if was else ())])
        rows = [
            PlaceDelta(
                place,
                _counts(was["places"].get(place) if was else None),
                _counts(now["places"].get(place) if now else None),
            )
            for place in places
        ]
        rows.append(
            PlaceDelta(
                "total",
                _counts(was["total"] if was else None),
                _counts(now["total"] if now else None),
            )
        )
        controls = PlaceDelta(
            "controls",
            _counts(was["controls"] if was else None),
            _counts(now["controls"] if now else None),
        )
        deltas.append(CandidateDelta(name, tuple(rows), controls))
    return tuple(deltas)


@dataclass(frozen=True, slots=True)
class ProbeResult:
    """BASE against HEAD for the candidates, without (`rules`) or with (`ml`) the ML layer."""

    mode: str
    candidates: tuple[CandidateDelta, ...]
    problem: str | None


# --- trees and measurements ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Trees:
    """HEAD checked out with its environment, BASE's copy, the plugin and pytest's reports."""

    base: str
    head: str
    head_dir: Path
    base_dir: Path
    plugin_dir: Path
    reports: Path

    @property
    def on_base(self) -> dict[str, str]:
        """The variables that make a command run on BASE's copy."""
        return {"PYTHONPATH": str(self.base_dir / "src")}


@dataclass(frozen=True, slots=True)
class Report:
    """Every measurement of one change, and the commands that produced them."""

    base: str
    head: str
    ml: bool
    stress: tuple[TestRun, ...]
    ml_tests: TestRun | None
    evaluation: tuple[EvalResult, ...]
    probe: tuple[ProbeResult, ...]
    commands: tuple[Outcome, ...]

    @property
    def ok(self) -> bool:
        """Every command ran, every test passed and no probe control leaked."""
        runs = [*self.stress, *([self.ml_tests] if self.ml_tests else [])]
        return (
            all(run.ok for run in runs)
            and all(result.problem is None for result in self.evaluation)
            and all(
                result.problem is None and not any(c.control_leaked for c in result.candidates)
                for result in self.probe
            )
        )


def _resolve(repo: Path, revision: str, runner: Runner, timeout: float | None) -> str:
    command = ("git", "rev-parse", "--verify", "--quiet", f"{revision}^{{commit}}")
    outcome = runner(command, repo, {}, timeout)
    if outcome.code != 0 or not outcome.stdout.strip():
        raise SetupError(f"{revision!r} is not a commit")
    return outcome.stdout.strip()


def prepare(
    repo: Path,
    base: str,
    head: str,
    workdir: Path,
    *,
    ml: bool,
    timeout: float | None,
    runner: Runner,
) -> Trees:
    """Check out HEAD in a worktree with its own environment and copy BASE's tree; refuse to go
    on unless HEAD's environment imports HEAD's `src`, and BASE's copy when PYTHONPATH names it."""

    def setup(command: tuple[str, ...], cwd: Path) -> None:
        outcome = runner(command, cwd, {}, timeout)
        if outcome.code != 0:
            raise SetupError(f"{' '.join(command)} failed: {_last_line(outcome)}")

    base_commit = _resolve(repo, base, runner, timeout)
    head_commit = _resolve(repo, head, runner, timeout)
    head_dir, base_dir = workdir / "head", workdir / "base"
    setup(("git", "worktree", "add", "--detach", str(head_dir), head_commit), repo)
    setup(("uv", "sync", "--locked", *(("--extra", "ml") if ml else ())), head_dir)
    archive = workdir / "base.tar"
    setup(
        ("git", "archive", "--format=tar", f"--output={archive}", base_commit, "src", CORPUS), repo
    )
    with tarfile.open(archive) as tar:
        tar.extractall(base_dir, filter="data")
    plugin_dir, reports = workdir / "plugin", workdir / "reports"
    plugin_dir.mkdir()
    reports.mkdir()
    (plugin_dir / "stress_plugin.py").write_text(STRESS_PLUGIN, encoding="utf-8")
    trees = Trees(base_commit, head_commit, head_dir, base_dir, plugin_dir, reports)
    sides: tuple[tuple[Mapping[str, str], Path, str], ...] = (
        ({}, head_dir / "src", "HEAD's environment does not import HEAD's src"),
        (trees.on_base, base_dir / "src", "PYTHONPATH does not import the copy of BASE"),
    )
    for env, src, refusal in sides:
        if not _imports(runner(_WHICH, head_dir, env, timeout), src, head_dir):
            raise SetupError(refusal)
    return trees


def _imports(outcome: Outcome, src: Path, environment: Path) -> bool:
    """`_WHICH` found the package under `src`, run by an environment under `environment`."""
    lines = outcome.stdout.strip().splitlines()
    if outcome.code != 0 or len(lines) != 2:
        return False
    package, prefix = (Path(line).resolve() for line in lines)
    return package.is_relative_to(src.resolve()) and prefix.is_relative_to(environment.resolve())


def _pytest(
    trees: Trees,
    name: str,
    target: str,
    args: tuple[str, ...],
    env: Mapping[str, str],
    timeout: float | None,
    runner: Runner,
) -> TestRun:
    report = trees.reports / f"{name}.xml"
    command = (*PYTEST, "-q", "-p", "no:cacheprovider", f"--junitxml={report}", *args)
    return read_tests(target, runner(command, trees.head_dir, env, timeout), report)


def _evaluate(
    trees: Trees, corpus: Corpus, ml: bool, timeout: float | None, runner: Runner
) -> EvalResult:
    reports: dict[str, Any] = {}
    problems = []
    for side, root, env in (("base", trees.base_dir, trees.on_base), ("head", trees.head_dir, {})):
        directory = root / CORPUS
        files = sorted(str(path) for path in directory.glob(corpus.pattern))
        if not files:
            problems.append(f"{side}: no {corpus.pattern} in {CORPUS}")
            continue
        config = ("--config", str(directory / corpus.config)) if corpus.config else ()
        command = (*PYTHON, "-m", "aliasgate.eval", *config, *files, "--format", "json")
        outcome = runner(command, trees.head_dir, env | (ML_ON if ml else {}), timeout)
        if outcome.code != 0:
            problems.append(f"{side}: {_exit(outcome)}")
            continue
        try:
            reports[side] = json.loads(outcome.stdout)
        except json.JSONDecodeError:
            problems.append(f"{side}: not JSON")
    name = f"{corpus.name} --ml" if ml else corpus.name
    if problems:
        return EvalResult(name, (), "; ".join(problems))
    try:
        changes = compare_reports(reports["base"], reports["head"])
    except (AttributeError, KeyError, TypeError) as exc:
        return EvalResult(name, (), f"a report has an unexpected shape ({type(exc).__name__})")
    return EvalResult(name, tuple(changes), None)


def _probe(
    trees: Trees, candidates: Sequence[str], ml: bool, timeout: float | None, runner: Runner
) -> ProbeResult:
    script = trees.head_dir / "tools" / "leak_probe.py"
    command = (*PYTHON, str(script), *candidates, "--json", *(("--ml",) if ml else ()))
    summaries: dict[str, Any] = {}
    problems = []
    for side, env in (("base", trees.on_base), ("head", {})):
        # A leaked control exits 1 after printing the summaries; read them whatever the code.
        outcome = runner(command, trees.head_dir, env | (OFFLINE if ml else {}), timeout)
        try:
            summaries[side] = json.loads(outcome.stdout)
        except json.JSONDecodeError:
            problems.append(f"{side}: not JSON, {_exit(outcome)}")
    mode = "ml" if ml else "rules"
    if problems:
        return ProbeResult(mode, (), "; ".join(problems))
    try:
        deltas = compare_probes(summaries["base"], summaries["head"])
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        return ProbeResult(mode, (), f"a summary has an unexpected shape ({type(exc).__name__})")
    return ProbeResult(mode, deltas, None)


def measure(
    trees: Trees,
    *,
    stress: Sequence[str],
    probes: Sequence[str],
    ml: bool,
    timeout: float | None,
    runner: Runner,
) -> Report:
    """Run every measurement in order: stress, ML tests, evaluation, leak probe."""
    stressed = tuple(
        _pytest(
            trees,
            f"stress-{index}",
            target,
            ("-p", "stress_plugin", "-m", "not ml", target),
            {"PYTHONPATH": str(trees.plugin_dir)},
            timeout,
            runner,
        )
        for index, target in enumerate(stress)
    )
    ml_tests = _pytest(trees, "ml", "-m ml", ("-m", "ml"), OFFLINE, timeout, runner) if ml else None
    modes = (False, True) if ml else (False,)
    evaluation = tuple(
        _evaluate(trees, corpus, with_ml, timeout, runner)
        for with_ml in modes
        for corpus in CORPORA
    )
    probe = (
        tuple(_probe(trees, probes, with_ml, timeout, runner) for with_ml in modes)
        if probes
        else ()
    )
    return Report(trees.base, trees.head, ml, stressed, ml_tests, evaluation, probe, ())


def _remove(repo: Path, workdir: Path, runner: Runner) -> None:
    head_dir = workdir / "head"
    removed = True
    if head_dir.exists():
        outcome = runner(("git", "worktree", "remove", "--force", str(head_dir)), repo, {}, None)
        removed = outcome.code == 0
    shutil.rmtree(workdir, ignore_errors=True)
    if not removed:  # the directory is gone now, so prune drops its entry
        runner(("git", "worktree", "prune"), repo, {}, None)


def verify(
    repo: Path,
    base: str,
    head: str,
    *,
    stress: Sequence[str] = (),
    probes: Sequence[str] = (),
    ml: bool = True,
    timeout: float | None = None,
    runner: Runner = run_command,
    tmp: Path | None = None,
) -> Report:
    """Prepare the trees and measure; the worktree and the copies are removed whatever happens."""
    commands: list[Outcome] = []

    def recording(
        command: Sequence[str], cwd: Path, env: Mapping[str, str], limit: float | None
    ) -> Outcome:
        outcome = runner(command, cwd, env, limit)
        commands.append(outcome)
        return outcome

    workdir = Path(tempfile.mkdtemp(prefix="verify-", dir=tmp))
    try:
        trees = prepare(repo, base, head, workdir, ml=ml, timeout=timeout, runner=recording)
        report = measure(
            trees, stress=stress, probes=probes, ml=ml, timeout=timeout, runner=recording
        )
    finally:
        _remove(repo, workdir, runner)
    return dataclasses.replace(report, commands=tuple(commands))


# --- report -------------------------------------------------------------------------------------


def _number(value: object) -> str:
    if value is None:
        return "missing"
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


def _ratio(counts: Counts | None) -> str:
    return "-" if counts is None else f"{counts.leaked}/{counts.requests}"


def _rejected(counts: Counts | None) -> str:
    return "-" if counts is None else str(counts.rejected)


def _test_lines(run: TestRun) -> list[str]:
    line = (
        f"  {run.target}: {run.passed} passed, {run.failed} failed, {run.errors} errors, "
        f"{run.skipped} skipped, {run.seconds:.1f} s"
    )
    lines = [f"{line}, problem: {run.problem}" if run.problem else line]
    for failure in run.failures:
        lines.append(f"    FAILED {failure.name}: {failure.message}")
        for case in failure.cases:
            shown = case
            if len(case) > _CASE_SHOWN:
                shown = case[:_CASE_SHOWN] + "\n... (cut; the --json report has it whole)"
            lines += [f"      {text}" for text in shown.splitlines()]
    return lines


def render(report: Report) -> str:
    """The report as text: numbers only, in a fixed order, then `Runs: complete` or FAILED."""
    lines = [
        f"verify: base {report.base[:12]}, head {report.head[:12]}, "
        f"ML {'on' if report.ml else 'off'}",
        "",
        f"Stress ({STRESS_EXAMPLES:,} examples), on head",
    ]
    lines += [line for run in report.stress for line in _test_lines(run)] or [
        "  no property test given"
    ]
    lines += ["", "ML tests, on head"]
    lines += _test_lines(report.ml_tests) if report.ml_tests else ["  not run (--no-ml)"]
    lines += ["", "Evaluation, base -> head"]
    for result in report.evaluation:
        if result.problem:
            lines.append(f"  {result.name}: problem: {result.problem}")
        elif not result.changes:
            lines.append(f"  {result.name}: identical")
        else:
            count = len(result.changes)
            lines.append(f"  {result.name}: {count} number{'' if count == 1 else 's'} changed")
            for change in result.changes:
                parts = (change.language, change.section, change.entity_type, change.metric)
                label = " ".join(part for part in parts if part)
                lines.append(f"    {label}: {_number(change.before)} -> {_number(change.after)}")
    lines += ["", "Leak probe, base -> head"]
    if not report.probe:
        lines.append("  no candidate given")
    for probe in report.probe:
        if probe.problem:
            lines.append(f"  {probe.mode}: problem: {probe.problem}")
        for delta in probe.candidates:
            lines.append(f"  {delta.candidate} ({probe.mode})")
            for row in (*delta.places, delta.controls):
                more = row.before and row.after and row.after.leaked > row.before.leaked
                lines.append(
                    f"    {row.place}: leaked {_ratio(row.before)} -> {_ratio(row.after)}, "
                    f"rejected {_rejected(row.before)} -> {_rejected(row.after)}"
                    + (", more leaked on head" if more else "")
                )
            if delta.control_leaked:
                lines.append("    a control leaked: the probe itself is broken")
    lines += ["", f"Runs: {'complete' if report.ok else 'FAILED'}"]
    return "\n".join(lines)


def _command(outcome: Outcome) -> dict[str, Any]:
    data: dict[str, Any] = {
        "command": list(outcome.command),
        "env": dict(outcome.env),
        "code": outcome.code,
        "seconds": round(outcome.seconds, 1),
    }
    if outcome.code != 0:
        data["output"] = (outcome.stdout + outcome.stderr).splitlines()[-20:]
    return data


def as_json(report: Report) -> dict[str, Any]:
    """The report as JSON data, with every command line, its variables, exit code and time."""
    data = dataclasses.asdict(report)
    data["commands"] = [_command(outcome) for outcome in report.commands]
    data["runs_complete"] = report.ok
    return data


@contextlib.contextmanager
def exit_on_signals() -> Iterator[None]:
    """While the block runs, SIGTERM and SIGHUP raise SystemExit, so that its `finally` clauses
    (stopping a run's process group, removing the worktree) run; the old handlers come back."""

    def leave(signum: int, frame: FrameType | None) -> None:
        for each in old:  # a second signal must not cut the cleanup short
            signal.signal(each, signal.SIG_IGN)
        raise SystemExit(128 + signum)

    old = {signum: signal.getsignal(signum) for signum in (signal.SIGTERM, signal.SIGHUP)}
    for signum in old:
        signal.signal(signum, leave)
    try:
        yield
    finally:
        for signum, handler in old.items():
            signal.signal(signum, signal.SIG_DFL if handler is None else handler)


def main(
    argv: list[str] | None = None, *, runner: Runner = run_command, tmp: Path | None = None
) -> int:
    """Run the command line; see the module docstring for the exit codes."""
    parser = argparse.ArgumentParser(prog="verify", description=__doc__.splitlines()[0])
    parser.add_argument("--base", required=True, help="the commit to compare with (main's)")
    parser.add_argument("--head", required=True, help="the committed change to measure")
    parser.add_argument(
        "--stress",
        nargs="+",
        action="extend",
        default=[],
        metavar="TEST",
        help="property tests to stress",
    )
    parser.add_argument(
        "--probe",
        nargs="+",
        action="extend",
        default=[],
        metavar="CANDIDATE",
        help="leak-probe candidates",
    )
    parser.add_argument("--no-ml", dest="ml", action="store_false", help="leave out ML runs")
    parser.add_argument(
        "--timeout", type=float, default=DEFAULT_TIMEOUT, help="seconds per command"
    )
    parser.add_argument("--json", type=Path, default=None, help="also write the report here")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="the repository root")
    args = parser.parse_args(argv)
    try:
        with exit_on_signals():
            report = verify(
                args.root,
                args.base,
                args.head,
                stress=args.stress,
                probes=args.probe,
                ml=args.ml,
                timeout=args.timeout,
                runner=runner,
                tmp=tmp,
            )
    except SetupError as exc:
        print(f"verify: {exc}", file=sys.stderr)
        return 2
    print(render(report))
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(as_json(report), indent=2) + "\n", encoding="utf-8")
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
