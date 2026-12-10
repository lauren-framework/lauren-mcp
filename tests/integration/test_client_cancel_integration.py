"""Cancellation across a live stdio server: the notification reaches the wire."""

from __future__ import annotations

import asyncio
import json
import sys

import pytest

from lauren_mcp import McpRequestCancelled, McpServer

#: Records every method it is asked to handle, so the test can see the cancel frame.
_SERVER = """
import sys, json

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        msg = json.loads(line)
    except Exception:
        continue
    method = msg.get("method")
    ident = msg.get("id")
    def send(obj):
        print(json.dumps(obj), flush=True)
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": ident, "result": {
            "protocolVersion": "2025-11-25",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "cancel-srv", "version": "1.0.0"},
        }})
    elif method == "notifications/initialized":
        pass
    elif method == "tools/call":
        # Never answers: the caller must cancel.
        pass
    elif method == "notifications/cancelled":
        send({"jsonrpc": "2.0", "method": "notifications/message",
              "params": {"level": "info", "data": "cancelled"}})
"""


@pytest.fixture()
def cancel_server(tmp_path: "object") -> list[str]:
    import pathlib

    script = pathlib.Path(str(tmp_path)) / "cancel_server.py"
    script.write_text(_SERVER)
    return [sys.executable, str(script)]


async def test_cancel_sends_notification_and_leaves_pending_clean(
    cancel_server: list[str],
) -> None:
    seen: list[dict] = []
    client = McpServer.stdio(
        cancel_server,
        max_retries=0,
        log_handler=lambda params: seen.append(params),
    )
    await client.connect()
    try:
        task = asyncio.create_task(client.call_tool("hang", {}))
        await asyncio.sleep(0.2)  # let the request reach the server

        req_id = next(iter(client._pending))
        assert await client.cancel(req_id, reason="test") is True
        assert await client.cancel(req_id) is False

        # The server acknowledged the cancel with a log notification.
        for _ in range(50):
            if seen:
                break
            await asyncio.sleep(0.02)
        assert seen and seen[0]["data"] == "cancelled"

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert client._pending == {}
    finally:
        await client.close()


def test_request_cancelled_is_a_call_error() -> None:
    from lauren_mcp import McpCallError

    assert issubclass(McpRequestCancelled, McpCallError)
