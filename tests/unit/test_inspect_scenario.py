"""The inspector's scenario engine and its exit-code contract."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

# A bare (no-extras) install has no typer, and importing the CLI package needs it.
pytest.importorskip("typer")

from lauren_mcp.cli._inspect._scenario import (
    EXIT_ASSERTION_FAILED,
    EXIT_EXEC_REFUSED,
    EXIT_OK,
    ScenarioError,
    load_scenario,
    run_scenario,
)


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


class TestTranscript:
    def test_redact_hides_sensitive_keys(self) -> None:
        from lauren_mcp.cli._inspect._transcript import redact

        out = redact(
            {
                "Authorization": "Bearer secret",
                "params": {"access_token": "tok", "safe": "visible"},
                "list": [{"client_secret": "s"}],
            }
        )
        assert out["Authorization"] == "<redacted>"
        assert out["params"]["access_token"] == "<redacted>"
        assert out["params"]["safe"] == "visible"
        assert out["list"][0]["client_secret"] == "<redacted>"

    async def test_recorder_sees_both_directions(self) -> None:
        from lauren_mcp.cli._inspect._transcript import FrameRecorder

        class _Client:
            def __init__(self) -> None:
                self.sent: list[dict[str, Any]] = []

            async def _send_raw(self, obj: dict[str, Any]) -> None:
                self.sent.append(obj)

            def _dispatch_message(self, raw: str) -> None:
                return None

        client = _Client()
        with FrameRecorder(client) as rec:
            await client._send_raw({"jsonrpc": "2.0", "id": 1, "method": "ping"})
            client._dispatch_message('{"jsonrpc": "2.0", "id": 1, "result": {}}')
        dirs = [f["dir"] for f in rec.frames]
        assert dirs == ["out", "in"]
        assert all("t_ms" in f for f in rec.frames)

    async def test_recorder_restores_the_original_methods(self) -> None:
        from lauren_mcp.cli._inspect._transcript import FrameRecorder

        class _Client:
            async def _send_raw(self, obj: dict[str, Any]) -> None:
                return None

            def _dispatch_message(self, raw: str) -> None:
                return None

        client = _Client()
        with FrameRecorder(client):
            pass
        # The instance attribute is gone, so the class's own method shows through
        # again (bound methods are recreated per access, so identity is not the test).
        assert "_send_raw" not in vars(client)
        assert "_dispatch_message" not in vars(client)
