"""The Claude Code subagents of .claude/agents load and keep the tools they promise."""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

AGENTS = Path(__file__).parents[1] / ".claude" / "agents"
# Frontmatter checked against https://code.claude.com/docs/en/sub-agents (Claude Code 2.1.318).
MODELS = {"sonnet", "opus", "haiku", "fable", "inherit"}
TOOLS = {"Read", "Grep", "Glob", "Bash", "Edit", "Write"}
WRITING = {"Bash", "Edit", "Write", "NotebookEdit"}


def _frontmatter(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), path.name
    header, _, body = text[4:].partition("\n---\n")
    assert body.strip(), f"{path.name} has no system prompt"
    data = yaml.safe_load(header)
    assert isinstance(data, dict)
    return data


def _tools(data: dict[str, Any]) -> set[str]:
    return {tool.strip() for tool in str(data["tools"]).split(",")}


def test_the_two_agents_exist() -> None:
    # The verifier became tools/verify.py: it measures, so it needs no model.
    assert sorted(path.stem for path in AGENTS.glob("*.md")) == [
        "mutation-tester",
        "security-reviewer",
    ]


@pytest.mark.parametrize("path", sorted(AGENTS.glob("*.md")), ids=lambda path: path.stem)
def test_an_agent_has_a_name_a_description_a_model_and_known_tools(path: Path) -> None:
    data = _frontmatter(path)
    assert data["name"] == path.stem
    assert len(data["description"]) > 40
    assert data["model"] in MODELS
    assert _tools(data) <= TOOLS


def test_the_security_reviewer_runs_on_opus_and_cannot_change_anything() -> None:
    data = _frontmatter(AGENTS / "security-reviewer.md")
    assert data["model"] == "opus"
    assert _tools(data) == {"Read", "Grep", "Glob"}
    assert not _tools(data) & WRITING
    assert "isolation" not in data


def test_the_security_reviewer_checks_every_invariant_of_the_threat_model() -> None:
    model = (AGENTS.parents[1] / "docs" / "threat-model.md").read_text(encoding="utf-8")
    section = model.split("## Security invariants\n", 1)[1].split("\n## ", 1)[0]
    invariants = re.findall(r"^(\d+)\. ", section, flags=re.MULTILINE)
    assert invariants == [str(number) for number in range(1, len(invariants) + 1)]
    checklist = (AGENTS / "security-reviewer.md").read_text(encoding="utf-8")
    missing = [n for n in invariants if not re.search(rf"invariants? (\d+, )*{n}\b", checklist)]
    assert not missing, missing


def test_the_mutation_tester_runs_on_sonnet_in_its_own_worktree() -> None:
    data = _frontmatter(AGENTS / "mutation-tester.md")
    assert data["model"] == "sonnet"
    assert data["isolation"] == "worktree"
    assert "Edit" not in _tools(data)
