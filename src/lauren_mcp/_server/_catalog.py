"""Mutable catalogue of tools / resources / prompts with change notifications."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from lauren import Scope, injectable

from lauren_mcp._toolset_digest import (
    DIGEST_META_KEY,
    PREVIOUS_DIGEST_META_KEY,
    compute_toolset_digest,
)

_logger = logging.getLogger(__name__)

#: Async callable invoked with the notification method name and its optional params.
BroadcastFn = Callable[..., Awaitable[None]]


@injectable(scope=Scope.SINGLETON)
class McpCatalogManager:
    """SINGLETON holding the live tool / resource / prompt catalogue.

    The catalogue is seeded from decorator metadata at startup and can be
    mutated at runtime.  Every mutation after :meth:`set_broadcast_fn` fires
    the matching ``notifications/*/list_changed`` broadcast.
    """

    def __init__(self) -> None:
        self._tools: dict[str, Any] = {}
        self._resources: dict[str, Any] = {}
        self._prompts: dict[str, Any] = {}
        self._broadcast_fn: BroadcastFn | None = None
        self._sync_hook: Callable[[str, dict[str, Any] | None], None] | None = None
        #: Digest of the tool set at the last notification, so a list change can carry
        #: the pair (new, previous) a host needs to notice an unreviewed change.
        self._last_digest: str | None = None
        self._emitted_digest: str | None = None

    def set_broadcast_fn(self, fn: BroadcastFn | None) -> None:
        """Attach the broadcast hook; mutations before this stay silent."""
        self._broadcast_fn = fn

    def set_sync_notify_hook(self, fn: Callable[[str, dict[str, Any] | None], None] | None) -> None:
        """Attach a synchronous, non-awaiting tap for ordered listeners."""
        self._sync_hook = fn

    @property
    def toolset_digest(self) -> str:
        """The canonical ``sha256:…`` digest of the current tool set."""
        return compute_toolset_digest(self._tools.values())

    def _tool_changed_params(self, *, emitted: bool = True) -> dict[str, Any]:
        """The ``params`` of a tools ``list_changed``: the new and previous digest."""
        new = self.toolset_digest
        previous, self._last_digest = self._last_digest, new
        if emitted:
            self._emitted_digest = new
        params: dict[str, Any] = {"_meta": {DIGEST_META_KEY: new}}
        if previous is not None and previous != new:
            params["_meta"][PREVIOUS_DIGEST_META_KEY] = previous
        return params

    def ensure_digest_current(self) -> str:
        """Notice live metadata edits that bypassed register/unregister.

        The tools/list handler calls this before returning: if a covered field changed
        in place, the old approved digest is paired with the current one and a normal
        list_changed broadcast fires once.
        """
        current = self.toolset_digest
        if self._emitted_digest is None:
            self._emitted_digest = current
        elif current != self._emitted_digest:
            params = self._tool_changed_params(emitted=True)
            self._notify("notifications/tools/list_changed", params)
        return current

    def _notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        hook = self._sync_hook
        if hook is not None:
            hook(method, params)
        broadcast_fn = self._broadcast_fn
        if broadcast_fn is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            _logger.debug("MCP catalog: no running loop; skipping %s", method)
            return

        async def _run() -> None:
            try:
                if params is None:
                    await broadcast_fn(method)
                else:
                    await broadcast_fn(method, params)
            except Exception:
                _logger.warning("MCP catalog: broadcast %s failed", method, exc_info=True)

        loop.create_task(_run())

    # ------------------------------------------------------------------
    # Tools
    # ------------------------------------------------------------------

    def register_tool(self, meta: Any, *, on_conflict: str = "replace") -> None:
        if on_conflict == "error" and meta.name in self._tools:
            from lauren_mcp.server._composition import McpToolNameCollision

            raise McpToolNameCollision(
                f"Tool {meta.name!r} is already registered; use a different "
                "mount prefix to avoid the collision."
            )
        self._tools[meta.name] = meta
        self._notify("notifications/tools/list_changed", self._tool_changed_params())

    def unregister_tool(self, name: str) -> bool:
        removed = self._tools.pop(name, None) is not None
        if removed:
            self._notify("notifications/tools/list_changed", self._tool_changed_params())
        return removed

    def list_tools(self) -> list[Any]:
        return list(self._tools.values())

    # ------------------------------------------------------------------
    # Resources
    # ------------------------------------------------------------------

    def register_resource(self, meta: Any) -> None:
        self._resources[meta.name] = meta
        self._notify("notifications/resources/list_changed")

    def unregister_resource(self, name: str) -> bool:
        removed = self._resources.pop(name, None) is not None
        if removed:
            self._notify("notifications/resources/list_changed")
        return removed

    def list_resources(self) -> list[Any]:
        return list(self._resources.values())

    # ------------------------------------------------------------------
    # Prompts
    # ------------------------------------------------------------------

    def register_prompt(self, meta: Any) -> None:
        self._prompts[meta.name] = meta
        self._notify("notifications/prompts/list_changed")

    def unregister_prompt(self, name: str) -> bool:
        removed = self._prompts.pop(name, None) is not None
        if removed:
            self._notify("notifications/prompts/list_changed")
        return removed

    def list_prompts(self) -> list[Any]:
        return list(self._prompts.values())
