"""End-to-end tests: the transport-security guard is attached by default."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import pytest
from lauren import LaurenFactory, module
from lauren.testing import TestClient, WsTestClient

from lauren_mcp import McpServerModule, TransportSecuritySettings, mcp_server, mcp_tool


@mcp_server("/mcp")
class _SecServer:
    @mcp_tool()
    async def echo(self, text: str) -> str:
        """Echo."""
        return text


_INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "t", "version": "1"},
    },
}


def _app(transport: str, **kw: Any):
    @module(imports=[McpServerModule.for_root(_SecServer, transport=transport, **kw)])
    class _App:
        pass

    app = LaurenFactory.create(_App)
    return app


def _post(client: TestClient, host: str, origin: str | None = None, ct: str = "application/json"):
    headers = {"host": host, "content-type": ct}
    if origin is not None:
        headers["origin"] = origin
    return client.post("/mcp/", content=json.dumps(_INIT).encode(), headers=headers)


def test_streamable_foreign_host_and_origin_returns_403() -> None:
    client = TestClient(_app("streamable"))
    r = _post(client, "evil.example", "https://evil.example")
    assert r.status_code == 403
    assert "mcp-session-id" not in r.headers


def test_streamable_loopback_host_succeeds_by_default() -> None:
    client = TestClient(_app("streamable"))
    r = _post(client, "127.0.0.1:8000", "http://localhost:3000")
    assert r.status_code == 200


def test_streamable_foreign_origin_on_loopback_host_rejected() -> None:
    client = TestClient(_app("streamable"))
    assert _post(client, "localhost:8000", "https://evil.example").status_code == 403


def test_streamable_allowlisted_host_succeeds() -> None:
    settings = TransportSecuritySettings(allowed_hosts=["mcp.example.com"])
    client = TestClient(_app("streamable", transport_security=settings))
    assert _post(client, "mcp.example.com", "https://mcp.example.com").status_code == 200
    assert _post(client, "evil.example").status_code == 403


def test_streamable_jsonp_content_type_rejected() -> None:
    client = TestClient(_app("streamable"))
    assert _post(client, "localhost", ct="application/jsonp").status_code == 403
    assert _post(client, "localhost", ct="application/json; charset=utf-8").status_code == 200


def test_streamable_get_with_foreign_origin_returns_403() -> None:
    client = TestClient(_app("streamable"))
    r = client.get("/mcp/", headers={"host": "localhost", "origin": "https://evil.example"})
    assert r.status_code == 403


def test_sse_get_with_foreign_host_returns_403() -> None:
    client = TestClient(_app("sse"))
    r = client.get("/mcp/sse", headers={"host": "evil.example"})
    assert r.status_code == 403


def test_opt_out_disables_guard_and_warns(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        client = TestClient(_app("streamable", transport_security=False))
    assert any("DISABLED" in r.getMessage() for r in caplog.records)
    assert _post(client, "evil.example", "https://evil.example").status_code == 200


def test_warn_mode_does_not_block(caplog: pytest.LogCaptureFixture) -> None:
    client = TestClient(_app("streamable", transport_security="warn"))
    with caplog.at_level(logging.WARNING):
        assert _post(client, "evil.example").status_code == 200
    assert any("would reject" in r.getMessage() for r in caplog.records)


def test_invalid_transport_security_value_raises() -> None:
    with pytest.raises(ValueError):
        _app("streamable", transport_security="nope")


async def _ws_ok(ws: WsTestClient, headers: dict[str, str]) -> bool:
    try:
        async with ws.connect("/mcp/ws", headers=headers) as conn:
            await conn.send_json(_INIT)
            resp = await asyncio.wait_for(conn.receive_json(), timeout=3.0)
            return "result" in resp
    except Exception:
        return False


async def test_ws_foreign_origin_rejected_before_accept() -> None:
    app = _app("ws")
    TestClient(app)
    ws = WsTestClient(app)
    assert await _ws_ok(ws, {"host": "localhost", "origin": "https://evil.example"}) is False
    assert await _ws_ok(ws, {"host": "evil.example"}) is False


async def test_ws_loopback_and_no_origin_allowed() -> None:
    app = _app("ws")
    TestClient(app)
    ws = WsTestClient(app)
    assert await _ws_ok(ws, {"host": "localhost:8000", "origin": "http://localhost:3000"}) is True
    assert await _ws_ok(ws, {"host": "localhost:8000"}) is True
