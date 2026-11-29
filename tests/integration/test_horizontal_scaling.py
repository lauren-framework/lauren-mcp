"""Horizontally scaled / stateless deployment: no in-process state between requests.

Each "replica" is an independent Lauren app built from the same server class, with its
own dispatcher, session store and catalog, exactly as separate worker processes would
be.  Requests are spread round-robin, so request N+1 never reaches the replica that
served request N.
"""

from __future__ import annotations

import asyncio
import itertools
import json
from collections.abc import Callable
from typing import Any

import pytest
from lauren import LaurenFactory, module
from lauren.testing import TestClient

from lauren_mcp import McpServerModule, McpToolContext, MrtrStateCodec, mcp_server, mcp_tool
from lauren_mcp._era import META_REVISION_KEY
from lauren_mcp._mcp_version import MODERN
from lauren_mcp._server._dispatcher import McpDispatcher
from lauren_mcp._server._streamable import StreamableSessionStore

_SESSION = "mcp-session-id"
_PROTO = "mcp-protocol-version"
_SECRET = b"s" * 32
_META = {
    "_meta": {
        META_REVISION_KEY: MODERN,
        "io.modelcontextprotocol/clientInfo": {"name": "t", "version": "0"},
        "io.modelcontextprotocol/clientCapabilities": {"elicitation": {}},
    }
}
_CONFIRM = {
    "type": "object",
    "properties": {"confirm": {"type": "boolean"}},
    "required": ["confirm"],
}


@mcp_server("/mcp")
class _Srv:
    @mcp_tool()
    async def add(self, a: int, b: int) -> int:
        """Add."""
        return a + b

    @mcp_tool()
    async def book(self, dest: str, ctx: McpToolContext) -> str:
        """Ask for confirmation, then book (multi round-trip on a modern peer)."""
        ok = await ctx.request_input(key="ok", message=f"Book {dest}?", schema=_CONFIRM)
        return f"booked {dest}" if ok["confirm"] else "not booked"


class _Replica:
    def __init__(self, secret: bytes = _SECRET, **kw: Any) -> None:
        codec = MrtrStateCodec(secret=secret)

        @module(
            imports=[McpServerModule.for_root(_Srv, transport="streamable", mrtr_codec=codec, **kw)]
        )
        class _App:
            pass

        self.app = LaurenFactory.create(_App)
        self.client = TestClient(self.app)

    def state(self) -> dict[str, Any]:
        async def _resolve() -> tuple[StreamableSessionStore, McpDispatcher]:
            return (
                await self.app.container.resolve(StreamableSessionStore),
                await self.app.container.resolve(McpDispatcher),
            )

        sessions, dispatcher = asyncio.run(_resolve())
        return {
            "sessions": dict(sessions._sessions),
            "in_flight": dict(dispatcher._in_flight),
            "contexts": dict(dispatcher._contexts),
            "peer_cancelled": set(dispatcher._peer_cancelled),
        }

    def rpc(self, body: dict[str, Any], **headers: str) -> Any:
        return self.client.post(
            "/mcp/",
            content=json.dumps(body).encode(),
            headers={"content-type": "application/json", **headers},
        )


def _req(id_: int, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}}


def _round_robin(replicas: list[_Replica]) -> Callable[..., Any]:
    cycle = itertools.cycle(replicas)

    def send(body: dict[str, Any], **headers: str) -> Any:
        return next(cycle).rpc(body, **headers)

    return send


@pytest.fixture(scope="module")
def replicas() -> list[_Replica]:
    return [_Replica(stateless_http=True) for _ in range(3)]


def test_every_replica_gives_the_same_modern_answers(replicas: list[_Replica]) -> None:
    answers = [
        r.rpc(_req(1, "tools/list", {"_meta": {META_REVISION_KEY: MODERN}})).json()
        for r in replicas
    ]
    assert answers[0]["result"]["tools"]
    assert all(a == answers[0] for a in answers)


def test_modern_mrtr_resumes_on_a_different_replica(replicas: list[_Replica]) -> None:
    first_replica, second_replica = replicas[0], replicas[2]
    params = {"name": "book", "arguments": {"dest": "LIS"}, **_META}
    first = first_replica.rpc(_req(1, "tools/call", params)).json()["result"]
    assert first["resultType"] == "input_required"
    retry = {
        **params,
        "requestState": first["requestState"],
        "inputResponses": {"ok": {"action": "accept", "content": {"confirm": True}}},
    }
    done = second_replica.rpc(_req(2, "tools/call", retry)).json()
    assert done["result"]["resultType"] == "complete"
    assert done["result"]["content"][0]["text"] == "booked LIS"


def test_mrtr_state_from_a_replica_with_another_secret_is_rejected() -> None:
    a, b = _Replica(secret=b"a" * 32), _Replica(secret=b"b" * 32)
    params = {"name": "book", "arguments": {"dest": "LIS"}, **_META}
    state = a.rpc(_req(1, "tools/call", params)).json()["result"]["requestState"]
    retry = {**params, "requestState": state, "inputResponses": {}}
    error = b.rpc(_req(2, "tools/call", retry)).json()["error"]
    assert error["code"] == -32602 and error["data"]["field"] == "requestState"


def test_legacy_stateless_conversation_hops_between_replicas(replicas: list[_Replica]) -> None:
    send = _round_robin(replicas)
    init = send(
        _req(
            0,
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "c", "version": "1"},
            },
        )
    )
    assert init.status_code == 200 and _SESSION not in init.headers
    assert send({"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
    for i in range(1, 10):
        r = send(
            _req(i, "tools/call", {"name": "add", "arguments": {"a": i, "b": 1}}),
            **{_PROTO: "2025-11-25"},
        )
        assert r.status_code == 200
        assert r.json()["result"]["content"][0]["text"] == str(i + 1)
        assert _SESSION not in r.headers


def test_mixed_eras_leave_no_state_on_any_replica(replicas: list[_Replica]) -> None:
    send = _round_robin(replicas)
    for i in range(12):
        modern = i % 2 == 0
        params: dict[str, Any] = {"name": "add", "arguments": {"a": 1, "b": i}}
        if modern:
            params.update({"_meta": {META_REVISION_KEY: MODERN}})
        assert send(_req(i, "tools/call", params)).status_code == 200
    # Cancelling something that is not in flight here records nothing either.
    send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 99}})
    for replica in replicas:
        state = replica.state()
        assert state == {
            "sessions": {},
            "in_flight": {},
            "contexts": {},
            "peer_cancelled": set(),
        }


def test_sessioned_replica_is_the_sticky_baseline() -> None:
    """Contrast: without stateless_http a session lives on one replica only."""
    a, b = _Replica(), _Replica()
    init = a.rpc(_req(0, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {}}))
    sid = init.headers[_SESSION]
    assert a.rpc(_req(1, "tools/list"), **{_SESSION: sid}).status_code == 200
    # The spec's answer to an unknown session is 404, telling the client to re-initialize.
    assert b.rpc(_req(2, "tools/list"), **{_SESSION: sid}).status_code == 404
