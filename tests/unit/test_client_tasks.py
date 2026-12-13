"""Client-side tasks: wire parsing and the ``tasks/*`` request shapes."""

from __future__ import annotations

from typing import Any

import pytest

from lauren_mcp import McpClientProtocol, Task


class _StubClient(McpClientProtocol):
    """A transport-less client whose ``_request`` records and replays responses."""

    def __init__(self, responses: dict[str, Any]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def connect(self) -> None:
        return None

    async def close(self) -> None:
        return None

    async def list_tools(self, *, force_refresh: bool = False) -> list[Any]:
        return []

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        request_state: str | None = None,
        input_responses: dict[str, Any] | None = None,
    ) -> Any:
        return None

    async def list_resources(self, *, force_refresh: bool = False) -> list[Any]:
        return []

    async def list_resource_templates(self) -> list[dict[str, Any]]:
        return []

    async def read_resource(self, uri: str) -> Any:
        return None

    async def subscribe_resource(self, uri: str) -> None:
        return None

    async def unsubscribe_resource(self, uri: str) -> None:
        return None

    async def list_prompts(self, *, force_refresh: bool = False) -> list[Any]:
        return []

    async def get_prompt(self, name: str, arguments: dict[str, str] | None = None) -> Any:
        return None

    async def ping(self) -> None:
        return None

    async def set_logging_level(self, level: str) -> None:
        return None

    async def complete(self, ref: dict[str, Any], argument: dict[str, Any]) -> Any:
        return None

    async def _request(self, method: str, params: Any = None) -> Any:
        assert isinstance(params, dict)
        self.calls.append((method, params))
        return self.responses[method]


_WIRE_TASK = {
    "taskId": "task-abc",
    "status": "working",
    "createdAt": "2026-01-01T00:00:00+00:00",
    "lastUpdatedAt": "2026-01-01T00:00:01+00:00",
    "ttl": 60000,
    "pollInterval": 250,
    "statusMessage": "running",
    "revision": 2,
    "tool": "slow",
}


class TestTaskFromWire:
    def test_maps_camel_case_names(self) -> None:
        task = Task.from_wire(_WIRE_TASK)
        assert task.task_id == "task-abc"
        assert task.status == "working"
        assert task.created_at == "2026-01-01T00:00:00+00:00"
        assert task.last_updated_at == "2026-01-01T00:00:01+00:00"
        assert task.ttl == 60000
        assert task.poll_interval == 250
        assert task.status_message == "running"
        assert task.revision == 2
        assert task.tool == "slow"
        assert task.raw == _WIRE_TASK
        assert not task.terminal

    def test_null_ttl_is_unlimited(self) -> None:
        task = Task.from_wire({**_WIRE_TASK, "ttl": None})
        assert task.ttl is None

    @pytest.mark.parametrize("status", ["completed", "failed", "cancelled"])
    def test_terminal_states(self, status: str) -> None:
        assert Task.from_wire({**_WIRE_TASK, "status": status}).terminal

    def test_missing_task_id_is_a_malformed_response(self) -> None:
        with pytest.raises(ValueError, match="taskId"):
            Task.from_wire({"status": "working"})
        with pytest.raises(ValueError, match="object"):
            Task.from_wire([])


class TestTaskRequests:
    async def test_call_tool_with_task_sends_params_task(self) -> None:
        client = _StubClient({"tools/call": {"task": _WIRE_TASK}})
        handle = await client.call_tool_with_task("slow", {"n": 3}, ttl=60000)
        method, params = client.calls[-1]
        assert method == "tools/call"
        assert params == {"name": "slow", "arguments": {"n": 3}, "task": {"ttl": 60000}}
        assert isinstance(handle, Task)
        assert handle.task_id == "task-abc"

    async def test_call_tool_with_task_omits_ttl_when_not_given(self) -> None:
        client = _StubClient({"tools/call": {"task": _WIRE_TASK}})
        await client.call_tool_with_task("slow")
        assert client.calls[-1][1]["task"] == {}

    async def test_an_ordinary_result_is_returned_unchanged(self) -> None:
        """No task envelope: a plain tool, or a server that did not negotiate."""
        plain = {"content": [{"type": "text", "text": "2"}], "isError": False}
        client = _StubClient({"tools/call": plain})
        result = await client.call_tool_with_task("fast", {"n": 1})
        assert result == plain
        assert not isinstance(result, Task)

    async def test_get_task_result_returns_the_unwrapped_payload(self) -> None:
        payload = {"content": [{"type": "text", "text": "6"}], "isError": False}
        client = _StubClient({"tasks/result": payload})
        assert await client.get_task_result("task-abc") == payload
        assert client.calls[-1] == ("tasks/result", {"taskId": "task-abc"})

    async def test_list_get_and_cancel_shapes(self) -> None:
        client = _StubClient(
            {
                "tasks/list": {"tasks": [_WIRE_TASK]},
                "tasks/get": _WIRE_TASK,
                "tasks/cancel": {**_WIRE_TASK, "status": "cancelled"},
            }
        )
        listed = await client.list_tasks()
        assert [t.task_id for t in listed] == ["task-abc"]
        assert client.calls[-1] == ("tasks/list", {})
        assert (await client.get_task("task-abc")).task_id == "task-abc"
        assert client.calls[-1] == ("tasks/get", {"taskId": "task-abc"})
        cancelled = await client.cancel_task("task-abc")
        assert cancelled.status == "cancelled"
        assert client.calls[-1] == ("tasks/cancel", {"taskId": "task-abc"})
