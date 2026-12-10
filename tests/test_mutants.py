"""The mutation runner (tools/mutants.py), on a throwaway module and its tests in tmp_path."""

import io
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

import mutants

MODULE = """\
def add(a, b):
    return a + b


def is_positive(x):
    return x > 0
"""
TESTS = """\
from calc import add, is_positive


def test_add():
    assert add(2, 3) == 5


def test_is_positive():
    assert is_positive(1)
    assert not is_positive(-1)
"""
RUNNER = (sys.executable, "-m", "pytest")
KILLED = mutants.Mutant("minus", "calc.py", "a + b", "a - b")
SURVIVOR = mutants.Mutant("boundary", "calc.py", "x > 0", "x >= 0")
BROKEN = mutants.Mutant("syntax", "calc.py", "return a + b", "return a +")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "calc.py").write_text(MODULE, encoding="utf-8")
    (tmp_path / "test_calc.py").write_text(TESTS, encoding="utf-8")
    os.utime(tmp_path / "calc.py", ns=(1_000_000_000_000_000_000, 1_000_000_000_000_000_000))
    return tmp_path


def _state(path: Path) -> tuple[bytes, int]:
    return path.read_bytes(), path.stat().st_mtime_ns


# --- loading ------------------------------------------------------------------------------------


def test_a_toml_file_gives_tests_and_mutants(tmp_path: Path) -> None:
    path = tmp_path / "m.toml"
    path.write_text(
        'tests = ["test_calc.py"]\n\n[[mutant]]\nname = "minus"\nfile = "calc.py"\n'
        "old = '''a + b'''\nnew = 'a - b'\n",
        encoding="utf-8",
    )
    assert mutants.load(path) == mutants.Plan((KILLED,), ("test_calc.py",))


def test_a_python_file_gives_tests_and_mutants(tmp_path: Path) -> None:
    path = tmp_path / "m.py"
    path.write_text(
        'TESTS = ["test_calc.py"]\nMUTANTS = [("minus", "calc.py", "a + b", "a - b")]\n',
        encoding="utf-8",
    )
    assert mutants.load(path) == mutants.Plan((KILLED,), ("test_calc.py",))


@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        ("m.txt", "", "expected a .toml or .py file"),
        ("m.toml", "tests = [", "m.toml"),
        ("m.toml", "tests = [1]", "tests must be a list of strings"),
        ("m.toml", 'mutant = "x"', "the mutants must be a list"),
        ("m.toml", '[[mutant]]\nname = "a"\nfile = "b"\nold = "c"\nnew = 1', "must be strings"),
        ("m.toml", '[[mutant]]\nname = "a"\nfiles = "b"', "unknown fields ['files']"),
        ("m.py", 'MUTANTS = [("a", "b", "c")]', "expected (name, file, old, new)"),
    ],
)
def test_a_malformed_mutants_file_is_refused(
    tmp_path: Path, name: str, content: str, message: str
) -> None:
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    with pytest.raises(mutants.MutantsError) as raised:
        mutants.load(path)
    assert message in str(raised.value)


def test_a_missing_mutants_file_is_refused(tmp_path: Path) -> None:
    with pytest.raises(mutants.MutantsError, match=r"absent\.toml"):
        mutants.load(tmp_path / "absent.toml")


# --- checks before anything changes -------------------------------------------------------------


@pytest.mark.parametrize(
    ("bad", "message"),
    [
        (mutants.Mutant("none", "calc.py", "a * b", "a - b"), "occurs 0 times"),
        (mutants.Mutant("twice", "calc.py", "return", "yield"), "occurs 2 times"),
        (mutants.Mutant("same", "calc.py", "a + b", "a + b"), "old and new are the same"),
        (mutants.Mutant("gone", "absent.py", "a", "b"), "cannot read absent.py"),
        (mutants.Mutant("minus", "calc.py", "x > 0", "x < 0"), "duplicate mutant names: minus"),
    ],
)
def test_a_bad_mutant_stops_the_run_before_any_file_changes(
    root: Path, bad: mutants.Mutant, message: str
) -> None:
    before = _state(root / "calc.py")
    plan = mutants.Plan((KILLED, bad), ("test_calc.py",))
    with pytest.raises(mutants.MutantsError) as raised:
        mutants.run(plan, root, runner=RUNNER, out=io.StringIO())
    assert message in str(raised.value)
    assert _state(root / "calc.py") == before


def test_a_backup_left_by_an_earlier_run_stops_the_run(root: Path) -> None:
    (root / ("calc.py" + mutants.BACKUP_SUFFIX)).write_text(MODULE, encoding="utf-8")
    with pytest.raises(mutants.MutantsError, match=r"restore calc\.py from it"):
        mutants.check([KILLED], root)


def test_no_mutants_or_no_tests_stop_the_run(root: Path) -> None:
    with pytest.raises(mutants.MutantsError, match="no mutants"):
        mutants.check([], root)
    with pytest.raises(mutants.MutantsError, match="no tests to run"):
        mutants.run(mutants.Plan((KILLED,), ()), root, runner=RUNNER)


def test_tests_that_fail_on_the_unchanged_code_stop_the_run(root: Path) -> None:
    (root / "test_calc.py").write_text(TESTS.replace("== 5", "== 6"), encoding="utf-8")
    before = _state(root / "calc.py")
    with pytest.raises(mutants.MutantsError, match="do not pass on the unchanged code"):
        mutants.run(mutants.Plan((KILLED,), ("test_calc.py",)), root, runner=RUNNER)
    assert _state(root / "calc.py") == before


# --- applying mutants ---------------------------------------------------------------------------


def test_each_mutant_is_killed_or_survives_and_the_file_is_restored_exactly(root: Path) -> None:
    before = _state(root / "calc.py")
    out = io.StringIO()
    plan = mutants.Plan((KILLED, SURVIVOR, BROKEN), ("test_calc.py",))
    results = mutants.run(plan, root, runner=RUNNER, out=out)
    assert [(result.mutant.name, result.status) for result in results] == [
        ("minus", "KILLED"),
        ("boundary", "SURVIVED"),
        ("syntax", "KILLED"),
    ]
    assert [result.killed for result in results] == [True, False, True]
    assert "1 failed" in results[0].detail
    assert _state(root / "calc.py") == before
    assert not list(root.glob("*" + mutants.BACKUP_SUFFIX))
    assert not (root / "__pycache__").exists()
    lines = out.getvalue().splitlines()
    assert lines[0].startswith("baseline  passed")
    assert [line.split()[:2] for line in lines[1:]] == [
        ["KILLED", "minus"],
        ["SURVIVED", "boundary"],
        ["KILLED", "syntax"],
    ]


def _fake_tests(code: int | None, detail: str = "") -> object:
    def fake(command: object, root: Path, timeout: float | None) -> tuple[int | None, str]:
        return code, detail

    return fake


@pytest.mark.parametrize(
    ("code", "status", "killed"),
    [(None, "TIMEOUT", True), (1, "KILLED", True), (2, "KILLED", True), (0, "SURVIVED", False)]
    + [(code, "ERROR", False) for code in (3, 4, 5)],
)
def test_the_pytest_exit_code_decides_the_status(
    root: Path, monkeypatch: pytest.MonkeyPatch, code: int | None, status: str, killed: bool
) -> None:
    monkeypatch.setattr(mutants, "run_tests", _fake_tests(code, "x"))
    result = mutants.apply(KILLED, root, RUNNER, None)
    assert (result.status, result.killed) == (status, killed)


def test_the_tests_see_the_mutant_and_only_it(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = []

    def fake(command: object, cwd: Path, timeout: float | None) -> tuple[int, str]:
        seen.append((cwd / "calc.py").read_text(encoding="utf-8"))
        return 1, ""

    monkeypatch.setattr(mutants, "run_tests", fake)
    mutants.apply(KILLED, root, RUNNER, None)
    assert seen == [MODULE.replace("a + b", "a - b")]
    assert (root / "calc.py").read_text(encoding="utf-8") == MODULE


def test_the_file_is_restored_when_the_test_run_is_interrupted(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupt(command: object, cwd: Path, timeout: float | None) -> tuple[int, str]:
        raise KeyboardInterrupt

    before = _state(root / "calc.py")
    monkeypatch.setattr(mutants, "run_tests", interrupt)
    with pytest.raises(KeyboardInterrupt):
        mutants.apply(KILLED, root, RUNNER, None)
    assert _state(root / "calc.py") == before
    assert not list(root.glob("*" + mutants.BACKUP_SUFFIX))


def test_a_restore_that_does_not_match_stops_and_keeps_the_backup(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def corrupt(command: object, cwd: Path, timeout: float | None) -> tuple[int, str]:
        (cwd / ("calc.py" + mutants.BACKUP_SUFFIX)).write_text("damaged", encoding="utf-8")
        return 1, ""

    monkeypatch.setattr(mutants, "run_tests", corrupt)
    with pytest.raises(mutants.RestoreError, match=r"calc\.py differs from its backup"):
        mutants.apply(KILLED, root, RUNNER, None)
    assert (root / ("calc.py" + mutants.BACKUP_SUFFIX)).exists()


def test_an_anchor_that_changed_during_the_run_is_refused(root: Path) -> None:
    (root / "calc.py").write_text(MODULE + "# a + b\n", encoding="utf-8")
    with pytest.raises(mutants.MutantsError, match="no longer occurs exactly once"):
        mutants.apply(KILLED, root, RUNNER, None)


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX")
def test_a_test_run_that_takes_too_long_times_out(tmp_path: Path) -> None:
    command = (sys.executable, "-c", "import time; time.sleep(30)")
    assert mutants.run_tests(command, tmp_path, 0.5) == (None, "timed out after 0.5 s")


# Started with: stubborn ("1" ignores SIGTERM). Sleeps.
_GRANDCHILD = """
import signal, sys, time
if sys.argv[1] == "1":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
time.sleep(60)
"""
# Started with: stubborn, the file to write the grandchild's pid to, the grandchild's source.
_CHILD = """
import os, signal, subprocess, sys, time
stubborn, pid_file, grandchild = sys.argv[1:4]
if stubborn == "1":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
process = subprocess.Popen([sys.executable, "-c", grandchild, stubborn])
with open(pid_file + ".tmp", "w") as out:
    out.write(str(process.pid))
os.replace(pid_file + ".tmp", pid_file)
time.sleep(60)
"""


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX")
@pytest.mark.parametrize("stubborn", [False, True], ids=["obeys-sigterm", "ignores-sigterm"])
def test_a_test_run_that_times_out_leaves_no_process_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stubborn: bool
) -> None:
    monkeypatch.setattr(mutants, "KILL_GRACE", 0.2)
    pid_file = tmp_path / "grandchild.pid"
    flag = "1" if stubborn else "0"
    command = (sys.executable, "-c", _CHILD, flag, str(pid_file), _GRANDCHILD)
    assert mutants.run_tests(command, tmp_path, 1.0) == (None, "timed out after 1.0 s")
    assert _gone(int(pid_file.read_text(encoding="utf-8")))


def _gone(pid: int) -> bool:
    deadline = time.monotonic() + 5
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    if _alive(pid):
        os.kill(pid, signal.SIGKILL)
        return False
    return True


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX")
def test_an_interrupted_test_run_leaves_no_process_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mutants, "KILL_GRACE", 0.2)
    pid_file = tmp_path / "grandchild.pid"
    communicate = subprocess.Popen.communicate

    def interrupted(process: subprocess.Popen[str], timeout: float | None = None) -> object:
        if timeout is None:
            deadline = time.monotonic() + 10
            while not pid_file.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            raise KeyboardInterrupt
        return communicate(process, timeout=timeout)

    monkeypatch.setattr(subprocess.Popen, "communicate", interrupted)
    command = (sys.executable, "-c", _CHILD, "0", str(pid_file), _GRANDCHILD)
    with pytest.raises(KeyboardInterrupt):
        mutants.run_tests(command, tmp_path, None)
    assert _gone(int(pid_file.read_text(encoding="utf-8")))


def test_a_test_run_reports_its_exit_code_and_last_line(tmp_path: Path) -> None:
    command = (sys.executable, "-c", "print('first'); print('last\\n'); raise SystemExit(4)")
    assert mutants.run_tests(command, tmp_path, None) == (4, "last")
    errors = (sys.executable, "-c", "import sys; sys.stderr.write('only on stderr')")
    assert mutants.run_tests(errors, tmp_path, None) == (0, "only on stderr")
    assert mutants.run_tests((sys.executable, "-c", "pass"), tmp_path, None) == (0, "")


def test_test_runs_write_no_bytecode(tmp_path: Path) -> None:
    command = (sys.executable, "-c", "import sys; print(sys.dont_write_bytecode)")
    assert mutants.run_tests(command, tmp_path, None) == (0, "True")


# --- the command line ---------------------------------------------------------------------------


def _toml(root: Path, *items: mutants.Mutant) -> Path:
    path = root / "mutants.toml"
    tables = [
        f'[[mutant]]\nname = "{m.name}"\nfile = "{m.file}"\nold = "{m.old}"\nnew = "{m.new}"\n'
        for m in items
    ]
    path.write_text('tests = ["test_calc.py"]\n\n' + "\n".join(tables), encoding="utf-8")
    return path


def _main(root: Path, *args: str) -> int:
    return mutants.main([*args, "--root", str(root), "--runner", f"{sys.executable} -m pytest"])


def test_main_exits_0_when_every_mutant_is_killed_and_1_when_one_survives(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _toml(root, KILLED, SURVIVOR)
    assert _main(root, str(path), "--only", "minus") == 0
    assert capsys.readouterr().out.splitlines()[-1] == "1 of 1 mutants killed"
    assert _main(root, str(path), "--pytest-arg=-k", "--pytest-arg=add") == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines[-2:] == ["1 of 2 mutants killed", "not killed: boundary"]


def test_main_runs_the_tests_given_on_the_command_line(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (root / "test_other.py").write_text(
        "from calc import is_positive\n\n\ndef test_zero():\n    assert not is_positive(0)\n",
        encoding="utf-8",
    )
    path = _toml(root, SURVIVOR)
    assert _main(root, str(path), "--tests", "test_calc.py", "test_other.py") == 0
    assert "KILLED" in capsys.readouterr().out


def test_main_exits_2_when_nothing_can_run(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = _toml(root, KILLED)
    assert _main(root, str(path), "--only", "nonexistent") == 2
    assert "unknown mutants: nonexistent" in capsys.readouterr().err
    bad = _toml(root, mutants.Mutant("none", "calc.py", "a * b", "a - b"))
    assert _main(root, str(bad)) == 2
    assert "occurs 0 times" in capsys.readouterr().err


def test_main_exits_3_when_a_file_cannot_be_restored(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(mutant: mutants.Mutant, *args: object) -> mutants.Result:
        raise mutants.RestoreError("calc.py differs from its backup")

    monkeypatch.setattr(mutants, "apply", fail)
    assert _main(root, str(_toml(root, KILLED))) == 3
    assert "STOPPED, calc.py differs" in capsys.readouterr().err
