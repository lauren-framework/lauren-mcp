"""The inspector's scenario engine and its exit-code contract."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from lauren_mcp.cli._inspect._scenario import (
    EXIT_ASSERTION_FAILED,
    EXIT_EXEC_REFUSED,
    EXIT_OK,
    ScenarioError,
    load_scenario,
    run_scenario,
)

pytest.importorskip("typer")


class _FakeClient:
    async def list_tools(self) -> list[Any]:
        return [type("T", (), {"name": "read_file"})()]

    async def list_resources(self) -> list[Any]:
        return []

    async def list_prompts(self) -> list[Any]:
        return []

    async def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        return {"content": [{"type": "text", "text": str(args)}]}

    async def ping(self) -> None:
        return None


def _write(tmp_path: Path, doc: dict[str, Any]) -> str:
    path = tmp_path / "s.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return str(path)


async def test_a_passing_scenario_is_exit_zero(tmp_path: Path) -> None:
    doc = load_scenario(_write(tmp_path, {"steps": [{"op": "list_tools", "assert": "'read_file' in result"}]}))
    code, steps = await run_scenario(_FakeClient(), doc)
    assert code == EXIT_OK
    assert steps[0]["passed"] is True


async def test_a_failing_assertion_is_exit_one(tmp_path: Path) -> None:
    doc = load_scenario(_write(tmp_path, {"steps": [{"op": "list_tools", "assert": "'nope' in result"}]}))
    code, steps = await run_scenario(_FakeClient(), doc)
    assert code == EXIT_ASSERTION_FAILED
    assert steps[-1]["passed"] is False


def test_a_command_bearing_scenario_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ScenarioError) as info:
        load_scenario(_write(tmp_path, {"steps": [{"op": "ping", "command": "rm -rf /"}]}))
    assert info.value.exit_code == EXIT_EXEC_REFUSED


def test_a_malformed_scenario_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ScenarioError):
        load_scenario(_write(tmp_path, {"nope": []}))


async def test_unknown_op_is_refused(tmp_path: Path) -> None:
    doc = load_scenario(_write(tmp_path, {"steps": [{"op": "explode"}]}))
    with pytest.raises(ScenarioError):
        await run_scenario(_FakeClient(), doc)


async def test_steps_without_assertions_all_run(tmp_path: Path) -> None:
    doc = load_scenario(
        _write(tmp_path, {"steps": [{"op": "ping"}, {"op": "call_tool", "name": "x", "args": {"a": 1}}]})
    )
    code, steps = await run_scenario(_FakeClient(), doc)
    assert code == EXIT_OK
    assert len(steps) == 2
    assert "a" in json.dumps(steps[1]["result"])
