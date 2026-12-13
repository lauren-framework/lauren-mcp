"""The bundled Streamable HTTP client drives a real task round trip.

The client is the same one a user gets from ``McpServer.streamable_http``; only its
``httpx`` transport is swapped for the in-process ASGI app, so the request path,
capability declaration, server negotiation and task store are all real.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

httpx = pytest.importorskip("httpx")

from lauren import LaurenFactory, module  # noqa: E402
from lauren.testing import AsyncTestClient  # noqa: E402

from lauren_mcp import (  # noqa: E402
    McpServerModule,
    Task,
    mcp_server,
    mcp_tool,
)
from lauren_mcp._client._streamable import McpStreamableHttpClient  # noqa: E402


@mcp_server("/mcp")
class _Server:
    @mcp_tool(task=True)
    async def slow(self, n: int = 1) -> int:
        """A tool that MAY run as a task."""
        return n * 2

    @mcp_tool()
    async def fast(self, n: int = 1) -> int:
        """A tool that may never run as a task."""
        return n + 1


def _app() -> Any:
    @module(
        imports=[McpServerModule.for_root(_Server, transport="streamable", stateless_http=True)]
    )
    class _App:
        pass

    return LaurenFactory.create(_App)


class _AsgiStreamable(McpStreamableHttpClient):
    """The real Streamable HTTP client, talking to an in-process ASGI app."""

    def __init__(self, app: Any, **kw: Any) -> None:
        super().__init__("http://localhost/mcp", **kw)
        self._app = app

    async def _start_connection(self) -> None:
        self._http_client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self._app),
            base_url="http://localhost",
        )
        self._session_id = None


async def _poll(client: McpStreamableHttpClient, task_id: str) -> Task:
    record = await client.get_task(task_id)
    for _ in range(200):
        if record.terminal:
            return record
        await asyncio.sleep(0.01)
        record = await client.get_task(task_id)
    raise AssertionError(f"task {task_id!r} never reached a terminal state")


async def test_declare_request_handle_poll_and_payload() -> None:
    """Declare -> request -> handle -> poll to completion -> payload."""
    app = _app()
    async with AsyncTestClient(app, base_url="http://localhost"):
        client = _AsgiStreamable(app, era="modern")
        await client.connect()
        try:
            # 1. The client advertises capabilities.tasks (on by default).
            assert client._build_client_capabilities()["tasks"] == {
                "list": {},
                "cancel": {},
            }

            # 2. params.task asks for a task; the server returns a handle.
            handle = await client.call_tool_with_task("slow", {"n": 3}, ttl=60000)
            assert isinstance(handle, Task)
            assert handle.task_id.startswith("task-")
            assert handle.ttl == 60000

            # 3. Poll to completion.
            record = await _poll(client, handle.task_id)
            assert record.status == "completed"

            # 4. tasks/result is the original CallToolResult, unwrapped.
            payload = await client.get_task_result(handle.task_id)
            assert payload["content"][0]["text"] == "6"

            # 5. tasks/list sees it; tasks/cancel is idempotent and terminal.
            listed = await client.list_tasks()
            assert any(t.task_id == handle.task_id for t in listed)
            cancelled = await client.cancel_task(handle.task_id)
            assert cancelled.terminal
        finally:
            await client.close()


async def test_a_tool_without_task_true_ignores_the_request() -> None:
    """``params.task`` is ignored by a tool that never declared it task-capable."""
    app = _app()
    async with AsyncTestClient(app, base_url="http://localhost"):
        client = _AsgiStreamable(app, era="modern")
        await client.connect()
        try:
            result = await client.call_tool_with_task("fast", {"n": 1})
            assert not isinstance(result, Task)
            assert result["content"][0]["text"] == "2"
        finally:
            await client.close()


async def test_without_the_declaration_the_call_blocks() -> None:
    """No ``capabilities.tasks``: the server correctly returns the ordinary result."""
    app = _app()
    async with AsyncTestClient(app, base_url="http://localhost"):
        client = _AsgiStreamable(app, era="modern", tasks=False)
        await client.connect()
        try:
            assert "tasks" not in client._build_client_capabilities()
            result = await client.call_tool_with_task("slow", {"n": 2})
            assert not isinstance(result, Task)
            assert result["content"][0]["text"] == "4"
        finally:
            await client.close()
