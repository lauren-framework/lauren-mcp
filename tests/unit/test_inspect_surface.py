"""Every client method that a developer would exercise is reachable from `inspect`."""

from __future__ import annotations

import ast
import pathlib

import pytest

# A bare install has no typer; importing the CLI package needs it.
pytest.importorskip("typer")

from lauren_mcp.cli._inspect._catalogue import SUPPORTED_OPS  # noqa: E402

_ROOT = pathlib.Path(__file__).resolve().parents[2] / "src" / "lauren_mcp" / "_client"
#: Lifecycle methods are not inspection steps: the command itself calls them.
_LIFECYCLE = {"connect", "close", "cancel"}
#: Private helpers are not inspection steps.
_PRIVATE_PREFIX = "_"


def _protocol_methods() -> set[str]:
    tree = ast.parse((_ROOT / "_protocol.py").read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef):
            names.add(node.name)
    return names


def test_every_non_lifecycle_method_is_a_supported_op() -> None:
    inspectable = {m for m in _protocol_methods() if not m.startswith(_PRIVATE_PREFIX)}
    missing = inspectable - _LIFECYCLE - set(SUPPORTED_OPS)
    assert not missing, f"inspect cannot exercise: {sorted(missing)}"


def test_supported_ops_are_all_real_methods() -> None:
    unknown = set(SUPPORTED_OPS) - _protocol_methods()
    assert not unknown, f"SUPPORTED_OPS names methods that do not exist: {sorted(unknown)}"


def test_each_supported_op_is_implemented_in_the_engine() -> None:
    source = (
        pathlib.Path(__file__).resolve().parents[2]
        / "src"
        / "lauren_mcp"
        / "cli"
        / "_inspect"
        / "_scenario.py"
    ).read_text(encoding="utf-8")
    for op in SUPPORTED_OPS:
        assert f'"{op}"' in source, f"no branch for op {op!r}"


def test_catalogue_shows_execution_for_a_task_tool() -> None:
    """`lmcp inspect` shows what a host sees, ``execution`` included."""
    from lauren_mcp._types import ToolExecution, ToolSchema
    from lauren_mcp.cli._inspect._catalogue import catalogue_document, render_catalogue

    tools = [
        ToolSchema(
            name="reindex",
            description="May run as a task",
            inputSchema={"type": "object"},
            execution=ToolExecution(taskSupport="optional"),
        ),
        ToolSchema(name="echo", description="Plain", inputSchema={"type": "object"}),
    ]
    doc = catalogue_document(tools, [], [])
    assert doc["tools"][0]["execution"] == {"taskSupport": "optional"}
    assert "execution" not in doc["tools"][1]
    rendered = render_catalogue(doc)
    assert 'execution: {"taskSupport": "optional"}' in rendered
