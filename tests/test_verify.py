"""The change verifier (tools/verify.py): reading pytest's reports, comparing evaluation and leak
probe numbers, and preparing the trees of a throwaway git repository with uv answered by a fake."""

import contextlib
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest

import mutants
import verify

# --- pytest reports -------------------------------------------------------------------------------

_SUITE = (
    '<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">'
    '<testsuite name="pytest" errors="{errors}" failures="{failures}" skipped="{skipped}" '
    'tests="{tests}" time="{time}">{cases}</testsuite></testsuites>'
)
_FAILING = (
    '<testcase classname="tests.test_x" name="test_fails" time="0.05">'
    '<failure message="assert 10 &lt; 10&#10;{header} test_fails(&#10;    n=10,&#10;)">'
    "E       assert 10 &lt; 10</failure></testcase>"
)
_PLAIN_FAILURE = (
    '<testcase classname="tests.test_x" name="test_plain" time="0.01">'
    '<failure message="assert 1 == 2&#10;  where more lines follow">E   ...</failure></testcase>'
)
_ERROR = (
    '<testcase classname="tests.test_x" name="test_broken" time="0.01">'
    '<error message="failed on setup with &quot;fixture missing&quot;">E   ...</error></testcase>'
)
_PASSING = '<testcase classname="tests.test_x" name="test_passes" time="0.00" />'


def _report(tmp_path: Path, cases: str, **counts: object) -> Path:
    path = tmp_path / "report.xml"
    path.write_text(_SUITE.format(cases=cases, **counts), encoding="utf-8")
    return path


def _outcome(code: int | None = 0, stdout: str = "", stderr: str = "") -> verify.Outcome:
    return verify.Outcome(("pytest",), (), code, stdout, stderr, 1.0)


@pytest.mark.parametrize("header", ["Failing test case:", "Falsifying example:"])
def test_a_failing_property_reports_its_name_and_failing_test_case(
    tmp_path: Path, header: str
) -> None:
    cases = _FAILING.format(header=header) + _PASSING
    report = _report(tmp_path, cases, errors=0, failures=1, skipped=1, tests=3, time="12.5")
    run = verify.read_tests("tests/test_x.py", _outcome(1), report)
    assert (run.passed, run.failed, run.errors, run.skipped) == (1, 1, 0, 1)
    assert run.seconds == 12.5
    assert run.problem is None
    assert run.failures == (
        verify.Failure(
            "tests.test_x::test_fails", "assert 10 < 10", (f"{header} test_fails(\n    n=10,\n)",)
        ),
    )


def test_a_failure_without_a_test_case_and_an_error_report_their_first_line(
    tmp_path: Path,
) -> None:
    report = _report(
        tmp_path, _PLAIN_FAILURE + _ERROR, errors=1, failures=1, skipped=0, tests=2, time="1"
    )
    run = verify.read_tests("tests/test_x.py", _outcome(1), report)
    assert (run.passed, run.failed, run.errors) == (0, 1, 1)
    assert run.failures == (
        verify.Failure("tests.test_x::test_plain", "assert 1 == 2", ()),
        verify.Failure("tests.test_x::test_broken", 'failed on setup with "fixture missing"', ()),
    )


def test_a_passing_run_reports_its_counts_and_time(tmp_path: Path) -> None:
    report = _report(tmp_path, _PASSING, errors=0, failures=0, skipped=0, tests=1, time="0.25")
    run = verify.read_tests("-m ml", _outcome(0), report)
    assert run == verify.TestRun("-m ml", 1, 0, 0, 0, 0.25, (), None)
    assert run.ok


@pytest.mark.parametrize(
    ("outcome", "problem"),
    [
        (_outcome(None, stderr="timed out after 5.0 s"), "timed out after 5.0 s"),
        (_outcome(4, stderr="ERROR: file or directory not found: tests/x.py\n"), "exit code 4"),
        (_outcome(0, stdout="a line\n\n"), "no pytest report"),
    ],
    ids=["timed-out", "usage-error", "no-report"],
)
def test_a_run_that_timed_out_or_left_no_report_is_a_problem(
    tmp_path: Path, outcome: verify.Outcome, problem: str
) -> None:
    run = verify.read_tests("tests/x.py", outcome, tmp_path / "absent.xml")
    assert run.problem is not None
    assert problem in run.problem
    assert not run.ok


def test_a_run_that_collected_no_test_is_a_problem(tmp_path: Path) -> None:
    report = _report(tmp_path, "", errors=0, failures=0, skipped=0, tests=0, time="0.1")
    run = verify.read_tests("tests/x.py::test_gone", _outcome(5), report)
    assert run.problem == "no test ran"
    assert not run.ok


def test_a_real_failing_property_is_read_from_pytests_report(tmp_path: Path) -> None:
    (tmp_path / "test_prop.py").write_text(
        "from hypothesis import given, strategies as st\n\n\n"
        "@given(st.integers())\ndef test_small(n):\n    assert n < 10\n",
        encoding="utf-8",
    )
    report = tmp_path / "report.xml"
    outcome = verify.run_command(
        (sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={report}"),
        tmp_path,
        {},
        60,
    )
    run = verify.read_tests("test_prop.py", outcome, report)
    assert (run.passed, run.failed) == (0, 1)
    [failure] = run.failures
    assert failure.name == "test_prop::test_small"
    [case] = failure.cases
    assert case.endswith("test_small(\n    n=10,\n)")


# --- evaluation reports ---------------------------------------------------------------------------


def _scores(entity_type: str, recall: float) -> dict[str, object]:
    return {
        "entity_type": entity_type,
        "gold": 4,
        "predicted": 4,
        "exact_tp": 4,
        "overlap_tp": 4,
        "recall_exact": recall,
        "recall_overlap": 1.0,
        "precision_exact": 1.0,
    }


def _language(leak_rate: float = 0.0, *types: dict[str, object]) -> dict[str, object]:
    return {
        "examples": 10,
        "leak_rate": leak_rate,
        "leaked_chars": 0,
        "gold_chars": 120,
        "round_trip_failures": 0,
        "examples_without_entities": 2,
        "flagged_without_entities": 0,
        "by_type": list(types),
        "missed_spans": 0,
        "misses": [],
        "linking": [
            {"entity_type": "PERSON", "mentions": 3, "placed": 3, "link_recall": 1.0},
        ],
        "wrong_merge_pairs": 0,
        "wrong_merges": [],
    }


def test_identical_reports_have_no_changes() -> None:
    report = {"en": _language(0.0, _scores("EMAIL", 1.0))}
    assert verify.compare_reports(report, json.loads(json.dumps(report))) == []


def test_every_changed_number_is_reported_with_its_language_type_and_metric() -> None:
    before = {"en": _language(0.1, _scores("EMAIL", 0.5)), "es": _language()}
    after = {"en": _language(0.0, _scores("EMAIL", 1.0)), "es": _language()}
    after["es"]["linking"] = [
        {"entity_type": "PERSON", "mentions": 3, "placed": 2, "link_recall": 1.0}
    ]
    assert verify.compare_reports(before, after) == [
        verify.Change("en", "", "", "leak_rate", 0.1, 0.0),
        verify.Change("en", "by_type", "EMAIL", "recall_exact", 0.5, 1.0),
        verify.Change("es", "linking", "PERSON", "placed", 3, 2),
    ]


def test_a_type_or_language_on_one_side_only_is_missing_on_the_other() -> None:
    before = {"en": _language(0.0, _scores("EMAIL", 1.0))}
    after = {"en": _language(0.0, _scores("EMAIL", 1.0), _scores("IBAN", 1.0)), "es": {}}
    changes = verify.compare_reports(before, after)
    assert verify.Change("en", "by_type", "IBAN", "recall_exact", None, 1.0) in changes
    assert all(change.before is None for change in changes)
    assert {change.entity_type for change in changes} == {"IBAN"}
    gone = verify.compare_reports(after, before)
    assert verify.Change("en", "by_type", "IBAN", "gold", 4, None) in gone


# --- leak probe -----------------------------------------------------------------------------------


def _counts(leaked: int, requests: int = 8, rejected: int = 0) -> dict[str, int]:
    return {"leaked": leaked, "requests": requests, "rejected": rejected}


def _summary(name: str, leaked: int, *, control: int = 0, rejected: int = 0) -> dict[str, object]:
    return {
        "candidate": name,
        "places": {"pasted text": _counts(leaked, rejected=rejected), "tool result": _counts(0)},
        "total": _counts(leaked, 16, rejected),
        "controls": _counts(control, 2),
    }


def test_probe_counts_are_compared_per_candidate_and_place() -> None:
    [delta] = verify.compare_probes([_summary("glued", 8)], [_summary("glued", 0, rejected=1)])
    assert delta.candidate == "glued"
    assert [row.place for row in delta.places] == ["pasted text", "tool result", "total"]
    assert delta.places[0] == verify.PlaceDelta(
        "pasted text", verify.Counts(8, 8, 0), verify.Counts(0, 8, 1)
    )
    assert delta.controls == verify.PlaceDelta(
        "controls", verify.Counts(0, 2, 0), verify.Counts(0, 2, 0)
    )
    assert not delta.control_leaked


def test_a_candidate_new_on_head_has_no_base_counts() -> None:
    [delta] = verify.compare_probes([], [_summary("new", 0)])
    assert all(row.before is None for row in delta.places)
    assert delta.controls.before is None


@pytest.mark.parametrize(("base", "head"), [(1, 0), (0, 1)], ids=["on-base", "on-head"])
def test_a_leaked_control_is_flagged(base: int, head: int) -> None:
    [delta] = verify.compare_probes(
        [_summary("glued", 0, control=base)], [_summary("glued", 0, control=head)]
    )
    assert delta.control_leaked


# --- running commands -----------------------------------------------------------------------------


def test_a_command_reports_its_exit_code_output_and_the_variables_set_for_it(
    tmp_path: Path,
) -> None:
    command = (
        sys.executable,
        "-c",
        "import os, sys; print(os.environ['EXTRA']); sys.stderr.write('err'); sys.exit(3)",
    )
    outcome = verify.run_command(command, tmp_path, {"EXTRA": "value"}, None)
    assert outcome.command == command
    assert outcome.env == (("EXTRA", "value"),)
    assert (outcome.code, outcome.stdout, outcome.stderr) == (3, "value\n", "err")
    assert outcome.seconds >= 0


_ELSEWHERE = (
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
    "GIT_DIR",
    "GIT_WORK_TREE",
    "ALIASGATE_DETECTION__ML__ENABLED",
)


def test_a_command_inherits_no_other_project_environment_tree_or_gateway_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in _ELSEWHERE:
        monkeypatch.setenv(name, "/elsewhere")
    monkeypatch.setenv("KEPT_FOR_THE_TEST", "yes")
    script = "import json, os; print(json.dumps(dict(os.environ)))"
    outcome = verify.run_command((sys.executable, "-I", "-c", script), tmp_path, {}, None)
    env = json.loads(outcome.stdout)
    assert env["KEPT_FOR_THE_TEST"] == "yes"
    assert not set(_ELSEWHERE) & set(env)
    assert not [name for name in env if name.startswith(("ALIASGATE_", "GIT_"))]


def test_a_command_that_takes_too_long_is_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mutants, "KILL_GRACE", 0.2)
    started = time.monotonic()
    outcome = verify.run_command(
        (sys.executable, "-c", "import time; time.sleep(30)"), tmp_path, {}, 0.5
    )
    assert outcome.code is None
    assert outcome.stderr == "timed out after 0.5 s"
    assert time.monotonic() - started < 10


def test_the_stress_plugin_gives_every_property_20000_examples_and_no_deadline(
    tmp_path: Path,
) -> None:
    (tmp_path / "stress_plugin.py").write_text(verify.STRESS_PLUGIN, encoding="utf-8")
    (tmp_path / "test_settings.py").write_text(
        "from hypothesis import settings\n\n\n"
        "def test_the_default_profile():\n"
        "    assert settings.default.max_examples == 20_000\n"
        "    assert settings.default.deadline is None\n\n\n"
        "def test_explicit_settings():\n"
        "    explicit = settings(max_examples=5, deadline=200)\n"
        "    assert (explicit.max_examples, explicit.deadline) == (20_000, None)\n",
        encoding="utf-8",
    )
    outcome = verify.run_command(
        (sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "stress_plugin"),
        tmp_path,
        {"PYTHONPATH": str(tmp_path)},
        60,
    )
    assert outcome.code == 0, outcome.stdout
    assert "2 passed" in outcome.stdout


# --- a throwaway repository, with uv answered by a fake ------------------------------------------


def _git(root: Path, *args: str) -> str:
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    done = subprocess.run(  # noqa: S603 - a fixed git command line in a temporary repository
        [  # noqa: S607 - git from PATH, as the tool itself runs it
            "git",
            "-C",
            str(root),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.com",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.hooksPath=/dev/null",
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return done.stdout.strip()


@dataclass(frozen=True, slots=True)
class Repo:
    root: Path
    base: str
    head: str


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    root = tmp_path / "repo"
    corpus = root / "tests" / "eval" / "corpus"
    corpus.mkdir(parents=True)
    (root / "src" / "aliasgate").mkdir(parents=True)
    (root / "tools").mkdir()
    for name in ("synthetic.en.jsonl", "synthetic.es.jsonl", "persons.en.jsonl", "orgs.en.jsonl"):
        (corpus / name).write_text("{}\n", encoding="utf-8")
    for name in ("persons.yaml", "orgs.yaml"):
        (corpus / name).write_text("detection: {}\n", encoding="utf-8")
    (root / "tools" / "leak_probe.py").write_text("", encoding="utf-8")
    (root / "outside.txt").write_text("not copied\n", encoding="utf-8")
    init = root / "src" / "aliasgate" / "__init__.py"
    init.write_text('TREE = "base"\n', encoding="utf-8")
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    base = _git(root, "rev-parse", "HEAD")
    init.write_text('TREE = "head"\n', encoding="utf-8")
    _git(root, "commit", "-q", "-am", "head")
    return Repo(root, base, _git(root, "rev-parse", "HEAD"))


@dataclass(frozen=True, slots=True)
class Call:
    command: tuple[str, ...]
    cwd: Path
    env: dict[str, str]


class FakeUv:
    """Runs git for real and answers uv: tests pass, base reports a lower recall and a leak."""

    def __init__(
        self, *, imports_base: bool = True, head_import: str = "", failing: str = ""
    ) -> None:
        self.calls: list[Call] = []
        self.imports_base = imports_base
        self.head_import = head_import
        self.failing = failing

    def __call__(
        self, command: Sequence[str], cwd: Path, env: Mapping[str, str], timeout: float | None
    ) -> verify.Outcome:
        command = tuple(command)
        if command[0] == "git":
            return verify.run_command(command, cwd, env, timeout)
        self.calls.append(Call(command, cwd, dict(env)))
        on_base = "PYTHONPATH" in env and env["PYTHONPATH"].endswith("src")
        code, stdout = 0, ""
        if "-c" in command:
            package = f"{cwd}/src/aliasgate/__init__.py\n{cwd}/.venv\n"
            if on_base and self.imports_base:
                package = f"{env['PYTHONPATH']}/aliasgate/__init__.py\n{cwd}/.venv\n"
            elif not on_base and self.head_import:
                package = self.head_import
            stdout = package
        elif tuple(command[:4]) == verify.PYTEST:
            code = self._pytest(command)
        elif "aliasgate.eval" in command:
            stdout = json.dumps({"en": _language(0.0, _scores("EMAIL", 0.5 if on_base else 1.0))})
        elif any(part.endswith("leak_probe.py") for part in command):
            names = [part for part in command if part.startswith("cand")]
            stdout = json.dumps([_summary(name, 8 if on_base else 0) for name in names])
        return verify.Outcome(tuple(command), tuple(sorted(env.items())), code, stdout, "", 0.1)

    def _pytest(self, command: Sequence[str]) -> int:
        [report] = [part.split("=", 1)[1] for part in command if part.startswith("--junitxml=")]
        failing = bool(self.failing) and self.failing in command
        case = _FAILING.format(header="Failing test case:") if failing else _PASSING
        Path(report).write_text(
            _SUITE.format(
                cases=case, errors=0, failures=int(failing), skipped=0, tests=1, time="2.0"
            ),
            encoding="utf-8",
        )
        return int(failing)

    def matching(self, *parts: str) -> list[Call]:
        return [call for call in self.calls if all(part in call.command for part in parts)]


def _verify(
    repo: Repo,
    fake: FakeUv,
    tmp_path: Path,
    *,
    stress: tuple[str, ...] = ("tests/test_a.py",),
    probes: tuple[str, ...] = ("cand-one",),
    ml: bool = True,
) -> verify.Report:
    return verify.verify(
        repo.root,
        repo.base,
        repo.head,
        stress=stress,
        probes=probes,
        ml=ml,
        runner=fake,
        tmp=tmp_path,
    )


def _worktrees(root: Path) -> list[str]:
    listing = _git(root, "worktree", "list", "--porcelain")
    return [line for line in listing.splitlines() if line.startswith("worktree ")]


def test_head_is_measured_in_a_worktree_and_base_from_a_copy_of_its_tree(
    repo: Repo, tmp_path: Path
) -> None:
    seen: dict[str, str] = {}

    class Inspecting(FakeUv):
        def __call__(
            self, command: Sequence[str], cwd: Path, env: Mapping[str, str], timeout: float | None
        ) -> verify.Outcome:
            if tuple(command[:2]) == ("uv", "sync"):
                seen["head"] = (cwd / "src" / "aliasgate" / "__init__.py").read_text("utf-8")
                seen["head-commit"] = _git(cwd, "rev-parse", "HEAD")
            if "-c" in command and "PYTHONPATH" in env:
                base = Path(env["PYTHONPATH"])
                seen["base"] = (base / "aliasgate" / "__init__.py").read_text("utf-8")
                seen["outside"] = str((base.parent / "outside.txt").exists())
                seen["corpus"] = str((base.parent / "tests/eval/corpus/persons.yaml").exists())
            if "stress_plugin" in command:
                plugin = Path(env["PYTHONPATH"]) / "stress_plugin.py"
                seen["plugin"] = str(plugin.read_text("utf-8") == verify.STRESS_PLUGIN)
            return super().__call__(command, cwd, env, timeout)

    report = _verify(repo, Inspecting(), tmp_path)
    assert seen == {
        "head": 'TREE = "head"\n',
        "head-commit": repo.head,
        "base": 'TREE = "base"\n',
        "outside": "False",
        "corpus": "True",
        "plugin": "True",
    }
    assert (report.base, report.head) == (repo.base, repo.head)
    assert report.ok


def test_the_worktree_and_the_copies_are_removed_afterwards(repo: Repo, tmp_path: Path) -> None:
    _verify(repo, FakeUv(), tmp_path)
    assert len(_worktrees(repo.root)) == 1
    assert not list(tmp_path.glob("verify-*"))
    assert _git(repo.root, "status", "--short") == ""


@pytest.mark.parametrize("which", ["base", "head"])
def test_a_revision_that_is_not_a_commit_stops_before_anything_runs(
    repo: Repo, tmp_path: Path, which: str
) -> None:
    fake = FakeUv()
    revisions = {"base": repo.base, "head": repo.head, which: "no-such-branch"}
    with pytest.raises(verify.SetupError, match=r"'no-such-branch' is not a commit"):
        verify.verify(repo.root, revisions["base"], revisions["head"], runner=fake, tmp=tmp_path)
    assert fake.calls == []
    assert not list(tmp_path.glob("verify-*"))


def test_a_base_copy_that_python_does_not_import_stops_the_run(repo: Repo, tmp_path: Path) -> None:
    fake = FakeUv(imports_base=False)
    with pytest.raises(verify.SetupError, match="does not import the copy of BASE"):
        _verify(repo, fake, tmp_path)
    assert not fake.matching("aliasgate.eval")
    assert len(_worktrees(repo.root)) == 1
    assert not list(tmp_path.glob("verify-*"))


@pytest.mark.parametrize(
    "answer",
    [
        "/elsewhere/src/aliasgate/__init__.py\n{cwd}/.venv\n",
        "{cwd}/src/aliasgate/__init__.py\n/elsewhere/.venv\n",
        "{cwd}/src/aliasgate/__init__.py\n",
    ],
    ids=["other-package", "other-environment", "one-line"],
)
def test_a_head_environment_that_does_not_import_heads_src_stops_the_run(
    repo: Repo, tmp_path: Path, answer: str
) -> None:
    class OtherHead(FakeUv):
        def __call__(
            self, command: Sequence[str], cwd: Path, env: Mapping[str, str], timeout: float | None
        ) -> verify.Outcome:
            self.head_import = answer.format(cwd=cwd)
            return super().__call__(command, cwd, env, timeout)

    fake = OtherHead()
    with pytest.raises(verify.SetupError, match="HEAD's environment does not import HEAD's src"):
        _verify(repo, fake, tmp_path)
    assert not fake.matching("aliasgate.eval")
    assert len(_worktrees(repo.root)) == 1


def test_a_failed_setup_command_stops_the_run(repo: Repo, tmp_path: Path) -> None:
    class SyncFails(FakeUv):
        def __call__(
            self, command: Sequence[str], cwd: Path, env: Mapping[str, str], timeout: float | None
        ) -> verify.Outcome:
            if command[:2] == ("uv", "sync"):
                return verify.Outcome(tuple(command), (), 1, "", "lock mismatch\n", 0.1)
            return super().__call__(command, cwd, env, timeout)

    with pytest.raises(
        verify.SetupError, match="uv sync --locked --extra ml failed: lock mismatch"
    ):
        _verify(repo, SyncFails(), tmp_path)
    assert len(_worktrees(repo.root)) == 1


def test_every_measurement_runs_on_the_right_tree_with_the_right_environment(
    repo: Repo, tmp_path: Path
) -> None:
    fake = FakeUv()
    report = _verify(repo, fake, tmp_path, stress=("tests/test_a.py", "tests/test_b.py::test_c"))
    [sync] = fake.matching("uv", "sync")
    assert sync.command == ("uv", "sync", "--locked", "--extra", "ml")

    stress = fake.matching("-p", "stress_plugin")
    assert [call.command[-1] for call in stress] == ["tests/test_a.py", "tests/test_b.py::test_c"]
    for call in stress:
        assert call.command[:4] == verify.PYTEST
        assert call.command[call.command.index("-m") + 1] == "not ml"
        assert set(call.env) == {"PYTHONPATH"}
        assert call.cwd == sync.cwd
    [ml] = [call for call in fake.matching("-m", "ml") if "stress_plugin" not in call.command]
    assert ml.env == {"HF_HUB_OFFLINE": "1"}

    evaluations = fake.matching("aliasgate.eval")
    assert len(evaluations) == 12
    on_base = [call for call in evaluations if "PYTHONPATH" in call.env]
    assert len(on_base) == 6
    for call in on_base:
        base = Path(call.env["PYTHONPATH"]).parent
        corpus = [part for part in call.command if part.endswith((".jsonl", ".yaml"))]
        assert corpus
        assert all(Path(part).is_relative_to(base) for part in corpus)
    on_head = [call for call in evaluations if "PYTHONPATH" not in call.env]
    for call in on_head:
        corpus = [part for part in call.command if part.endswith((".jsonl", ".yaml"))]
        assert corpus
        assert all(Path(part).is_relative_to(sync.cwd) for part in corpus)
    with_ml = [call for call in evaluations if call.env.get("ALIASGATE_DETECTION__ML__ENABLED")]
    assert len(with_ml) == 6
    assert all(call.env["HF_HUB_OFFLINE"] == "1" for call in with_ml)
    persons = [call for call in evaluations if any("persons." in part for part in call.command)]
    assert len(persons) == 4
    for call in persons:
        assert call.command[call.command.index("--config") + 1].endswith("persons.yaml")
    synthetic = [call for call in evaluations if any("synthetic." in p for p in call.command)]
    assert [len([p for p in call.command if p.endswith(".jsonl")]) for call in synthetic] == [2] * 4
    assert all("--config" not in call.command for call in synthetic)

    probes = fake.matching("--json", "cand-one")
    assert len(probes) == 4
    for call in probes:
        assert call.cwd == sync.cwd
        assert call.command[4] == str(sync.cwd / "tools" / "leak_probe.py")
        assert ("HF_HUB_OFFLINE" in call.env) == ("--ml" in call.command)

    assert [run.target for run in report.stress] == ["tests/test_a.py", "tests/test_b.py::test_c"]
    assert report.ml_tests is not None
    assert report.ml_tests.target == "-m ml"
    assert [result.name for result in report.evaluation] == [
        "synthetic",
        "persons",
        "orgs",
        "synthetic --ml",
        "persons --ml",
        "orgs --ml",
    ]
    assert report.evaluation[0].changes == (
        verify.Change("en", "by_type", "EMAIL", "recall_exact", 0.5, 1.0),
    )
    assert [result.mode for result in report.probe] == ["rules", "ml"]
    assert report.probe[0].candidates[0].places[0].before == verify.Counts(8, 8, 0)
    assert report.ok


def test_without_ml_no_ml_command_runs(repo: Repo, tmp_path: Path) -> None:
    fake = FakeUv()
    report = _verify(repo, fake, tmp_path, ml=False)
    assert fake.matching("uv", "sync")[0].command == ("uv", "sync", "--locked")
    assert not [call for call in fake.calls if "HF_HUB_OFFLINE" in call.env]
    assert not fake.matching("--ml")
    assert report.ml_tests is None
    assert len(report.evaluation) == 3
    assert [result.mode for result in report.probe] == ["rules"]


def test_without_probe_candidates_the_probe_does_not_run(repo: Repo, tmp_path: Path) -> None:
    fake = FakeUv()
    report = _verify(repo, fake, tmp_path, probes=())
    assert not [call for call in fake.calls if any("leak_probe" in p for p in call.command)]
    assert report.probe == ()


def test_a_failed_property_fails_the_report(repo: Repo, tmp_path: Path) -> None:
    report = _verify(repo, FakeUv(failing="tests/test_a.py"), tmp_path)
    assert report.stress[0].failed == 1
    assert not report.ok


def test_a_measurement_whose_command_fails_is_a_problem_and_fails_the_report(
    repo: Repo, tmp_path: Path
) -> None:
    class EvalFails(FakeUv):
        def __call__(
            self, command: Sequence[str], cwd: Path, env: Mapping[str, str], timeout: float | None
        ) -> verify.Outcome:
            outcome = super().__call__(command, cwd, env, timeout)
            if "aliasgate.eval" in command and "PYTHONPATH" not in env:
                return verify.Outcome(outcome.command, outcome.env, 1, "", "boom\nlast line\n", 1)
            if any(part.endswith("leak_probe.py") for part in command) and "--ml" in command:
                return verify.Outcome(outcome.command, outcome.env, 0, "not json", "", 1)
            return outcome

    report = _verify(repo, EvalFails(), tmp_path)
    assert report.evaluation[0].problem == "head: exit code 1: last line"
    assert report.probe[1].problem is not None
    assert report.probe[1].problem.startswith("base: not JSON")
    assert not report.ok


# --- report and command line ----------------------------------------------------------------------


def test_the_report_gives_numbers_in_a_fixed_order(repo: Repo, tmp_path: Path) -> None:
    text = verify.render(_verify(repo, FakeUv(failing="tests/test_a.py"), tmp_path))
    lines = text.splitlines()
    assert lines[0] == f"verify: base {repo.base[:12]}, head {repo.head[:12]}, ML on"
    headings = [line for line in lines if line and not line.startswith(" ")]
    assert headings[1:] == [
        "Stress (20,000 examples), on head",
        "ML tests, on head",
        "Evaluation, base -> head",
        "Leak probe, base -> head",
        "Runs: FAILED",
    ]
    assert "    FAILED tests.test_x::test_fails: assert 10 < 10" in lines
    assert "      Failing test case: test_fails(" in lines
    assert "  synthetic: 1 number changed" in lines
    assert "    en by_type EMAIL recall_exact: 0.5 -> 1" in lines
    assert "  cand-one (rules)" in lines
    assert "    pasted text: leaked 8/8 -> 0/8, rejected 0 -> 0" in lines
    assert "    controls: leaked 0/2 -> 0/2, rejected 0 -> 0" in lines


def test_main_exits_2_when_a_revision_is_not_a_commit(
    repo: Repo, capsys: pytest.CaptureFixture[str]
) -> None:
    code = verify.main(["--base", "nope", "--head", repo.head, "--root", str(repo.root)])
    assert code == 2
    assert "verify: 'nope' is not a commit" in capsys.readouterr().err


def test_main_prints_the_report_writes_the_json_and_exits_0_or_1(
    repo: Repo, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out" / "verify.json"
    argv = ["--base", repo.base, "--head", repo.head, "--root", str(repo.root), "--json", str(out)]
    argv += ["--stress", "tests/test_a.py", "--probe", "cand-one", "--no-ml"]
    assert verify.main(argv, runner=FakeUv(), tmp=tmp_path) == 0
    assert "Runs: complete" in capsys.readouterr().out
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["runs_complete"] is True
    assert data["base"] == repo.base
    assert data["evaluation"][0]["changes"][0]["metric"] == "recall_exact"
    assert all({"command", "env", "code", "seconds"} <= set(c) for c in data["commands"])
    assert ["uv", "sync", "--locked"] in [c["command"] for c in data["commands"]]
    failing = verify.main(argv, runner=FakeUv(failing="tests/test_a.py"), tmp=tmp_path)
    assert failing == 1
    assert "Runs: FAILED" in capsys.readouterr().out


def test_the_tool_runs_from_the_command_line() -> None:
    tool = Path(__file__).parents[1] / "tools" / "verify.py"
    outcome = verify.run_command((sys.executable, str(tool), "--help"), tool.parent, {}, 60)
    assert outcome.code == 0
    assert "--stress" in outcome.stdout


def test_more_leaks_on_head_are_flagged_though_every_run_completed() -> None:
    probe = verify.ProbeResult(
        "rules", verify.compare_probes([_summary("cand", 0)], [_summary("cand", 8)]), None
    )
    report = verify.Report("a" * 40, "b" * 40, False, (), None, (), (probe,), ())
    lines = verify.render(report).splitlines()
    assert "    pasted text: leaked 0/8 -> 8/8, rejected 0 -> 0, more leaked on head" in lines
    assert "    tool result: leaked 0/8 -> 0/8, rejected 0 -> 0" in lines
    assert lines[-1] == "Runs: complete"


def test_a_change_in_any_other_report_section_is_reported() -> None:
    before = {"en": _language()}
    after = {"en": _language()}
    after["en"]["misses"] = [{"example_id": "e1", "start": 0, "end": 4}]
    [change] = verify.compare_reports(before, after)
    assert (change.language, change.metric, change.before) == ("en", "misses", "[]")


def test_a_report_of_an_unexpected_shape_is_a_problem(repo: Repo, tmp_path: Path) -> None:
    class Malformed(FakeUv):
        def __call__(
            self, command: Sequence[str], cwd: Path, env: Mapping[str, str], timeout: float | None
        ) -> verify.Outcome:
            outcome = super().__call__(command, cwd, env, timeout)
            if "aliasgate.eval" in command or any(p.endswith("leak_probe.py") for p in command):
                return verify.Outcome(outcome.command, outcome.env, 0, '[{"x": 1}]', "", 1)
            return outcome

    report = _verify(repo, Malformed(), tmp_path)
    assert report.evaluation[0].problem == "a report has an unexpected shape (AttributeError)"
    assert report.probe[0].problem == "a summary has an unexpected shape (KeyError)"
    assert not report.ok


def test_repeated_options_add_up(repo: Repo, tmp_path: Path) -> None:
    fake = FakeUv()
    argv = ["--base", repo.base, "--head", repo.head, "--root", str(repo.root), "--no-ml"]
    argv += ["--stress", "tests/a.py", "--stress", "tests/b.py", "--probe", "cand-1", "cand-2"]
    assert verify.main(argv, runner=fake, tmp=tmp_path) == 0
    assert [call.command[-1] for call in fake.matching("stress_plugin")] == [
        "tests/a.py",
        "tests/b.py",
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM and SIGHUP are POSIX")
@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGHUP], ids=["SIGTERM", "SIGHUP"])
def test_a_terminating_signal_still_runs_the_cleanup(tmp_path: Path, signum: int) -> None:
    marker, ready = tmp_path / "cleaned", tmp_path / "ready"
    script = (
        "import pathlib, time, verify\n"
        "with verify.exit_on_signals():\n"
        "    try:\n"
        f"        pathlib.Path({str(ready)!r}).touch()\n"
        "        time.sleep(30)\n"
        "    finally:\n"
        f"        pathlib.Path({str(marker)!r}).touch()\n"
    )
    tools = Path(__file__).parents[1] / "tools"
    env = {**os.environ, "PYTHONPATH": str(tools)}
    process = subprocess.Popen([sys.executable, "-c", script], env=env)  # noqa: S603
    deadline = time.monotonic() + 20
    while not ready.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    process.send_signal(signum)
    assert process.wait(timeout=20) == 128 + signum
    assert marker.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM and SIGHUP are POSIX")
def test_a_second_signal_during_the_cleanup_is_ignored(tmp_path: Path) -> None:
    marker, ready = tmp_path / "cleaned", tmp_path / "ready"
    script = (
        "import os, pathlib, signal, time, verify\n"
        "with verify.exit_on_signals():\n"
        "    try:\n"
        f"        pathlib.Path({str(ready)!r}).touch()\n"
        "        time.sleep(30)\n"
        "    finally:\n"
        "        os.kill(os.getpid(), signal.SIGTERM)\n"
        "        time.sleep(0.2)\n"
        f"        pathlib.Path({str(marker)!r}).touch()\n"
    )
    tools = Path(__file__).parents[1] / "tools"
    env = {**os.environ, "PYTHONPATH": str(tools)}
    process = subprocess.Popen([sys.executable, "-c", script], env=env)  # noqa: S603
    deadline = time.monotonic() + 20
    while not ready.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    process.send_signal(signal.SIGTERM)
    assert process.wait(timeout=20) == 128 + signal.SIGTERM
    assert marker.exists()


def test_main_runs_under_the_signal_handlers(
    repo: Repo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered: list[bool] = []
    real = verify.exit_on_signals

    @contextlib.contextmanager
    def watched() -> Iterator[None]:
        with real():
            entered.append(True)
            yield

    monkeypatch.setattr(verify, "exit_on_signals", watched)
    argv = ["--base", repo.base, "--head", repo.head, "--root", str(repo.root), "--no-ml"]
    assert verify.main(argv, runner=FakeUv(), tmp=tmp_path) == 0
    assert entered == [True]


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM and SIGHUP are POSIX")
def test_the_old_signal_handlers_come_back_after_the_block() -> None:
    before = signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGHUP)
    with verify.exit_on_signals():
        assert signal.getsignal(signal.SIGTERM) not in before
    assert (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGHUP)) == before
