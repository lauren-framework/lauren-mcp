"""Unit tests for the client list cache (ttlMs / cacheScope)."""

from __future__ import annotations

from typing import Any

from lauren_mcp._client._base_remote import _McpBaseRemoteClient
from lauren_mcp._client._cache import ListCache
from lauren_mcp._client._features import _LIST_CHANGED_METHODS
from lauren_mcp._types import JsonRpcNotification


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_miss_then_hit_and_expiry_with_injected_clock() -> None:
    clock = _Clock()
    cache = ListCache(clock=clock)
    assert cache.get("tools/list") is None
    cache.put("tools/list", ["a"], {"ttlMs": 1000, "cacheScope": "public"})
    assert cache.get("tools/list") == ["a"]
    clock.now += 0.999
    assert cache.get("tools/list") == ["a"]
    clock.now += 0.002
    assert cache.get("tools/list") is None


def test_zero_or_missing_ttl_never_stored_and_zero_revokes() -> None:
    cache = ListCache()
    cache.put("m", ["a"], {"ttlMs": 0})
    cache.put("m", ["a"], {})
    cache.put("m", ["a"], {"ttlMs": True})
    assert cache.get("m") is None
    cache.put("m", ["a"], {"ttlMs": 5000})
    assert cache.get("m") == ["a"]
    cache.put("m", ["b"], {"ttlMs": 0})
    assert cache.get("m") is None


def test_invalidate_one_and_all_and_scope_default() -> None:
    cache = ListCache()
    cache.put("a", [1], {"ttlMs": 9999})
    cache.put("b", [2], {"ttlMs": 9999})
    assert cache._entries["a"].scope == "private"
    cache.invalidate("a")
    assert cache.get("a") is None and cache.get("b") == [2]
    cache.invalidate()
    assert cache.get("b") is None


class _Fake(_McpBaseRemoteClient):
    def __init__(self, ttl: int | None) -> None:
        super().__init__()
        self.calls = 0
        self.ttl = ttl

    async def _request(self, method: str, params: Any = None) -> Any:
        self.calls += 1
        out: dict[str, Any] = {"tools": [{"name": f"t{self.calls}"}]}
        if self.ttl is not None:
            out.update(ttlMs=self.ttl, cacheScope="private")
        return out

    async def _send_raw(self, obj: Any) -> None: ...
    async def _start_connection(self) -> None: ...
    async def _close_connection(self) -> None: ...
    async def connect(self) -> None: ...
    async def close(self) -> None: ...


async def test_list_tools_uses_cache_and_force_refresh_bypasses() -> None:
    c = _Fake(ttl=60_000)
    first = await c.list_tools()
    assert await c.list_tools() == first
    assert c.calls == 1
    refreshed = await c.list_tools(force_refresh=True)
    assert c.calls == 2 and refreshed[0].name == "t2"
    assert (await c.list_tools())[0].name == "t2"


async def test_no_ttl_means_no_caching() -> None:
    c = _Fake(ttl=None)
    await c.list_tools()
    await c.list_tools()
    assert c.calls == 2


async def test_list_changed_invalidates() -> None:
    c = _Fake(ttl=60_000)
    await c.list_tools()
    method = next(m for m, k in _LIST_CHANGED_METHODS.items() if k == "tools")
    c._route_notification(JsonRpcNotification(method=method))
    await c.list_tools()
    assert c.calls == 2


def test_partial_result_is_never_cached() -> None:
    """``resultType != "complete"`` is not a final answer, whatever ``ttlMs`` says."""
    cache = ListCache()
    cache.put("tools/list", [1], {"ttlMs": 60_000, "resultType": "partial"})
    assert cache.get("tools/list") is None


def test_input_required_result_is_never_cached() -> None:
    cache = ListCache()
    cache.put("tools/list", [1], {"ttlMs": 60_000, "resultType": "input_required"})
    assert cache.get("tools/list") is None


async def test_resources_updated_invalidates_that_uri_only() -> None:
    """``notifications/resources/updated`` drops the changed URI's cache entry, no more."""
    from lauren_mcp._client._features import _ClientFeaturesMixin
    from lauren_mcp._client._cache import ListCache
    from lauren_mcp._types import JsonRpcNotification

    class _C(_ClientFeaturesMixin):
        def __init__(self) -> None:
            self._init_features()

    client = _C()
    cache: ListCache = client._list_cache
    cache.put("resource:mem://a", ["a"], {"ttlMs": 60_000})
    cache.put("resource:mem://b", ["b"], {"ttlMs": 60_000})
    cache.put("tools/list", ["t"], {"ttlMs": 60_000})

    client._route_notification(
        JsonRpcNotification(
            method="notifications/resources/updated", params={"uri": "mem://a"}
        )
    )
    assert cache.get("resource:mem://a") is None
    assert cache.get("resource:mem://b") == ["b"]
    assert cache.get("tools/list") == ["t"]
