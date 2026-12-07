"""Prepare a release: set the new version in every file that names it and date the changelog.

Usage: uv run python tools/prepare_release.py X.Y.Z --summary-file PATH [--date YYYY-MM-DD]

The summary file holds the paragraph that opens the changelog section of the release. Nothing is
written unless every file holds the text the release expects, so a refused run leaves the tree
as it was. Tagging and publishing stay manual (.github/workflows/release.yml).
"""

import argparse
import datetime
import re
import sys
import textwrap
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Width of the changelog's prose.
WIDTH = 96


class ReleaseError(Exception):
    """A file does not hold the text a release expects; nothing has been written."""


@dataclass(frozen=True, slots=True)
class _Rule:
    """A regular expression around the old version; ``exact`` None means at least one match."""

    pattern: str
    exact: int | None


_ASSERTED = _Rule(r'^    assert aliasgate\.__version__ == "{old}"$', 1)
# `:X.Y.Z`, `aliasgate:X.Y.Z`, `:X.Y.Z-ml` and `# or X.Y.Z-ml`: the image tags of the docs.
_IMAGE_TAG = _Rule(r"(?<=:){old}(?![\w.])|(?<=or ){old}(?=-ml)", None)
_RULES: dict[str, tuple[_Rule, ...]] = {
    "pyproject.toml": (_Rule(r'^version = "{old}"$', 1),),
    "src/aliasgate/__init__.py": (_Rule(r'^__version__ = "{old}"$', 1),),
    "uv.lock": (_Rule(r'^name = "aliasgate"\nversion = "{old}"$', 1),),
    "README.md": (_Rule(r"\*\*Status: [a-z]+ \({old}\)\.\*\*", 1),),
    "docs/usage.md": (_IMAGE_TAG,),
    "docs/deployment.md": (_IMAGE_TAG,),
    "examples/docker-compose.yaml": (_IMAGE_TAG,),
    "tests/test_cli.py": (_Rule(r"^def test_package_version_is_{old_}_", 1), _ASSERTED),
    "tests/test_smoke.py": (_ASSERTED,),
}
CHANGELOG = "CHANGELOG.md"
FILES: tuple[str, ...] = (*_RULES, CHANGELOG)

_PROJECT_VERSION = re.compile(r'^version = "(\d+\.\d+\.\d+)"$', re.MULTILINE)
_X_Y_Z = re.compile(r"\d+\.\d+\.\d+")
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_UNRELEASED = "## [Unreleased]\n\n"
# The next version heading or the link definitions at the end of the changelog.
_SECTION_END = re.compile(r"^(?:## \[|\[[^\]]*\]: )", re.MULTILINE)


def read_version(pyproject: str) -> str:
    """Return the project version that pyproject.toml declares."""
    match = _PROJECT_VERSION.search(pyproject)
    if match is None:
        raise ReleaseError('pyproject.toml: no line version = "X.Y.Z"')
    return match.group(1)


def check_versions(old: str, new: str) -> None:
    """Refuse a new version that is not X.Y.Z or not greater than the old one."""
    if _X_Y_Z.fullmatch(new) is None:
        raise ReleaseError(f"the new version {new!r} is not of the form X.Y.Z")
    if tuple(map(int, new.split("."))) <= tuple(map(int, old.split("."))):
        raise ReleaseError(f"the new version {new} is not greater than the current version {old}")


def bump_file(name: str, text: str, old: str, new: str) -> str:
    """Return the text of a release file with each expected mention of ``old`` set to ``new``."""
    old_, new_ = old.replace(".", "_"), new.replace(".", "_")
    for rule in _RULES[name]:
        pattern = rule.pattern.replace("{old}", re.escape(old)).replace("{old_}", re.escape(old_))
        text, count = re.subn(
            pattern,
            lambda match: match.group(0).replace(old, new).replace(old_, new_),
            text,
            flags=re.MULTILINE,
        )
        if count == 0 or (rule.exact is not None and count != rule.exact):
            expected = "at least 1" if rule.exact is None else str(rule.exact)
            raise ReleaseError(
                f"{name}: {count} mentions of {old} where {expected} expected ({rule.pattern})"
            )
    return text


def bump_changelog(text: str, old: str, new: str, date: str, summary: str) -> str:
    """Return the changelog with the Unreleased entries under a dated section for ``new``."""
    if _ISO_DATE.fullmatch(date) is None:
        raise ReleaseError(f"the date {date!r} is not of the form YYYY-MM-DD")
    try:
        datetime.date.fromisoformat(date)
    except ValueError:
        raise ReleaseError(f"the date {date!r} does not exist") from None
    paragraph = " ".join(summary.split())
    if not paragraph:
        raise ReleaseError("the summary is empty")
    if f"\n## [{new}]" in text:
        raise ReleaseError(f"{CHANGELOG}: a section for {new} exists already")
    if text.count(_UNRELEASED) != 1:
        raise ReleaseError(f"{CHANGELOG}: no single '## [Unreleased]' heading")
    head, _, rest = text.partition(_UNRELEASED)
    if "### " not in _SECTION_END.split(rest, maxsplit=1)[0]:
        raise ReleaseError(f"{CHANGELOG}: the Unreleased section has no entries")
    link = re.compile(
        r"^\[Unreleased\]: (\S+)/compare/v" + re.escape(old) + r"\.\.\.HEAD$", re.MULTILINE
    )
    bases = link.findall(text)
    if len(bases) != 1:
        raise ReleaseError(f"{CHANGELOG}: no single [Unreleased] link from v{old} to HEAD")
    base = bases[0]
    section = f"## [{new}] - {date}\n\n{textwrap.fill(paragraph, WIDTH)}\n\n"
    links = f"[Unreleased]: {base}/compare/v{new}...HEAD\n[{new}]: {base}/compare/v{old}...v{new}"
    return link.sub(lambda _: links, head + _UNRELEASED + section + rest, count=1)


def prepare(root: Path, new: str, date: str, summary: str) -> list[str]:
    """Write the release ``new`` into the files under ``root``, or nothing if any file refuses."""
    texts = {name: (root / name).read_text(encoding="utf-8") for name in FILES}
    old = read_version(texts["pyproject.toml"])
    check_versions(old, new)
    bumped = {name: bump_file(name, texts[name], old, new) for name in _RULES}
    bumped[CHANGELOG] = bump_changelog(texts[CHANGELOG], old, new, date, summary)
    for name, text in bumped.items():
        (root / name).write_text(text, encoding="utf-8")
    return list(bumped)


def main(argv: list[str] | None = None) -> int:
    """Run the command line; exit 0 when the files were written, 1 when they were refused."""
    parser = argparse.ArgumentParser(prog="prepare_release", description=__doc__.splitlines()[0])
    parser.add_argument("version", help="the new version, X.Y.Z")
    parser.add_argument(
        "--summary-file",
        type=Path,
        required=True,
        help="a file holding the paragraph that opens the changelog section",
    )
    parser.add_argument(
        "--date",
        default=datetime.date.today().isoformat(),
        help="the release date, YYYY-MM-DD (default: today)",
    )
    parser.add_argument(
        "--root", type=Path, default=ROOT, help="the repository (default: this one)"
    )
    args = parser.parse_args(argv)
    summary_file: Path = args.summary_file
    root: Path = args.root
    try:
        changed = prepare(root, args.version, args.date, summary_file.read_text(encoding="utf-8"))
    except OSError as exc:
        print(f"prepare_release: cannot read {exc.filename}: {exc.strerror}", file=sys.stderr)
        return 1
    except ReleaseError as exc:
        print(f"prepare_release: {exc}", file=sys.stderr)
        return 1
    for name in changed:
        print(name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
