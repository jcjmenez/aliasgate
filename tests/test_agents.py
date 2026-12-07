"""The Claude Code subagents of .claude/agents load and keep the tools they promise."""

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


def test_the_three_agents_exist() -> None:
    assert sorted(path.stem for path in AGENTS.glob("*.md")) == [
        "mutation-tester",
        "security-reviewer",
        "verifier",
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


@pytest.mark.parametrize("name", ["mutation-tester", "verifier"])
def test_agents_that_change_the_tree_run_on_sonnet_in_their_own_worktree(name: str) -> None:
    data = _frontmatter(AGENTS / f"{name}.md")
    assert data["model"] == "sonnet"
    assert data["isolation"] == "worktree"
    assert "Edit" not in _tools(data)
