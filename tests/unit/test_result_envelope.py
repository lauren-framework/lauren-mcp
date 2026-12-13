"""Unit tests for the 2026-07-28 result envelope (resultType, ttlMs, cacheScope)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from lauren_mcp import CachePolicy, mcp_server
from lauren_mcp._era import META_REVISION_KEY, ProtocolEra
from lauren_mcp._mcp_version import MODERN
from lauren_mcp._server._dispatcher import McpDispatcher
from lauren_mcp._server._envelope import LIST_METHODS, EnvelopePolicy, stamp_result
from lauren_mcp._types import JsonRpcRequest, JsonRpcResponse
from lauren_mcp.server._meta import MCP_SERVER_META

_MODERN = {"_meta": {META_REVISION_KEY: MODERN}}
_LEGACY_LITERAL = '{"tools": [{"inputSchema": {}, "name": "search"}]}'


def _payload() -> dict[str, Any]:
    return {"tools": [{"name": "search", "inputSchema": {}}]}


def test_modern_gets_result_type() -> None:
    out = stamp_result(_payload(), ProtocolEra.MODERN)
    assert out["resultType"] == "complete"
    assert "ttlMs" not in out and "cacheScope" not in out


def test_legacy_is_same_object_and_same_bytes() -> None:
    payload = _payload()
    out = stamp_result(payload, ProtocolEra.LEGACY, CachePolicy(ttl_ms=5, scope="public"))
    assert out is payload
    assert json.dumps(out, sort_keys=True) == _LEGACY_LITERAL


def test_cache_fields_only_with_policy() -> None:
    out = stamp_result(_payload(), ProtocolEra.MODERN, CachePolicy(ttl_ms=1500, scope="public"))
    assert (out["ttlMs"], out["cacheScope"]) == (1500, "public")


def test_input_not_mutated() -> None:
    payload = _payload()
    stamp_result(payload, ProtocolEra.MODERN, CachePolicy(ttl_ms=1))
    assert set(payload) == {"tools"}


def test_existing_result_type_wins_and_skips_cache_fields() -> None:
    out = stamp_result({"resultType": "input_required"}, ProtocolEra.MODERN, CachePolicy(ttl_ms=10))
    assert out == {"resultType": "input_required"}


@pytest.mark.parametrize("value", [None, [], "x", 3])
def test_non_dict_results_pass_through(value: Any) -> None:
    assert stamp_result(value, ProtocolEra.MODERN) is value


@pytest.mark.parametrize(
    "kwargs", [{"ttl_ms": -1}, {"ttl_ms": True}, {"ttl_ms": 1.5}, {"scope": "shared"}]
)
def test_cache_policy_validates(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        CachePolicy(**kwargs)


def test_from_declared_single_and_mapping() -> None:
    single = EnvelopePolicy.from_declared(CachePolicy(ttl_ms=7))
    assert {single.policy_for(m) for m in LIST_METHODS} == {CachePolicy(ttl_ms=7)}
    mapped = EnvelopePolicy.from_declared({"tools/list": CachePolicy(ttl_ms=9)})
    assert mapped.policy_for("tools/list") == CachePolicy(ttl_ms=9)
    assert mapped.policy_for("prompts/list") == CachePolicy()
    assert mapped.policy_for("tools/call") is None
    assert EnvelopePolicy.from_declared(None).policy_for("tools/list") == CachePolicy()


def test_read_is_cacheable_and_defaults_to_no_cache_private() -> None:
    assert "resources/read" in LIST_METHODS
    env = EnvelopePolicy.from_declared(None)
    assert env.policy_for("resources/read") == CachePolicy(ttl_ms=0, scope="private")
    declared = EnvelopePolicy.from_declared({"resources/read": CachePolicy(ttl_ms=5000)})
    assert declared.policy_for("resources/read") == CachePolicy(ttl_ms=5000)
    assert declared.policy_for("tools/list") == CachePolicy()


async def test_dispatch_stamps_read_cache_fields() -> None:
    env = EnvelopePolicy.from_declared(CachePolicy(ttl_ms=60_000, scope="public"))
    out = await _dispatch(env, "resources/read", {**_MODERN, "uri": "mem://x"}, {"contents": []})
    assert out == {
        "contents": [],
        "resultType": "complete",
        "ttlMs": 60_000,
        "cacheScope": "public",
    }
    default = await _dispatch(
        EnvelopePolicy.from_declared(None), "resources/read", _MODERN, {"contents": []}
    )
    assert (default["ttlMs"], default["cacheScope"]) == (0, "private")


async def _dispatch(env: EnvelopePolicy | None, method: str, params: Any, result: Any) -> Any:
    d = McpDispatcher()
    d.envelope = env

    async def handler(_p: dict[str, Any] | None) -> Any:
        return result

    d.register(method, handler)
    resp = await d.dispatch(JsonRpcRequest(id=1, method=method, params=params))
    assert isinstance(resp, JsonRpcResponse)
    return resp.result


async def test_dispatch_stamps_every_modern_list_and_call() -> None:
    env = EnvelopePolicy.from_declared(CachePolicy(ttl_ms=60_000, scope="public"))
    for method in LIST_METHODS:
        out = await _dispatch(env, method, _MODERN, {"items": []})
        assert out == {
            "items": [],
            "resultType": "complete",
            "ttlMs": 60_000,
            "cacheScope": "public",
        }
    out = await _dispatch(env, "tools/call", {**_MODERN, "name": "x"}, {"content": []})
    assert out == {"content": [], "resultType": "complete"}


async def test_dispatch_legacy_shape_unchanged() -> None:
    env = EnvelopePolicy.from_declared(CachePolicy(ttl_ms=60_000))
    assert await _dispatch(env, "tools/list", None, {"tools": []}) == {"tools": []}
    assert await _dispatch(
        env, "tools/list", {"_meta": {META_REVISION_KEY: "2025-11-25"}}, {"tools": []}
    ) == {"tools": []}


async def test_dispatch_without_envelope_still_stamps_result_type() -> None:
    out = await _dispatch(None, "tools/list", _MODERN, {"tools": []})
    assert out == {"tools": [], "resultType": "complete"}


async def test_dispatch_errors_not_stamped() -> None:
    d = McpDispatcher()
    resp = await d.dispatch(JsonRpcRequest(id=1, method="nope", params=_MODERN))
    assert "resultType" not in json.loads(resp.to_json()).get("result", {})
    assert "error" in json.loads(resp.to_json())


def test_mcp_server_cache_is_metadata_only() -> None:
    class Srv:
        pass

    cache = CachePolicy(ttl_ms=5)
    assert mcp_server("/mcp", cache=cache)(Srv) is Srv
    assert getattr(Srv, MCP_SERVER_META).cache is cache

    # default and bare use
    class Plain:
        pass

    assert mcp_server("/mcp")(Plain) is Plain
    assert getattr(Plain, MCP_SERVER_META).cache is None
    with pytest.raises(TypeError):
        mcp_server(Plain)  # type: ignore[call-overload]


@pytest.mark.parametrize("bad", ["x", {"tools/call": CachePolicy()}, {"tools/list": 5}])
def test_mcp_server_rejects_bad_cache(bad: Any) -> None:
    with pytest.raises((TypeError, ValueError)):
        mcp_server("/mcp", cache=bad)


_SI = {"name": "srv", "version": "1.2.3"}


def test_modern_merges_server_info_into_meta() -> None:
    out = stamp_result(_payload(), ProtocolEra.MODERN, server_info=_SI)
    assert out["_meta"] == {"io.modelcontextprotocol/serverInfo": _SI}
    # the payload's own keys are untouched
    assert out["tools"] == _payload()["tools"]


def test_handler_meta_survives_and_server_info_merges() -> None:
    handler_meta = {"lauren-mcp/toolsetDigest": "sha256:abc", "custom": 1}
    out = stamp_result({"tools": [], "_meta": handler_meta}, ProtocolEra.MODERN, server_info=_SI)
    assert out["_meta"] == {**handler_meta, "io.modelcontextprotocol/serverInfo": _SI}
    # the handler's dict is not mutated
    assert handler_meta == {"lauren-mcp/toolsetDigest": "sha256:abc", "custom": 1}


def test_handler_server_info_wins() -> None:
    own = {"name": "mine", "version": "9"}
    out = stamp_result(
        {"_meta": {"io.modelcontextprotocol/serverInfo": own}},
        ProtocolEra.MODERN,
        server_info=_SI,
    )
    assert out["_meta"]["io.modelcontextprotocol/serverInfo"] == own


def test_no_server_info_leaves_meta_absent() -> None:
    assert "_meta" not in stamp_result(_payload(), ProtocolEra.MODERN)


def test_legacy_with_server_info_is_byte_identical() -> None:
    payload = _payload()
    out = stamp_result(payload, ProtocolEra.LEGACY, server_info=_SI)
    assert out is payload
    assert json.dumps(out, sort_keys=True) == _LEGACY_LITERAL


async def test_dispatch_stamps_server_info_on_modern_result() -> None:
    d = McpDispatcher()
    d.server_info_meta = _SI

    async def handler(_p: dict[str, Any] | None) -> Any:
        return {"tools": []}

    d.register("tools/list", handler)
    resp = await d.dispatch(JsonRpcRequest(id=1, method="tools/list", params=_MODERN))
    assert isinstance(resp, JsonRpcResponse)
    assert resp.result["_meta"]["io.modelcontextprotocol/serverInfo"] == _SI


async def test_dispatch_legacy_has_no_server_info() -> None:
    d = McpDispatcher()
    d.server_info_meta = _SI

    async def handler(_p: dict[str, Any] | None) -> Any:
        return {"tools": []}

    d.register("tools/list", handler)
    resp = await d.dispatch(JsonRpcRequest(id=1, method="tools/list"))
    assert isinstance(resp, JsonRpcResponse)
    assert "_meta" not in resp.result
