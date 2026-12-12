"""Modern-era discovery end to end: Streamable HTTP and a real stdio subprocess."""

from __future__ import annotations

import json
from typing import Any

from lauren import LaurenFactory, module
from lauren.testing import TestClient

from lauren_mcp import McpServerModule, mcp_server, mcp_tool
from lauren_mcp._era import META_REVISION_KEY
from lauren_mcp._mcp_version import MODERN
from lauren_mcp._server._context import McpToolContext

_META = {
    META_REVISION_KEY: MODERN,
    "io.modelcontextprotocol/clientInfo": {"name": "modern-peer", "version": "3"},
}


@mcp_server("/mcp")
class _Srv:
    @mcp_tool()
    async def who(self, ctx: McpToolContext) -> str:
        """Report what the envelope said."""
        name = ctx.client_info.name if ctx.client_info else None
        return f"{ctx.era}|{ctx.protocol_version}|{name}"


def _client() -> TestClient:
    @module(imports=[McpServerModule.for_root(_Srv, transport="streamable")])
    class _App:
        pass

    return TestClient(LaurenFactory.create(_App))


def _post(c: TestClient, method: str, params: dict[str, Any], **hdr: str) -> Any:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    return c.post(
        "/mcp/",
        content=json.dumps(body).encode(),
        headers={"content-type": "application/json", **hdr},
    )


def test_discover_round_trip_streamable_http() -> None:
    r = _post(_client(), "server/discover", {"_meta": _META})
    assert r.status_code == 200
    assert "mcp-session-id" not in r.headers
    assert r.json()["result"]["supportedVersions"][0] == MODERN


def test_modern_request_with_meta_reaches_tool() -> None:
    r = _post(_client(), "tools/call", {"name": "who", "arguments": {}, "_meta": _META})
    text = r.json()["result"]["content"][0]["text"]
    assert text == f"modern|{MODERN}|modern-peer"


def test_legacy_tool_context_defaults() -> None:
    c = _client()
    init = _post(
        c,
        "initialize",
        {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "t", "version": "0"},
        },
    )
    sid = init.headers["mcp-session-id"]
    r = _post(c, "tools/call", {"name": "who", "arguments": {}}, **{"mcp-session-id": sid})
    assert r.json()["result"]["content"][0]["text"] == "legacy|None|None"


def test_malformed_envelope_over_wire() -> None:
    r = _post(_client(), "tools/call", {"name": "who", "_meta": {META_REVISION_KEY: 1}})
    assert r.json()["error"]["code"] == -32602


def test_missing_version_over_wire() -> None:
    r = _post(
        _client(),
        "tools/call",
        {
            "name": "who",
            "_meta": {"io.modelcontextprotocol/clientInfo": {"name": "a", "version": "1"}},
        },
    )
    assert r.json()["error"]["code"] == -32602
    assert "protocolVersion" in r.json()["error"]["message"]


def test_discover_round_trip_stdio() -> None:
    from tests.conformance import harness  # noqa: PLC0415

    proc = harness.spawn_stdio()
    try:
        assert proc.stdin is not None and proc.stdout is not None
        req = {"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {"_meta": _META}}
        proc.stdin.write(json.dumps(req).encode() + b"\n")
        proc.stdin.flush()
        res = json.loads(proc.stdout.readline())["result"]
        assert res["supportedVersions"][0] == MODERN
        assert res["_meta"]["io.modelcontextprotocol/serverInfo"]["name"]
    finally:
        harness.stop(proc)
