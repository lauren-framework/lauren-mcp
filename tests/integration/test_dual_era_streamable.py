"""Dual-era Streamable HTTP: legacy session peers and modern sessionless peers."""

from __future__ import annotations

import json
from typing import Any

import pytest
from lauren import LaurenFactory, module
from lauren.testing import TestClient

from lauren_mcp import McpServerModule, mcp_server, mcp_tool
from lauren_mcp._era import META_REVISION_KEY
from lauren_mcp._mcp_version import LEGACY_REVISIONS, MODERN

_SESSION = "mcp-session-id"
_PROTO = "mcp-protocol-version"
_META = {"_meta": {META_REVISION_KEY: MODERN}}


@mcp_server("/mcp")
class _Srv:
    @mcp_tool()
    async def add(self, a: int, b: int) -> int:
        """Add."""
        return a + b


def _app(**kw: Any):
    @module(imports=[McpServerModule.for_root(_Srv, transport="streamable", **kw)])
    class _App:
        pass

    a = LaurenFactory.create(_App)
    TestClient(a)
    return a


def _rpc(client: TestClient, body: dict[str, Any], **headers: str) -> Any:
    return client.post(
        "/mcp/",
        content=json.dumps(body).encode(),
        headers={"content-type": "application/json", **headers},
    )


def _call(id_: int, meta: bool) -> dict[str, Any]:
    params: dict[str, Any] = {"name": "add", "arguments": {"a": 1, "b": 2}}
    if meta:
        params.update(_META)
    return {"jsonrpc": "2.0", "id": id_, "method": "tools/call", "params": params}


def _init(client: TestClient) -> str:
    r = _rpc(
        client,
        {
            "jsonrpc": "2.0",
            "id": 0,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "t", "version": "0"},
            },
        },
    )
    assert r.status_code == 200
    assert r.json()["result"]["protocolVersion"] == "2025-11-25"
    return r.headers[_SESSION]


def test_modern_call_without_session_is_served() -> None:
    client = TestClient(_app())
    r = _rpc(client, _call(1, meta=True))
    assert r.status_code == 200
    assert "result" in r.json()
    assert _SESSION not in r.headers


def test_modern_via_header_only() -> None:
    client = TestClient(_app())
    r = _rpc(client, _call(1, meta=False), **{_PROTO: MODERN})
    assert r.status_code == 200 and "result" in r.json()


def test_legacy_still_requires_session() -> None:
    client = TestClient(_app())
    assert _rpc(client, _call(1, meta=False)).status_code == 400
    sid = _init(client)
    r = _rpc(client, _call(2, meta=False), **{_SESSION: sid})
    assert r.status_code == 200 and "result" in r.json()


def test_interleaved_eras_one_module() -> None:
    client = TestClient(_app())
    sid = _init(client)
    for i in range(1, 5):
        modern = i % 2 == 0
        r = _rpc(client, _call(i, meta=modern), **({} if modern else {_SESSION: sid}))
        assert r.status_code == 200
        assert r.json()["id"] == i and "result" in r.json()
        assert (_SESSION in r.headers) is False


def test_modern_ping_removed_legacy_ping_kept() -> None:
    client = TestClient(_app())
    sid = _init(client)
    legacy = _rpc(client, {"jsonrpc": "2.0", "id": 1, "method": "ping"}, **{_SESSION: sid})
    assert legacy.json()["result"] == {}
    modern = _rpc(client, {"jsonrpc": "2.0", "id": 2, "method": "ping", "params": _META})
    assert modern.json()["error"]["code"] == -32601


def test_modern_notification_accepted_without_session() -> None:
    client = TestClient(_app())
    r = _rpc(
        client,
        {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 9}},
        **{_PROTO: MODERN},
    )
    assert r.status_code == 202


def test_narrowed_to_legacy_disables_modern() -> None:
    client = TestClient(_app(protocol_eras=frozenset(LEGACY_REVISIONS)))
    # A modern envelope naming an unserved revision gets a precise -32602 (with the
    # served list), not a session 400: that peer can never have a session.
    r = _rpc(client, _call(1, meta=True))
    assert r.json()["error"]["code"] == -32602
    assert MODERN not in r.json()["error"]["data"]["supported"]
    assert _rpc(client, _call(2, meta=False)).status_code == 400  # legacy still needs a session


def test_protocol_eras_validation() -> None:
    with pytest.raises(ValueError):
        McpServerModule.for_root(_Srv, protocol_eras=frozenset({"2019-01-01"}))
    with pytest.raises(ValueError):
        McpServerModule.for_root(_Srv, protocol_eras=frozenset())
