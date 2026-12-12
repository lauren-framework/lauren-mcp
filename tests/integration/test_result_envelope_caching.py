"""Result envelope end to end over Streamable HTTP: both eras, declared cache policy."""

from __future__ import annotations

import json
from typing import Any

from lauren import LaurenFactory, module
from lauren.testing import TestClient

from lauren_mcp import CachePolicy, McpServerModule, mcp_resource, mcp_server, mcp_tool
from lauren_mcp._era import META_REVISION_KEY
from lauren_mcp._mcp_version import MODERN

_META = {"_meta": {META_REVISION_KEY: MODERN}}


@mcp_server("/mcp", cache=CachePolicy(ttl_ms=60_000, scope="public"))
class _Cached:
    @mcp_tool()
    async def echo(self, text: str) -> str:
        """Echo."""
        return text

    @mcp_resource("mem://cached/1")
    async def one(self) -> str:
        """A resource."""
        return "value"


@mcp_server("/mcp")
class _Default:
    @mcp_tool()
    async def echo(self, text: str) -> str:
        """Echo."""
        return text

    @mcp_resource("mem://default/1")
    async def one(self) -> str:
        """A resource."""
        return "value"


@mcp_server("/mcp", cache={"tools/list": CachePolicy(ttl_ms=5)})
class _PerMethod:
    @mcp_tool()
    async def echo(self, text: str) -> str:
        """Echo."""
        return text

    @mcp_resource("mem://per/1")
    async def one(self) -> str:
        """A resource."""
        return "value"


def _client(server: type, **for_root: Any) -> TestClient:
    @module(imports=[McpServerModule.for_root(server, transport="streamable", **for_root)])
    class _App:
        pass

    return TestClient(LaurenFactory.create(_App))


def _rpc(c: TestClient, method: str, params: dict[str, Any], **headers: str) -> dict[str, Any]:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    r = c.post(
        "/mcp/",
        content=json.dumps(body).encode(),
        headers={"content-type": "application/json", **headers},
    )
    assert r.status_code == 200
    out: dict[str, Any] = r.json()["result"]
    return out


def test_modern_list_advertises_declared_policy() -> None:
    res = _rpc(_client(_Cached), "tools/list", _META)
    assert (res["resultType"], res["ttlMs"], res["cacheScope"]) == ("complete", 60_000, "public")
    for method in ("resources/list", "prompts/list"):
        res = _rpc(_client(_Cached), method, _META)
        assert (res["resultType"], res["ttlMs"], res["cacheScope"]) == (
            "complete",
            60_000,
            "public",
        )


def test_modern_call_gets_result_type_only() -> None:
    res = _rpc(
        _client(_Cached), "tools/call", {**_META, "name": "echo", "arguments": {"text": "x"}}
    )
    assert res["resultType"] == "complete"
    assert "ttlMs" not in res and "cacheScope" not in res


def test_default_server_is_inert_for_modern_and_silent_for_legacy() -> None:
    res = _rpc(_client(_Default), "tools/list", _META)
    assert (res["ttlMs"], res["cacheScope"]) == (0, "private")
    c = _client(_Cached)
    init = c.post(
        "/mcp/",
        content=json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 0,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "t", "version": "0"},
                },
            }
        ).encode(),
        headers={"content-type": "application/json"},
    )
    assert set(init.json()["result"]) >= {"protocolVersion"}
    assert "resultType" not in init.json()["result"]
    sid = {"mcp-session-id": init.headers["mcp-session-id"]}
    # ``_meta`` is base-protocol and now carries the toolset digest (PRD #6); the
    # envelope fields (resultType/ttlMs/cacheScope) still do not appear.
    result = _rpc(c, "tools/list", {}, **sid)
    assert set(result) == {"tools", "_meta"}
    assert "resultType" not in result and "ttlMs" not in result and "cacheScope" not in result
    assert set(_rpc(c, "tools/list", {"_meta": {"progressToken": 1}}, **sid)) == {
        "tools",
        "_meta",
    }


def test_per_method_policy_default_elsewhere() -> None:
    c = _client(_PerMethod)
    assert _rpc(c, "tools/list", _META)["ttlMs"] == 5
    assert _rpc(c, "prompts/list", _META)["ttlMs"] == 0


def test_read_advertises_declared_policy() -> None:
    """``resources/read`` is cacheable: a single declared policy reaches it too."""
    res = _rpc(_client(_Cached), "resources/read", {**_META, "uri": "mem://cached/1"})
    assert (res["resultType"], res["ttlMs"], res["cacheScope"]) == ("complete", 60_000, "public")


def test_read_without_policy_is_no_cache_and_private() -> None:
    res = _rpc(_client(_Default), "resources/read", {**_META, "uri": "mem://default/1"})
    assert res["resultType"] == "complete"
    assert (res["ttlMs"], res["cacheScope"]) == (0, "private")


def test_for_root_cache_mapping_reaches_read() -> None:
    """``for_root(cache={"resources/read": ...})`` keys on the method name."""
    c = _client(_Default, cache={"resources/read": CachePolicy(ttl_ms=5000)})
    res = _rpc(c, "resources/read", {**_META, "uri": "mem://default/1"})
    assert (res["ttlMs"], res["cacheScope"]) == (5000, "private")
    # Unnamed methods keep their defaults.
    assert _rpc(c, "tools/list", _META)["ttlMs"] == 0


def test_for_root_cache_overrides_class_declaration() -> None:
    c = _client(_Cached, cache=CachePolicy(ttl_ms=9, scope="private"))
    res = _rpc(c, "resources/read", {**_META, "uri": "mem://cached/1"})
    assert (res["ttlMs"], res["cacheScope"]) == (9, "private")


def test_read_legacy_shape_unchanged() -> None:
    """A legacy peer gets the handler's result untouched: no cache fields."""
    c = _client(_Cached)
    sid = _legacy_session(c)
    result = _rpc(c, "resources/read", {"uri": "mem://cached/1"}, **sid)
    assert set(result) == {"contents"}
    assert "resultType" not in result and "ttlMs" not in result and "cacheScope" not in result


def _legacy_session(c: TestClient) -> dict[str, str]:
    init = c.post(
        "/mcp/",
        content=json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 0,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "t", "version": "0"},
                },
            }
        ).encode(),
        headers={"content-type": "application/json"},
    )
    return {"mcp-session-id": init.headers["mcp-session-id"]}
