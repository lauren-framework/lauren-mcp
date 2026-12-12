"""One server, a full modern-era conversation, every message validated on the way.

The earlier conformance tests each check a slice. This one walks a realistic session —
discover, list, call, elicit, task, subscribe — through the real transport and asserts
the *envelope* rules that apply to every message rather than to one method:

* every result carries ``resultType``;
* ``initialize`` is gone in the modern era (``-32601``);
* a modern request needs no session header;
* ``notifications/subscriptions/acknowledged`` precedes any change frame;
* every frame of a listen stream carries the subscription id in ``_meta``.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from lauren import LaurenFactory, module
from lauren.testing import AsyncTestClient, TestClient

from lauren_mcp import (
    TASKS_EXTENSION,
    McpServerModule,
    McpToolContext,
    mcp_server,
    mcp_tool,
)
from lauren_mcp._era import META_REVISION_KEY
from lauren_mcp._mcp_version import MODERN

_SUB_ID = "io.modelcontextprotocol/subscriptionId"


@mcp_server("/mcp")
class _Live:
    @mcp_tool(task=True)
    async def slow(self, n: int = 1) -> int:
        """A task-capable tool."""
        return n * 2

    @mcp_tool()
    async def ask(self, ctx: McpToolContext) -> str:
        """Ask one form question through MRTR."""
        answer = await ctx.request_input(
            key="q", message="Name?", schema={"type": "object", "properties": {"v": {"type": "string"}}}
        )
        return answer["v"]


def _client() -> TestClient:
    @module(imports=[McpServerModule.for_root(_Live, transport="streamable", stateless_http=True)])
    class _App:
        pass

    app = LaurenFactory.create(_App)
    TestClient(app)
    return TestClient(app)


def _post(c: TestClient, method: str, params: dict[str, Any], *, caps: dict | None = None) -> Any:
    body = {
        "jsonrpc": "2.0", "id": 1, "method": method,
        "params": {
            **params,
            "_meta": {
                META_REVISION_KEY: MODERN,
                "io.modelcontextprotocol/clientInfo": {"name": "e2e", "version": "0"},
                "io.modelcontextprotocol/clientCapabilities": caps if caps is not None else {"elicitation": {}},
            },
        },
    }
    return c.post(
        "/mcp/", content=json.dumps(body).encode(),
        headers={"content-type": "application/json"},
    )


def test_initialize_is_gone_in_the_modern_era() -> None:
    r = _post(_client(), "initialize", {"protocolVersion": MODERN, "capabilities": {}, "clientInfo": {"name": "x", "version": "1"}})
    assert r.json()["error"]["code"] == -32601


def test_modern_request_needs_no_session_header() -> None:
    r = _post(_client(), "tools/list", {})
    assert r.status_code == 200
    assert "mcp-session-id" not in r.headers


def test_discover_then_every_result_carries_result_type() -> None:
    c = _client()
    for method, params in (
        ("server/discover", {}),
        ("tools/list", {}),
    ):
        result = _post(c, method, params).json()["result"]
        assert result.get("resultType") == "complete", method


def test_mrtr_round_trip_on_the_live_server() -> None:
    c = _client()
    first = _post(c, "tools/call", {"name": "ask", "arguments": {}}).json()["result"]
    assert first["resultType"] == "input_required"
    assert first["inputRequests"]["q"]["params"]["mode"] == "form"
    final = _post(
        c,
        "tools/call",
        {"name": "ask", "arguments": {}, "requestState": first["requestState"],
         "inputResponses": {"q": {"action": "accept", "content": {"v": "Ada"}}}},
    ).json()["result"]
    assert final["content"][0]["text"] == "Ada"


def test_task_needs_both_negotiation_and_params_task() -> None:
    """`params.task` IS the request to create one; declaring a capability is not enough."""
    c = _client()
    caps = {"tasks": {"requests": {"tools": {"call": {}}}}}
    # negotiated, but no `params.task` -> a plain blocking result
    plain = _post(c, "tools/call", {"name": "slow", "arguments": {"n": 2}}, caps=caps).json()["result"]
    assert "task" not in plain
    # negotiated and requested -> a handle
    handle = _post(
        c, "tools/call", {"name": "slow", "arguments": {"n": 2}, "task": {"ttl": 60000}}, caps=caps
    ).json()["result"]
    assert handle["task"]["status"] == "working"
    assert {"taskId", "status", "createdAt", "lastUpdatedAt", "ttl"} <= set(handle["task"])
    assert handle["task"]["ttl"] == 60000


async def test_listen_ack_precedes_frames_and_carries_subscription_id() -> None:
    """Read a bounded number of frames: the stream is open-ended by design.

    `tests/integration/test_subscriptions_listen_integration.py` already covers the
    stream's lifecycle in depth; this asserts only the envelope rules that apply to
    every frame, through the same streaming reader.
    """
    @module(imports=[McpServerModule.for_root(_Live, transport="streamable", stateless_http=True)])
    class _App:
        pass

    app = LaurenFactory.create(_App)
    async with AsyncTestClient(app, base_url="http://localhost") as client:
        body = {
            "jsonrpc": "2.0", "id": 7, "method": "subscriptions/listen",
            "params": {
                "notifications": {"toolsListChanged": True},
                "_meta": {
                    META_REVISION_KEY: MODERN,
                    "io.modelcontextprotocol/clientInfo": {"name": "e2e", "version": "0"},
                    "io.modelcontextprotocol/clientCapabilities": {},
                },
            },
        }
        async with client.stream(
            "POST", "/mcp/", content=json.dumps(body).encode(),
            headers={"content-type": "application/json", "accept": "text/event-stream"},
        ) as resp:
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("text/event-stream")
            seen = 0
            async for line in resp.aiter_lines():
                if not line.startswith("data: "):
                    continue
                frame = json.loads(line[5:])
                if seen == 0:
                    assert frame["method"] == "notifications/subscriptions/acknowledged"
                    assert frame["params"]["notifications"]["toolsListChanged"] is True
                # every frame names the stream it belongs to
                assert frame["params"]["_meta"][_SUB_ID] == 7
                seen += 1
                if seen >= 1:
                    break
    assert seen >= 1
