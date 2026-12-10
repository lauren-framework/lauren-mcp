"""Client-side honouring of ``ttlMs`` / ``cacheScope`` on list results."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class CachedList:
    items: list[Any]
    ttl_ms: int
    scope: str
    stored_at: float


@dataclass
class ListCache:
    """In-memory cache keyed by list method name.

    Method-only key: ``nextCursor`` pagination is not implemented, and caching
    a partial page is meaningless.  The injected ``clock`` is the test seam.
    A missing or non-positive ``ttlMs`` is never stored (so a server that does
    not advertise freshness behaves exactly as before).
    """

    clock: Callable[[], float] = time.monotonic
    _entries: dict[str, CachedList] = field(default_factory=dict)

    def get(self, method: str) -> list[Any] | None:
        entry = self._entries.get(method)
        if entry is None:
            return None
        if (self.clock() - entry.stored_at) * 1000 >= entry.ttl_ms:
            del self._entries[method]
            return None
        return list(entry.items)

    def put(self, method: str, items: list[Any], result: dict[str, Any]) -> None:
        if result.get("resultType", "complete") != "complete":
            # "partial" / "input_required": not a final answer, so never cached.
            self._entries.pop(method, None)
            return
        ttl = result.get("ttlMs")
        if isinstance(ttl, bool) or not isinstance(ttl, (int, float)) or ttl <= 0:
            self._entries.pop(method, None)  # absent/0: no caching, retract any entry
            return
        scope = result.get("cacheScope")
        self._entries[method] = CachedList(
            items=list(items),
            ttl_ms=int(ttl),
            scope=scope if isinstance(scope, str) else "private",
            stored_at=self.clock(),
        )

    def invalidate(self, method: str | None = None) -> None:
        if method is None:
            self._entries.clear()
        else:
            self._entries.pop(method, None)
