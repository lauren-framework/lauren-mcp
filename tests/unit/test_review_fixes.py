"""Regression tests for the four defects an external review confirmed.

Each failed against the published schema while passing this repo's own tests, because
those tests pinned our shape. These assert the schema's.
"""

from __future__ import annotations

import asyncio
from typing import Any

from lauren_mcp._server._discover import build_discover_result
from lauren_mcp._server._tasks import TaskManager, TaskRecord, TaskState
from lauren_mcp._types import Implementation, ServerCapabilities


class TestTaskTtl:
    def test_task_carries_the_required_ttl(self) -> None:
        """`Task.ttl: number | null` is required; omitting it fails a strict peer."""
        record = TaskRecord(task_id="t", tool="x")
        record.touch(TaskState.COMPLETED)
        wire = record.as_wire()
        assert "ttl" in wire
        assert wire["ttl"] is None or isinstance(wire["ttl"], int)

    def test_ttl_is_reported_when_set(self) -> None:
        assert TaskRecord(task_id="t", tool="x", ttl_ms=60_000).as_wire()["ttl"] == 60_000


class TestTaskStatusEnum:
    def test_no_status_outside_the_spec_union(self) -> None:
        """The schema's TaskStatus is working|input_required|completed|failed|cancelled."""
        allowed = {"working", "input_required", "completed", "failed", "cancelled"}
        assert {s.value for s in TaskState} == allowed


class TestDiscoverMeta:
    def test_server_info_is_in_meta(self) -> None:
        """The spec puts it at `_meta["io.modelcontextprotocol/serverInfo"]`."""
        result = build_discover_result(
            server_info=Implementation(name="srv", version="1"),
            capabilities=ServerCapabilities(tools={}),
            instructions=None,
            served_revisions=["2026-07-28"],
        )
        assert result["_meta"]["io.modelcontextprotocol/serverInfo"] == {
            "name": "srv",
            "version": "1",
        }
        assert "serverInfo" not in result

    def test_cache_fields_are_present(self) -> None:
        result = build_discover_result(
            server_info=Implementation(name="s", version="1"),
            capabilities=ServerCapabilities(),
            instructions=None,
            served_revisions=["2026-07-28"],
        )
        assert "ttlMs" in result and "cacheScope" in result


class TestTasksResultPayload:
    async def test_payload_is_the_original_result_unwrapped(self) -> None:
        """`GetTaskPayloadResult` "matches the result type of the original request"."""
        manager = TaskManager()

        async def work() -> dict[str, Any]:
            return {"content": [{"type": "text", "text": "done"}], "isError": False}

        handle = manager.submit(tool_name="t", work=work)
        await asyncio.sleep(0.01)
        record = manager.get(handle.task_id)
        assert record is not None and record.result is not None
        # The stored payload is what `tasks/result` returns verbatim: no envelope.
        assert record.result["content"][0]["text"] == "done"
        assert "taskId" not in record.result
