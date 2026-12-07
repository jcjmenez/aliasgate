import shutil
from pathlib import Path

import pytest

import prepare_release as release

ROOT = Path(__file__).parents[1]
# Files whose remaining mentions of the version are all image tags.
IMAGE_DOCS = ("docs/usage.md", "docs/deployment.md", "examples/docker-compose.yaml")
SUMMARY = (
    "Values written the way a synthetic example writes them. A card written with other "
    "digits, and a value written with `+` for its spaces in a URL query, is found, replaced "
    "whole and restored as written."
)
CHANGELOG = """\
# Changelog

Intro.

## [Unreleased]

### Fixed

- A synthetic value was forwarded.

## [1.4.0] - 2026-01-02

### Added

- Something older.

[Unreleased]: https://example.org/acme/gateway/compare/v1.4.0...HEAD
[1.4.0]: https://example.org/acme/gateway/compare/v1.3.0...v1.4.0
"""


def _next_minor(version: str) -> str:
    major, minor, _ = version.split(".")
    return f"{major}.{int(minor) + 1}.0"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A copy of the files a release changes, with one Unreleased entry whatever main holds."""
    for name in release.FILES:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    changelog = tmp_path / "CHANGELOG.md"
    text = changelog.read_text(encoding="utf-8")
    entry = "## [Unreleased]\n\n### Fixed\n\n- A synthetic value was forwarded.\n\n"
    changelog.write_text(text.replace("## [Unreleased]\n\n", entry, 1), encoding="utf-8")
    return tmp_path


def _texts(root: Path) -> dict[str, str]:
    return {name: (root / name).read_text(encoding="utf-8") for name in release.FILES}


def test_a_release_changes_only_the_version_in_every_file_but_the_changelog(repo: Path) -> None:
    before = _texts(repo)
    old = release.read_version(before["pyproject.toml"])
    new = _next_minor(old)

    changed = release.prepare(repo, new, "2026-12-07", SUMMARY)

    after = _texts(repo)
    assert sorted(changed) == sorted(release.FILES)
    assert release.read_version(after["pyproject.toml"]) == new
    for name in release.FILES:
        if name == "CHANGELOG.md":
            continue
        old_lines = before[name].splitlines()
        new_lines = after[name].splitlines()
        assert len(old_lines) == len(new_lines), name
        differing = [(a, b) for a, b in zip(old_lines, new_lines, strict=True) if a != b]
        assert differing, name
        for old_line, new_line in differing:
            expected = old_line.replace(old, new).replace(
                old.replace(".", "_"), new.replace(".", "_")
            )
            assert new_line == expected, name


def test_a_release_leaves_no_image_tag_of_the_previous_version(repo: Path) -> None:
    old = release.read_version((repo / "pyproject.toml").read_text(encoding="utf-8"))

    release.prepare(repo, _next_minor(old), "2026-12-07", SUMMARY)

    for name in IMAGE_DOCS:
        assert old not in (repo / name).read_text(encoding="utf-8"), name


def test_a_release_changes_only_the_aliasgate_entry_of_the_lock_file(repo: Path) -> None:
    before = (repo / "uv.lock").read_text(encoding="utf-8").splitlines()
    old = release.read_version((repo / "pyproject.toml").read_text(encoding="utf-8"))

    release.prepare(repo, _next_minor(old), "2026-12-07", SUMMARY)

    after = (repo / "uv.lock").read_text(encoding="utf-8").splitlines()
    differing = [i for i, (a, b) in enumerate(zip(before, after, strict=True)) if a != b]
    assert len(differing) == 1
    assert before[differing[0] - 1] == 'name = "aliasgate"'


def test_the_changelog_gets_a_dated_section_with_the_summary_above_the_unreleased_entries() -> None:
    text = release.bump_changelog(CHANGELOG, "1.4.0", "1.5.0", "2026-12-07", SUMMARY)

    head, _, rest = text.partition("## [Unreleased]\n\n## [1.5.0] - 2026-12-07\n\n")
    assert head == "# Changelog\n\nIntro.\n\n"
    summary, _, entries = rest.partition("\n\n### Fixed\n\n- A synthetic value was forwarded.")
    assert " ".join(summary.split()) == SUMMARY
    assert entries.startswith("\n\n## [1.4.0] - 2026-01-02\n")


def test_the_changelog_links_compare_the_new_tag_with_the_previous_one() -> None:
    text = release.bump_changelog(CHANGELOG, "1.4.0", "1.5.0", "2026-12-07", SUMMARY)

    assert text.endswith(
        "[Unreleased]: https://example.org/acme/gateway/compare/v1.5.0...HEAD\n"
        "[1.5.0]: https://example.org/acme/gateway/compare/v1.4.0...v1.5.0\n"
        "[1.4.0]: https://example.org/acme/gateway/compare/v1.3.0...v1.4.0\n"
    )


def test_the_summary_is_wrapped_to_the_width_of_the_changelog() -> None:
    text = release.bump_changelog(CHANGELOG, "1.4.0", "1.5.0", "2026-12-07", SUMMARY * 3)

    assert max(len(line) for line in text.splitlines()) <= release.WIDTH


def test_an_empty_unreleased_section_is_refused() -> None:
    empty = CHANGELOG.replace("### Fixed\n\n- A synthetic value was forwarded.\n\n", "")

    with pytest.raises(release.ReleaseError, match="Unreleased"):
        release.bump_changelog(empty, "1.4.0", "1.5.0", "2026-12-07", SUMMARY)


def test_a_changelog_whose_links_do_not_name_the_current_version_is_refused() -> None:
    with pytest.raises(release.ReleaseError, match=r"CHANGELOG\.md"):
        release.bump_changelog(CHANGELOG, "1.3.0", "1.5.0", "2026-12-07", SUMMARY)


@pytest.mark.parametrize("new", ["1.4.0", "1.3.9", "0.9.0", "1.5", "v1.5.0", "1.5.0-rc1"])
def test_a_version_that_is_not_a_greater_x_y_z_is_refused(new: str) -> None:
    with pytest.raises(release.ReleaseError, match="version"):
        release.check_versions("1.4.0", new)


def test_a_version_compares_by_number_not_by_text() -> None:
    release.check_versions("0.9.0", "0.10.0")


def test_a_date_that_is_not_an_iso_date_is_refused(repo: Path) -> None:
    old = release.read_version((repo / "pyproject.toml").read_text(encoding="utf-8"))

    with pytest.raises(release.ReleaseError, match="date"):
        release.prepare(repo, _next_minor(old), "07/12/2026", SUMMARY)


def test_an_empty_summary_is_refused(repo: Path) -> None:
    old = release.read_version((repo / "pyproject.toml").read_text(encoding="utf-8"))

    with pytest.raises(release.ReleaseError, match="summary"):
        release.prepare(repo, _next_minor(old), "2026-12-07", " \n ")


def test_a_file_with_more_mentions_than_expected_is_refused(repo: Path) -> None:
    smoke = repo / "tests" / "test_smoke.py"
    lines = smoke.read_text(encoding="utf-8").splitlines(keepends=True)
    smoke.write_text("".join([*lines, lines[-1]]), encoding="utf-8")
    old = release.read_version((repo / "pyproject.toml").read_text(encoding="utf-8"))

    with pytest.raises(release.ReleaseError, match=r"tests/test_smoke\.py: 2 mentions"):
        release.prepare(repo, _next_minor(old), "2026-12-07", SUMMARY)


def test_nothing_is_written_when_the_changelog_is_refused(repo: Path) -> None:
    changelog = repo / "CHANGELOG.md"
    text = changelog.read_text(encoding="utf-8")
    head, _, rest = text.partition("## [Unreleased]\n\n")
    changelog.write_text(head + "## [Unreleased]\n\n" + rest[rest.index("## [") :], "utf-8")
    before = _texts(repo)
    old = release.read_version(before["pyproject.toml"])

    with pytest.raises(release.ReleaseError, match="Unreleased"):
        release.prepare(repo, _next_minor(old), "2026-12-07", SUMMARY)

    assert _texts(repo) == before


def test_nothing_is_written_when_one_file_does_not_hold_the_expected_text(repo: Path) -> None:
    smoke = repo / "tests" / "test_smoke.py"
    smoke.write_text("def test_nothing() -> None:\n    pass\n", encoding="utf-8")
    before = _texts(repo)
    old = release.read_version(before["pyproject.toml"])

    with pytest.raises(release.ReleaseError, match=r"tests/test_smoke\.py"):
        release.prepare(repo, _next_minor(old), "2026-12-07", SUMMARY)

    assert _texts(repo) == before


def test_the_command_prints_the_changed_files_and_exits_0(
    repo: Path, tmp_path_factory: pytest.TempPathFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    summary = tmp_path_factory.mktemp("summary") / "summary.md"
    summary.write_text(SUMMARY + "\n", encoding="utf-8")
    old = release.read_version((repo / "pyproject.toml").read_text(encoding="utf-8"))
    argv = [_next_minor(old), "--summary-file", str(summary), "--date", "2026-12-07"]

    code = release.main([*argv, "--root", str(repo)])

    out, err = capsys.readouterr()
    assert code == 0
    assert sorted(out.split()) == sorted(release.FILES)
    assert err == ""


def test_the_command_reports_a_refusal_on_stderr_and_exits_1(
    repo: Path, tmp_path_factory: pytest.TempPathFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    summary = tmp_path_factory.mktemp("summary") / "summary.md"
    summary.write_text(SUMMARY, encoding="utf-8")
    old = release.read_version((repo / "pyproject.toml").read_text(encoding="utf-8"))
    before = _texts(repo)

    code = release.main([old, "--summary-file", str(summary), "--root", str(repo)])

    out, err = capsys.readouterr()
    assert code == 1
    assert out == ""
    assert err.startswith("prepare_release: ")
    assert _texts(repo) == before
