"""Run mutation checks: apply one mutant at a time, run the given tests, restore the file.

Usage: uv run python tools/mutants.py MUTANTS_FILE [--tests PATH ...] [--pytest-arg ARG ...]
       [--only NAME ...] [--timeout SECONDS] [--root DIR] [--runner COMMAND]

MUTANTS_FILE is TOML (`tests = [...]` and one `[[mutant]]` table per mutant with `name`, `file`,
`old`, `new`) or Python (`TESTS = [...]` and `MUTANTS = [(name, file, old, new), ...]`). `old`
must occur exactly once in `file` as it is now, after `ruff format`. Every anchor is checked and
the tests must pass on the unchanged code before the first mutant is applied.

For each mutant the file is copied to `<file>.mutants-backup`, mutated, the tests run with `-x`
(default runner `uv run --no-sync pytest`, without writing bytecode), and the file is restored
from the backup in a `finally` block with its old modification time, then compared byte for
byte with what it held before. A failed restore stops the run (exit 3) and keeps the backup.

A mutant is KILLED when a test fails (or the tests time out), SURVIVED when they all pass. Exit
0 when every mutant is killed, 1 when one survives or its run errs, 2 when nothing could run.
While it runs, start nothing else that imports the mutated files.
"""

import argparse
import contextlib
import dataclasses
import os
import runpy
import shlex
import signal
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

BACKUP_SUFFIX = ".mutants-backup"
DEFAULT_RUNNER = ("uv", "run", "--no-sync", "pytest")
# Seconds a timed-out run gets to exit after SIGTERM before its process group gets SIGKILL.
KILL_GRACE = 5.0
# pytest exit codes: 1 tests failed, 2 interrupted (a collection error counts).
_FAILED = frozenset({1, 2})


class MutantsError(Exception):
    """The mutants cannot run; no file has been changed."""


class RestoreError(Exception):
    """A mutated file was not restored byte for byte; its backup is kept."""


@dataclass(frozen=True, slots=True)
class Mutant:
    """Replace the one occurrence of `old` in `file` (relative to the root) with `new`."""

    name: str
    file: str
    old: str
    new: str


@dataclass(frozen=True, slots=True)
class Plan:
    """The mutants of a file and the tests that should kill each of them."""

    mutants: tuple[Mutant, ...]
    tests: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Result:
    """What the tests did with one mutant: KILLED, TIMEOUT (killed), SURVIVED or ERROR."""

    mutant: Mutant
    status: str
    detail: str

    @property
    def killed(self) -> bool:
        """A test noticed the mutant."""
        return self.status in ("KILLED", "TIMEOUT")


def _strings(value: object, what: str) -> tuple[str, ...]:
    if not isinstance(value, list | tuple) or not all(isinstance(item, str) for item in value):
        raise MutantsError(f"{what} must be a list of strings")
    return tuple(value)


def _mutant(entry: object, position: int) -> Mutant:
    if isinstance(entry, dict):
        fields = [entry.get(field.name) for field in dataclasses.fields(Mutant)]
        extra = set(entry) - {field.name for field in dataclasses.fields(Mutant)}
        if extra:
            raise MutantsError(f"mutant {position}: unknown fields {sorted(extra)}")
    elif isinstance(entry, list | tuple) and len(entry) == 4:
        fields = list(entry)
    else:
        raise MutantsError(f"mutant {position}: expected (name, file, old, new)")
    strings = [field for field in fields if isinstance(field, str)]
    if len(strings) != len(fields):
        raise MutantsError(f"mutant {position}: name, file, old and new must be strings")
    return Mutant(*strings)


def load(path: Path) -> Plan:
    """Read a TOML or Python mutants file."""
    try:
        if path.suffix == ".toml":
            data = tomllib.loads(path.read_text(encoding="utf-8"))
            entries, tests = data.get("mutant", []), data.get("tests", [])
        elif path.suffix == ".py":
            data = runpy.run_path(str(path))
            entries, tests = data.get("MUTANTS", []), data.get("TESTS", [])
        else:
            raise MutantsError(f"{path}: expected a .toml or .py file")
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise MutantsError(f"{path}: {exc}") from exc
    if not isinstance(entries, list | tuple):
        raise MutantsError(f"{path}: the mutants must be a list")
    mutants = tuple(_mutant(entry, position) for position, entry in enumerate(entries, 1))
    return Plan(mutants, _strings(tests, "tests"))


def check(mutants: Sequence[Mutant], root: Path) -> None:
    """Refuse to start unless every mutant has a unique name, changes its file, and has an
    anchor found exactly once, and no backup of an earlier run is left."""
    if not mutants:
        raise MutantsError("no mutants")
    names = [mutant.name for mutant in mutants]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise MutantsError(f"duplicate mutant names: {', '.join(duplicates)}")
    for mutant in mutants:
        path = root / mutant.file
        if mutant.old == mutant.new:
            raise MutantsError(f"{mutant.name}: old and new are the same")
        backup = path.with_name(path.name + BACKUP_SUFFIX)
        if backup.exists():
            raise MutantsError(f"{backup} exists: restore {mutant.file} from it, then delete it")
        try:
            found = path.read_text(encoding="utf-8").count(mutant.old)
        except OSError as exc:
            raise MutantsError(f"{mutant.name}: cannot read {mutant.file}: {exc}") from exc
        if found != 1:
            raise MutantsError(f"{mutant.name}: the anchor occurs {found} times in {mutant.file}")


def _last_line(*outputs: str) -> str:
    """The last non-blank line of the first output that has one."""
    for output in outputs:
        lines = [line.strip() for line in output.splitlines() if line.strip()]
        if lines:
            return lines[-1]
    return ""


def _signal_group(pgid: int, signum: signal.Signals) -> None:
    # macOS answers EPERM, not ESRCH, when only zombies are left in the group.
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pgid, signum)


def _stop(process: subprocess.Popen[str]) -> None:
    """Leave no process of the run behind: SIGTERM its whole process group, give it
    `KILL_GRACE` seconds, then SIGKILL whatever is left of the group."""
    _signal_group(process.pid, signal.SIGTERM)
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.communicate(timeout=KILL_GRACE)
    _signal_group(process.pid, signal.SIGKILL)
    try:
        process.communicate(timeout=KILL_GRACE)
    except subprocess.TimeoutExpired:  # a process outside the group still holds the pipes
        process.wait()


def run_tests(command: Sequence[str], root: Path, timeout: float | None) -> tuple[int | None, str]:
    """Run the tests in their own process group; return the exit code (None on a timeout, after
    stopping every process of the run) and the last line of output (pytest's summary)."""
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    process = subprocess.Popen(  # noqa: S603 - the maintainer's own command line
        list(command),
        cwd=root,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _stop(process)
        return None, f"timed out after {timeout} s"
    except BaseException:
        _stop(process)
        raise
    return process.returncode, _last_line(stdout, stderr)


def apply(mutant: Mutant, root: Path, command: Sequence[str], timeout: float | None) -> Result:
    """Apply one mutant, run the tests, and restore the file byte for byte, whatever happens."""
    path = root / mutant.file
    original = path.read_bytes()
    stat = path.stat()
    text = original.decode("utf-8")
    if text.count(mutant.old) != 1:
        raise MutantsError(f"{mutant.name}: the anchor no longer occurs exactly once")
    backup = path.with_name(path.name + BACKUP_SUFFIX)
    backup.write_bytes(original)
    try:
        path.write_bytes(text.replace(mutant.old, mutant.new, 1).encode("utf-8"))
        code, detail = run_tests(command, root, timeout)
    finally:
        path.write_bytes(backup.read_bytes())
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        if path.read_bytes() != original:
            raise RestoreError(f"{mutant.file} differs from its backup {backup.name}")
        backup.unlink()
    if code is None:
        return Result(mutant, "TIMEOUT", detail)
    if code == 0:
        return Result(mutant, "SURVIVED", detail)
    if code in _FAILED:
        return Result(mutant, "KILLED", detail)
    return Result(mutant, "ERROR", f"pytest exit code {code}: {detail}")


def run(
    plan: Plan,
    root: Path,
    *,
    runner: Sequence[str] = DEFAULT_RUNNER,
    pytest_args: Sequence[str] = (),
    timeout: float | None = None,
    out: TextIO | None = None,
) -> list[Result]:
    """Check the plan, run the tests on the unchanged code, then every mutant in turn; print a
    line per run to `out` (default: standard output)."""
    out = out or sys.stdout
    if not plan.tests:
        raise MutantsError("no tests to run")
    check(plan.mutants, root)
    command = [*runner, "-x", "-q", "-p", "no:cacheprovider", *pytest_args, *plan.tests]
    code, detail = run_tests(command, root, timeout)
    if code != 0:
        raise MutantsError(f"the tests do not pass on the unchanged code: {detail}")
    print(f"baseline  passed    {detail}", file=out, flush=True)
    width = max(len(mutant.name) for mutant in plan.mutants)
    results = []
    for mutant in plan.mutants:
        result = apply(mutant, root, command, timeout)
        results.append(result)
        line = f"{result.status:<9} {mutant.name:<{width}}  {mutant.file}  {result.detail}"
        print(line, file=out, flush=True)
    return results


def main(argv: list[str] | None = None) -> int:
    """Run the command line; see the module docstring for the exit codes."""
    parser = argparse.ArgumentParser(prog="mutants", description=__doc__.splitlines()[0])
    parser.add_argument("mutants", type=Path, help="a .toml or .py mutants file")
    parser.add_argument("--tests", nargs="+", default=None, help="pytest paths (override)")
    parser.add_argument(
        "--pytest-arg", action="append", default=[], help="an extra pytest argument (repeatable)"
    )
    parser.add_argument("--only", nargs="+", default=None, help="run only these mutants")
    parser.add_argument("--timeout", type=float, default=None, help="seconds per test run")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="the repository root")
    parser.add_argument(
        "--runner", default=shlex.join(DEFAULT_RUNNER), help="the pytest command line"
    )
    args = parser.parse_args(argv)
    try:
        plan = load(args.mutants)
        if args.tests:
            plan = Plan(plan.mutants, tuple(args.tests))
        if args.only:
            unknown = set(args.only) - {mutant.name for mutant in plan.mutants}
            if unknown:
                raise MutantsError(f"unknown mutants: {', '.join(sorted(unknown))}")
            plan = Plan(tuple(m for m in plan.mutants if m.name in args.only), plan.tests)
        results = run(
            plan,
            args.root,
            runner=shlex.split(args.runner),
            pytest_args=args.pytest_arg,
            timeout=args.timeout,
        )
    except MutantsError as exc:
        print(f"mutants: {exc}", file=sys.stderr)
        return 2
    except RestoreError as exc:
        print(f"mutants: STOPPED, {exc}", file=sys.stderr)
        return 3
    failed = [result.mutant.name for result in results if not result.killed]
    print(f"{len(results) - len(failed)} of {len(results)} mutants killed")
    if failed:
        print(f"not killed: {', '.join(failed)}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
