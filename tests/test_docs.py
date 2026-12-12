"""The documentation and packaging files agree with the code they describe."""

import ast
import inspect
import py_compile
import re
from pathlib import Path

import pytest
import yaml
from prometheus_client.parser import text_string_to_metric_families

from aliasgate.metrics import GatewayMetrics
from aliasgate.proxy import errors
from aliasgate.proxy.errors import GatewayError

ROOT = Path(__file__).parents[1]
USAGE = ROOT / "docs" / "usage.md"
DEPLOYMENT = ROOT / "docs" / "deployment.md"
ERROR_ROW = re.compile(r"^\| `([a-z_]+)` \| (\d{3}) \| `([a-z_]+)` \|", re.MULTILINE)
METRIC_ROW = re.compile(r"^\| `(aliasgate_[a-z_]+)` \| (counter|histogram) \|", re.MULTILINE)


def _section(path: Path, heading: str) -> str:
    text = path.read_text(encoding="utf-8")
    start = text.index(f"\n## {heading}\n")
    end = text.find("\n## ", start + 1)
    return text[start : end if end != -1 else None]


def _gateway_errors() -> dict[str, tuple[int, str]]:
    """Every error the gateway can produce, by code: (status, outcome)."""
    found: dict[str, tuple[int, str]] = {}
    for name, function in inspect.getmembers(errors, inspect.isfunction):
        if function.__module__ != errors.__name__ or name.startswith("_"):
            continue
        if inspect.signature(function).return_annotation not in (GatewayError, "GatewayError"):
            continue
        arguments = ["x"] * len(inspect.signature(function).parameters)
        error = function(*arguments)
        found[error.code] = (error.status, error.outcome)
    return found


def test_the_error_code_table_matches_the_errors_the_gateway_produces() -> None:
    documented = {
        code: (int(status), outcome)
        for code, status, outcome in ERROR_ROW.findall(_section(USAGE, "8. Error codes"))
    }
    assert documented == _gateway_errors()


def test_every_gateway_error_is_built_by_a_function_of_the_errors_module() -> None:
    # Codes built elsewhere would be missing from the comparison above.
    tree = ast.parse((ROOT / "src/aliasgate/proxy/app.py").read_text(encoding="utf-8"))
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "GatewayError"
    ]
    assert calls == []
    assert len(_gateway_errors()) == 11


def _exposed_metrics() -> dict[str, str]:
    metrics = GatewayMetrics([lambda: (0, 0)])
    families = text_string_to_metric_families(metrics.render().decode("utf-8"))
    return {
        family.name + ("_total" if family.type == "counter" else ""): family.type
        for family in families
    }


def test_the_metric_tables_list_exactly_the_metrics_the_gateway_exposes() -> None:
    exposed = _exposed_metrics()
    for path, heading in ((USAGE, "10. Logs, headers and metrics"), (DEPLOYMENT, "Monitoring")):
        documented = dict(METRIC_ROW.findall(_section(path, heading)))
        assert documented == exposed, path.name


def test_every_from_line_of_the_dockerfile_pins_its_image_by_digest() -> None:
    lines = (ROOT / "Dockerfile").read_text(encoding="utf-8").splitlines()
    images = [line.split()[1] for line in lines if line.startswith("FROM ")]
    assert len(images) == 3
    for image in images:
        assert re.fullmatch(r"[a-z0-9./_-]+:[\w.-]+@sha256:[0-9a-f]{64}", image), image


def test_the_image_runs_as_a_non_root_user_and_bakes_in_no_configuration() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    users = re.findall(r"^USER (\S+)$", dockerfile, re.MULTILINE)
    assert users == ["10001:10001"]
    copied = re.findall(r"^COPY (?:--from=\S+ )?(.+) \S+$", dockerfile, re.MULTILINE)
    assert not [source for source in copied if "yaml" in source and "uv.lock" not in source]
    ignored = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert ignored[ignored.index("*") + 1 :][:5] == [
        "!pyproject.toml",
        "!uv.lock",
        "!README.md",
        "!LICENSE",
        "!src/",
    ]


def test_the_release_workflow_uses_trusted_publishing_and_no_stored_secret() -> None:
    text = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    assert "secrets." not in text
    workflow = yaml.safe_load(text)
    assert workflow["permissions"] == {}
    jobs = workflow["jobs"]
    assert jobs["pypi"]["permissions"] == {"id-token": "write"}
    assert jobs["pypi"]["environment"]["name"] == "pypi"
    publish = [step for step in jobs["pypi"]["steps"] if "pypi-publish" in step.get("uses", "")]
    assert len(publish) == 1
    assert "with" not in publish[0]  # no password or token input
    assert jobs["ci"]["uses"] == "./.github/workflows/ci.yml"


@pytest.mark.parametrize("workflow", ["ci.yml", "release.yml"])
def test_every_action_is_pinned_and_no_checkout_keeps_the_token(workflow: str) -> None:
    # The release workflow calls ci.yml, so a moved tag there would run in a release too.
    jobs = yaml.safe_load((ROOT / ".github/workflows" / workflow).read_text(encoding="utf-8"))[
        "jobs"
    ]
    for name, job in jobs.items():
        for step in job.get("steps", []):
            uses = step.get("uses", "")
            assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", uses) or not uses, (name, uses)
            if uses.startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] is False, name


def _needs(job: dict[str, object]) -> set[str]:
    needs = job.get("needs", [])
    if isinstance(needs, str):
        return {needs}
    assert isinstance(needs, list)
    return {str(name) for name in needs}


def test_the_release_workflow_publishes_to_pypi_only_after_the_images_are_pushed() -> None:
    # A PyPI version cannot be uploaded twice, so every step that can still fail runs first.
    jobs = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8"))[
        "jobs"
    ]
    assert _needs(jobs["build"]) == {"ci"}
    assert _needs(jobs["images"]) == {"build"}
    assert _needs(jobs["pypi"]) == {"build", "images"}
    assert {"images", "pypi"} <= _needs(jobs["release"])


def test_every_readme_link_is_absolute_so_that_it_works_on_pypi() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    targets = re.findall(r"\]\(([^)]+)\)", readme)
    assert targets
    assert [target for target in targets if not target.startswith("https://")] == []


def test_the_ci_workflow_can_be_called_by_the_release_workflow() -> None:
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    # PyYAML reads the key `on` as the boolean True.
    assert "workflow_call" in workflow[True]


def test_the_example_clients_are_valid_python(tmp_path: Path) -> None:
    for name in ("openai_client.py", "anthropic_client.py"):
        py_compile.compile(str(ROOT / "examples" / name), cfile=str(tmp_path / name), doraise=True)


def test_the_compose_example_mounts_the_example_configuration_read_only() -> None:
    compose = yaml.safe_load((ROOT / "examples/docker-compose.yaml").read_text(encoding="utf-8"))
    service = compose["services"]["aliasgate"]
    assert service["ports"] == ["127.0.0.1:8080:8080"]
    assert service["read_only"] is True
    for volume in service["volumes"]:
        source, target, mode = volume.split(":")
        assert (ROOT / "examples" / source).is_file()
        assert target.startswith("/etc/aliasgate/")
        assert mode == "ro"


def _layers() -> dict[str, list[str]]:
    """The modules of each layer in the table of architecture §1, without `aliasgate.` and `.*`."""
    section = _section(ROOT / "docs" / "architecture.md", "1. Overview")
    rows = re.findall(r"^\| (\w+) \| ([^|]+) \|", section, flags=re.MULTILINE)
    return {
        layer: [
            name.removeprefix("aliasgate.").removesuffix(".*")
            for name in re.findall(r"`([^`]+)`", modules)
        ]
        for layer, modules in rows
        if layer != "Layer"
    }


def test_the_layer_table_names_every_module_once() -> None:
    package = ROOT / "src" / "aliasgate"
    modules = {path.stem for path in package.glob("*.py") if not path.stem.startswith("__")}
    modules |= {path.name for path in package.iterdir() if (path / "__init__.py").is_file()}
    listed = [name for names in _layers().values() for name in names]
    assert sorted(listed) == sorted(modules)


def _imports(path: Path) -> set[str]:
    """The first part after `aliasgate.` of every aliasgate module `path` imports."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, f"relative import in {path.name}"
            assert node.module is not None
            names = [node.module] + [f"{node.module}.{alias.name}" for alias in node.names]
        found |= {name.split(".")[1] for name in names if name.startswith("aliasgate.")}
    return found


def test_the_core_imports_nothing_from_the_layers_above_it() -> None:
    layers = _layers()
    above = set().union(*(names for layer, names in layers.items() if layer != "Core"))
    package = ROOT / "src" / "aliasgate"
    for name in sorted(layers["Core"]):
        paths = (
            sorted((package / name).rglob("*.py"))
            if (package / name).is_dir()
            else [package / f"{name}.py"]
        )
        for path in paths:
            assert not _imports(path) & above, path.relative_to(ROOT)
