"""Unit tests for ``server/discover`` result building and registration."""

from __future__ import annotations

import json
from typing import Any

from lauren import LaurenFactory, module
from lauren.testing import TestClient

from lauren_mcp import McpServerModule, mcp_server, mcp_tool
from lauren_mcp._mcp_version import LEGACY_REVISIONS, MODERN, SUPPORTED
from lauren_mcp._server._discover import build_discover_result, capabilities_to_dict
from lauren_mcp._types import Implementation, ServerCapabilities


@mcp_server("/mcp")
class _Srv:
    @mcp_tool()
    async def add(self, a: int, b: int) -> int:
        """Add."""
        return a + b


def _client(**kw: Any) -> TestClient:
    @module(imports=[McpServerModule.for_root(_Srv, transport="streamable", **kw)])
    class _App:
        pass

    return TestClient(LaurenFactory.create(_App))


def _rpc(client: TestClient, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    r = client.post(
        "/mcp/", content=json.dumps(body).encode(), headers={"content-type": "application/json"}
    )
    return r.json()  # type: ignore[no-any-return]


def test_build_result_shape_and_order() -> None:
    res = build_discover_result(
        server_info=Implementation(name="s", version="9"),
        capabilities=ServerCapabilities(tools={}),
        instructions=None,
        served_revisions=SUPPORTED,
    )
    assert res["_meta"]["io.modelcontextprotocol/serverInfo"] == {"name": "s", "version": "9"}
    assert res["supportedVersions"][0] == MODERN
    assert res["supportedVersions"][1:] == sorted(LEGACY_REVISIONS, reverse=True)
    assert "instructions" not in res


def test_capabilities_to_dict_completions() -> None:
    assert capabilities_to_dict(ServerCapabilities(), completions=True) == {"completions": {}}


def test_discover_without_session_or_meta() -> None:
    res = _rpc(_client(), "server/discover")["result"]
    assert res["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "_Srv"
    assert MODERN in res["supportedVersions"] and "2025-11-25" in res["supportedVersions"]


def test_discover_capabilities_match_initialize() -> None:
    c = _client(instructions="hello")
    disc = _rpc(c, "server/discover")["result"]
    init = _rpc(
        c,
        "initialize",
        {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "t", "version": "0"},
        },
    )["result"]
    # ``subscriptions`` is the one discover-only capability: ``subscriptions/listen`` is a
    # modern-era method, so the legacy ``initialize`` result must not advertise it.
    assert disc["capabilities"].pop("subscriptions") == {"listen": True}
    assert disc["capabilities"] == init["capabilities"]
    assert disc["_meta"]["io.modelcontextprotocol/serverInfo"] == init["serverInfo"]
    assert disc["instructions"] == init["instructions"] == "hello"


def test_discover_lists_only_served_revisions() -> None:
    c = _client(protocol_eras=frozenset(LEGACY_REVISIONS))
    res = _rpc(c, "server/discover")["result"]
    assert MODERN not in res["supportedVersions"]


def test_discover_answers_for_unserved_version() -> None:
    c = _client(protocol_eras=frozenset(LEGACY_REVISIONS))
    res = _rpc(c, "server/discover", {"_meta": {"io.modelcontextprotocol/protocolVersion": MODERN}})
    assert "result" in res
