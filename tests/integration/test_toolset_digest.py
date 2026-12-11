"""Toolset digest on the wire, notifications, drift and the optional JSON route."""

from __future__ import annotations

import json
from typing import Any

from lauren import LaurenFactory, module
from lauren.testing import TestClient

from lauren_mcp import McpServerModule, mcp_server, mcp_tool
from lauren_mcp._server._catalog import McpCatalogManager
from lauren_mcp._server._registry import McpConnectionRegistry
from lauren_mcp._toolset_digest import (
    DIGEST_META_KEY,
    PREVIOUS_DIGEST_META_KEY,
    compute_toolset_digest,
)


@mcp_server("/mcp")
class _Server:
    @mcp_tool(title="Read")
    async def read(self, key: str) -> str:
        """Read a key."""
        return key


def _app(**kw: Any) -> Any:
    @module(imports=[McpServerModule.for_root(_Server, transport="streamable", stateless_http=True, **kw)])
    class _App:
        pass

    app = LaurenFactory.create(_App)
    TestClient(app)
    return app


def _post(client: TestClient, ident: int, method: str, params: dict[str, Any]) -> Any:
    return client.post(
        "/mcp/",
        content=json.dumps({"jsonrpc": "2.0", "id": ident, "method": method, "params": params}).encode(),
        headers={"content-type": "application/json"},
    )


def test_tools_list_carries_digest_matching_wire_entries() -> None:
    app = _app()
    client = TestClient(app)
    response = _post(client, 1, "tools/list", {})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert "result" in payload, payload
    result = payload["result"]
    assert result["_meta"][DIGEST_META_KEY] == compute_toolset_digest(result["tools"])


def test_digest_route_is_opt_in_and_stable() -> None:
    app = _app(toolset_digest_path="/mcp/toolset-digest")
    client = TestClient(app)
    first = client.get("/mcp/toolset-digest").json()
    second = client.get("/mcp/toolset-digest").json()
    assert first == second
    assert first["digest"].startswith("sha256:")
    assert first["toolCount"] == 1
    assert client.get("/missing").status_code == 404


def test_list_changed_carries_new_and_previous_digest() -> None:
    import asyncio

    async def run() -> None:
        catalog = McpCatalogManager()
        sent: list[dict[str, Any]] = []

        async def broadcast(method: str, params: dict[str, Any] | None = None) -> None:
            sent.append({"method": method, "params": params})

        catalog.set_broadcast_fn(broadcast)
        catalog.register_tool(type("T", (), {
            "name": "first", "title": None, "description": "First", "input_schema": {},
            "output_schema": None, "annotations": None, "tags": frozenset(), "meta": {},
        })())
        old = catalog.toolset_digest
        catalog._last_digest = old
        catalog.register_tool(type("T", (), {
            "name": "write", "title": None, "description": "Write", "input_schema": {},
            "output_schema": None, "annotations": None, "tags": frozenset(), "meta": {},
        })())
        await asyncio.sleep(0)
        params = sent[-1]["params"]
        assert params["_meta"][DIGEST_META_KEY] == catalog.toolset_digest
        assert params["_meta"][PREVIOUS_DIGEST_META_KEY] == old

    asyncio.run(run())


def test_live_tool_metadata_drift_notifies_on_next_list() -> None:
    app = _app()
    import asyncio
    catalog = asyncio.run(app.container.resolve(McpCatalogManager))
    registry = asyncio.run(app.container.resolve(McpConnectionRegistry))
    seen: list[dict[str, Any]] = []

    async def send(raw: str) -> None:
        seen.append(json.loads(raw))

    registry.register(send)
    tools = catalog.list_tools()
    tools[0].description = "Changed in place"
    _post(TestClient(app), 1, "tools/list", {})
    import time
    time.sleep(0.01)
    assert seen and seen[-1]["method"] == "notifications/tools/list_changed"
    meta = seen[-1]["params"]["_meta"]
    assert meta[PREVIOUS_DIGEST_META_KEY] != meta[DIGEST_META_KEY]
