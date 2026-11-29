"""End-to-end ``notifications/cancelled`` across WebSocket, stdio and Streamable HTTP."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from lauren import LaurenFactory, module
from lauren.testing import TestClient, WsTestClient

from lauren_mcp import McpServerModule, McpToolContext, mcp_server, mcp_tool
from lauren_mcp._server._dispatcher import McpDispatcher
from lauren_mcp._server._streamable import mcp_streamable_http_controller

pytestmark = pytest.mark.asyncio

STATE: dict[str, Any] = {}


def _reset() -> None:
    STATE.clear()
    STATE["started"] = asyncio.Event()
    STATE["stopped"] = asyncio.Event()
    STATE["flag"] = None


@mcp_server("/mcp")
class CancelServer:
    @mcp_tool()
    async def slow(self, ctx: McpToolContext) -> str:
        """Sleep until cancelled."""
        STATE["started"].set()
        try:
            await asyncio.sleep(5)
            return "finished"
        finally:
            STATE["flag"] = ctx.cancel_requested.is_set()
            STATE["stopped"].set()

    @mcp_tool()
    async def half_second(self) -> str:
        """Sleep 500 ms."""
        await asyncio.sleep(0.5)
        return "done"


@pytest.fixture
def ws_client():
    @module(imports=[McpServerModule.for_root(CancelServer, transport="ws")])
    class _App:
        pass

    app = LaurenFactory.create(_App)
    TestClient(app)
    _reset()
    return WsTestClient(app)


async def _handshake(conn) -> None:
    await conn.send_json(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "t", "version": "1"},
            },
        }
    )
    await asyncio.wait_for(conn.receive_json(), timeout=5.0)
    await conn.send_json({"jsonrpc": "2.0", "method": "notifications/initialized"})


def _call(req_id: int, name: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": "tools/call",
        "params": {"name": name, "arguments": {}},
    }


async def test_ws_cancel_interrupts_in_flight_tool(ws_client) -> None:
    async with ws_client.connect("/mcp/ws") as conn:
        await _handshake(conn)
        await conn.send_json(_call(7, "slow"))
        await asyncio.wait_for(STATE["started"].wait(), timeout=2.0)
        t0 = time.monotonic()
        await conn.send_json(
            {
                "jsonrpc": "2.0",
                "method": "notifications/cancelled",
                "params": {"requestId": 7, "reason": "test"},
            }
        )
        await asyncio.wait_for(STATE["stopped"].wait(), timeout=1.0)
        assert time.monotonic() - t0 < 1.0
        # Cooperative flag was set before the hard cancel reached the tool.
        assert STATE["flag"] is True


async def test_ws_cancelled_request_emits_no_response(ws_client) -> None:
    async with ws_client.connect("/mcp/ws") as conn:
        await _handshake(conn)
        await conn.send_json(_call(7, "slow"))
        await asyncio.wait_for(STATE["started"].wait(), timeout=2.0)
        await conn.send_json(
            {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 7}}
        )
        await asyncio.wait_for(STATE["stopped"].wait(), timeout=1.0)
        # The next frame we see is the ping reply, not a -32800 for id 7.
        await conn.send_json({"jsonrpc": "2.0", "id": 8, "method": "ping"})
        frame = await asyncio.wait_for(conn.receive_json(), timeout=2.0)
        assert frame["id"] == 8


async def test_legacy_cancel_request_alias_still_cancels(ws_client) -> None:
    async with ws_client.connect("/mcp/ws") as conn:
        await _handshake(conn)
        await conn.send_json(_call(7, "slow"))
        await asyncio.wait_for(STATE["started"].wait(), timeout=2.0)
        await conn.send_json({"jsonrpc": "2.0", "method": "$/cancelRequest", "params": {"id": 7}})
        await asyncio.wait_for(STATE["stopped"].wait(), timeout=1.0)


async def test_cancel_unknown_or_completed_request_is_silent(ws_client) -> None:
    async with ws_client.connect("/mcp/ws") as conn:
        await _handshake(conn)
        await conn.send_json(
            {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 4242}}
        )
        await conn.send_json({"jsonrpc": "2.0", "id": 2, "method": "ping"})
        frame = await asyncio.wait_for(conn.receive_json(), timeout=2.0)
        assert frame["id"] == 2 and "result" in frame


async def test_concurrent_requests_not_serialised(ws_client) -> None:
    async with ws_client.connect("/mcp/ws") as conn:
        await _handshake(conn)
        t0 = time.monotonic()
        await conn.send_json(_call(10, "half_second"))
        await conn.send_json(_call(11, "half_second"))
        frames = [await asyncio.wait_for(conn.receive_json(), timeout=3.0) for _ in range(2)]
        assert {f["id"] for f in frames} == {10, 11}
        assert time.monotonic() - t0 < 0.9


async def test_stdio_cancel_interrupts_in_flight_tool(tmp_path: Path) -> None:
    server_py = tmp_path / "stdio_cancel_server.py"
    marker = tmp_path / "stopped.txt"
    server_py.write_text(
        "import asyncio, os\n"
        "from lauren import LaurenFactory, module\n"
        "from lauren_mcp import McpServerModule, mcp_server, mcp_tool\n"
        "from lauren_mcp._server._stdio import run_stdio_server\n"
        "@mcp_server('/mcp')\n"
        "class S:\n"
        "    @mcp_tool()\n"
        "    async def slow(self) -> str:\n"
        "        '''Sleep.'''\n"
        "        try:\n"
        "            await asyncio.sleep(5)\n"
        "            return 'finished'\n"
        "        finally:\n"
        "            open(os.environ['MARKER'], 'w').write('stopped')\n"
        "@module(imports=[McpServerModule.for_root(S, transport='ws')])\n"
        "class A: pass\n"
        "asyncio.run(run_stdio_server(LaurenFactory.create(A)))\n"
    )
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        str(server_py),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env={**os.environ, "MARKER": str(marker)},
    )
    assert proc.stdin is not None and proc.stdout is not None

    def _send(obj: dict[str, Any]) -> None:
        proc.stdin.write((json.dumps(obj) + "\n").encode())  # type: ignore[union-attr]

    try:
        _send({"jsonrpc": "2.0", "id": 1, "method": "ping"})
        await proc.stdin.drain()
        await asyncio.wait_for(proc.stdout.readline(), timeout=90.0)
        _send(_call(7, "slow"))
        await proc.stdin.drain()
        await asyncio.sleep(0.5)  # let the tool start
        t0 = time.monotonic()
        _send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 7}})
        await proc.stdin.drain()
        while not marker.exists() and time.monotonic() - t0 < 1.5:
            await asyncio.sleep(0.02)
        assert marker.exists(), "tool's finally did not run after the cancel"
        assert time.monotonic() - t0 < 1.5
        # No response frame for the cancelled id: next frame is the ping reply.
        _send({"jsonrpc": "2.0", "id": 8, "method": "ping"})
        await proc.stdin.drain()
        line = await asyncio.wait_for(proc.stdout.readline(), timeout=5.0)
        assert json.loads(line)["id"] == 8
    finally:
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), timeout=10.0)
        except TimeoutError:
            proc.kill()


async def test_streamable_cancel_interrupts_in_flight_tool() -> None:
    ctrl_cls = mcp_streamable_http_controller("/cancel-sh")
    dispatcher = McpDispatcher()
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def _slow(params: Any) -> dict:
        started.set()
        try:
            await asyncio.sleep(5)
            return {}
        finally:
            stopped.set()

    dispatcher.register("tools/call", _slow)
    from lauren_mcp._server._registry import McpConnectionRegistry
    from lauren_mcp._server._streamable import StreamableSessionStore
    from lauren_mcp._server._subscriptions import ResourceSubscriptionManager

    ctrl = object.__new__(ctrl_cls)
    ctrl._dispatcher = dispatcher
    ctrl._sessions = StreamableSessionStore()
    ctrl._registry = McpConnectionRegistry()
    ctrl._subscriptions = ResourceSubscriptionManager()
    session = ctrl._sessions.create("2025-03-26")
    headers = {"mcp-session-id": session.session_id}

    def _req(obj: dict[str, Any]) -> MagicMock:
        req = MagicMock()
        req.headers = dict(headers)
        req.body = AsyncMock(return_value=json.dumps(obj).encode())
        return req

    def _ec(req: Any) -> MagicMock:
        ec = MagicMock()
        ec.request = req
        ec.metadata = {}
        return ec

    call_req = _req(_call(7, "slow"))
    pending = asyncio.create_task(ctrl.handle_post(call_req, _ec(call_req)))
    await asyncio.wait_for(started.wait(), timeout=2.0)
    cancel_req = _req(
        {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 7}}
    )
    ack = await ctrl.handle_post(cancel_req, _ec(cancel_req))
    assert ack.status == 202
    await asyncio.wait_for(stopped.wait(), timeout=1.0)
    resp = await asyncio.wait_for(pending, timeout=1.0)
    # No -32800 payload for a peer-cancelled request.
    assert resp.status == 202
    assert not resp.body
