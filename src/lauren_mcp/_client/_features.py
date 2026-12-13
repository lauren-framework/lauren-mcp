"""Shared client features — version negotiation, notification handlers, roots.

Mixed into both :class:`McpStdioClient` and :class:`_McpBaseRemoteClient` so
every transport gets the same handler registration API and server-request
handling (``roots/list``, ``sampling/createMessage``, ``elicitation/create``).
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from lauren_mcp._client._cache import ListCache
from lauren_mcp._extensions import TASKS_CLIENT_CAPABILITY, TASKS_EXTENSION
from lauren_mcp._mcp_version import (
    LATEST,
    LEGACY_LATEST,
    MODERN_REVISIONS,
    SUPPORTED,
)
from lauren_mcp._server._meta_envelope import (
    META_CLIENT_CAPABILITIES,
    META_CLIENT_INFO,
    META_PROTOCOL_VERSION,
)
from lauren_mcp._toolset_digest import DIGEST_META_KEY
from lauren_mcp._types import (
    Implementation,
    JsonRpcNotification,
    JsonRpcRequest,
    McpErrorCode,
    Root,
)

_logger = logging.getLogger(__name__)

#: Handler for one notification; sync or async.
NotificationHandler = Callable[[dict[str, Any]], Awaitable[None] | None]
#: Handler invoked with "tools" | "resources" | "prompts".
ListChangedHandler = Callable[[str], Awaitable[None] | None]
#: Handler invoked with the URI string when a subscribed resource changes.
ResourceUpdatedHandler = Callable[[str], Awaitable[None] | None]
#: Returns the current roots; sync or async.
RootsProvider = Callable[[], "list[Root] | Awaitable[list[Root]]"]
#: Responds to a server-initiated request; returns the result dict.
ServerRequestHandler = Callable[[dict[str, Any]], Awaitable[dict[str, Any]] | dict[str, Any]]
#: Zero-arg unsubscribe function returned by on_* registrations.
Unsubscribe = Callable[[], None]

#: Log levels accepted by the MCP ``logging/setLevel`` request.
_VALID_LOG_LEVELS: frozenset[str] = frozenset(
    {"debug", "info", "notice", "warning", "error", "critical", "alert", "emergency"}
)

_LIST_CHANGED_METHODS = {
    "notifications/tools/list_changed": "tools",
    "notifications/resources/list_changed": "resources",
    "notifications/prompts/list_changed": "prompts",
}
_LIST_CACHE_KEYS = {
    "tools": "tools/list",
    "resources": "resources/list",
    "prompts": "prompts/list",
}


#: Era a client is asked to speak.  ``auto`` probes with ``server/discover`` and
#: falls back to the legacy handshake; ``legacy`` never probes.
Era = Literal["legacy", "modern", "auto"]


class _ClientFeaturesMixin:
    """Notification handlers, roots, protocol-version and era state for clients.

    Consuming classes must provide ``_send_raw(obj) -> Awaitable[None]`` and a
    ``discover()`` method.
    """

    #: ``"legacy"`` | ``"modern"`` | ``"auto"`` (set by ``_init_features``).
    _era: Era = "legacy"
    #: The era the server agreed to; ``None`` until ``_settle_era`` runs.
    _negotiated_era: str | None = None

    def _init_features(
        self,
        *,
        protocol_version: str | None = None,
        roots: list[Root] | RootsProvider | None = None,
        progress_handler: NotificationHandler | None = None,
        log_handler: NotificationHandler | None = None,
        list_changed_handler: ListChangedHandler | None = None,
        resource_updated_handler: ResourceUpdatedHandler | None = None,
        sampling_handler: ServerRequestHandler | None = None,
        elicitation_handler: ServerRequestHandler | None = None,
        sampling_tools: bool = False,
        tasks: bool = True,
        url_elicitation: bool = False,
        client_info: Implementation | None = None,
        era: Era = "legacy",
        pin_toolset_digest: str | None = None,
        on_toolset_change: Callable[[str | None, str], Any] | None = None,
    ) -> None:
        if era not in ("legacy", "modern", "auto"):
            raise ValueError(f"era must be 'legacy', 'modern' or 'auto'; got {era!r}")
        if protocol_version is not None and protocol_version not in SUPPORTED:
            raise ValueError(
                f"unsupported protocol_version {protocol_version!r}; "
                f"choose one of {sorted(SUPPORTED)}"
            )
        self._client_info = client_info or Implementation(name="lauren-mcp-client", version="1.0.0")
        self._era = era
        self._negotiated_era = None
        self._toolset_digest_pin = pin_toolset_digest
        self._on_toolset_change = on_toolset_change
        self._observed_toolset_digest: str | None = None
        # ``LATEST`` is the modern revision now, so a legacy client must pin the
        # newest legacy one explicitly: requesting a modern revision over an
        # ``initialize`` handshake would be a dialect mismatch.
        self._requested_protocol_version: str = protocol_version or (
            LATEST if era == "modern" else LEGACY_LATEST
        )
        self._negotiated_protocol_version: str | None = None
        self._server_capabilities: dict[str, Any] = {}
        self._server_info: dict[str, Any] = {}
        self._roots = roots
        self._progress_handlers: list[NotificationHandler] = (
            [progress_handler] if progress_handler else []
        )
        self._log_handlers: list[NotificationHandler] = [log_handler] if log_handler else []
        self._list_changed_handlers: list[ListChangedHandler] = (
            [list_changed_handler] if list_changed_handler else []
        )
        self._resource_updated_handlers: list[ResourceUpdatedHandler] = (
            [resource_updated_handler] if resource_updated_handler else []
        )
        self._roots_changed_handlers: list[Callable[[], Awaitable[None] | None]] = []
        self._elicitation_complete_handlers: list[NotificationHandler] = []
        self._task_status_handlers: list[NotificationHandler] = []
        self._sampling_handler = sampling_handler
        self._elicitation_handler = elicitation_handler
        self._sampling_tools: bool = sampling_tools
        #: Advertise ``capabilities.tasks`` so a server honours ``params.task``.
        self._tasks: bool = tasks
        # Only meaningful alongside an ``elicitation_handler``; see
        # ``_build_client_capabilities``.
        self._url_elicitation: bool = url_elicitation
        self._list_cache = ListCache()

    # ------------------------------------------------------------------
    # Modern per-request ``_meta`` envelope
    # ------------------------------------------------------------------

    def _needs_meta(self) -> bool:
        """True when this connection speaks the modern era (per-request ``_meta``)."""
        return self._negotiated_era == "modern" or self._era == "modern"

    def _with_meta(self, params: Any) -> Any:
        """Return *params* with the modern envelope merged in, or unchanged.

        A legacy connection is left exactly as it was (byte for byte).  A
        caller-supplied ``_meta`` is preserved; our keys win so the revision cannot be
        spoofed by accident.
        """
        if not self._needs_meta():
            return params
        envelope: dict[str, Any] = {
            META_PROTOCOL_VERSION: self._negotiated_protocol_version
            or self._requested_protocol_version,
            META_CLIENT_INFO: self._client_info.to_dict(),
        }
        caps = self._build_client_capabilities()
        if caps:
            envelope[META_CLIENT_CAPABILITIES] = caps
        merged: dict[str, Any] = dict(params) if isinstance(params, dict) else {}
        existing = merged.get("_meta")
        merged["_meta"] = {**(existing if isinstance(existing, dict) else {}), **envelope}
        return merged

    def _check_toolset_digest(self, result: dict[str, Any]) -> None:
        """Compare a tools/list digest to the pin, or apply trust-on-first-use.

        ``"tofu"`` records the first digest. A later change invokes the callback but
        does not silently replace the pin; the application must explicitly approve it.
        A fixed digest raises on any mismatch.
        """
        from lauren_mcp._client._protocol import McpToolsetDigestMismatch  # noqa: PLC0415

        meta = result.get("_meta")
        actual = meta.get(DIGEST_META_KEY) if isinstance(meta, dict) else None
        expected = self._toolset_digest_pin
        if not isinstance(actual, str):
            # A server that sends no digest cannot be pinned to one; only a fixed pin
            # treats that as a mismatch.
            if expected is not None and expected != "tofu":
                raise McpToolsetDigestMismatch(expected, None)
            return
        if expected is None:
            self._observed_toolset_digest = actual
            return
        if expected == "tofu":
            previous = self._observed_toolset_digest
            self._observed_toolset_digest = actual
            if previous is not None and actual != previous and self._on_toolset_change is not None:
                result = self._on_toolset_change(previous, actual)
                if inspect.isawaitable(result):
                    asyncio.ensure_future(result)
            return
        if actual != expected:
            if self._on_toolset_change is not None:
                result = self._on_toolset_change(expected, actual)
                if inspect.isawaitable(result):
                    asyncio.ensure_future(result)
            raise McpToolsetDigestMismatch(expected, actual)
        self._observed_toolset_digest = actual

    async def _cached_list(
        self,
        method: str,
        fetch: Callable[[], Awaitable[dict[str, Any]]],
        build: Callable[[dict[str, Any]], list[Any]],
        force_refresh: bool,
    ) -> list[Any]:
        """Serve a list from the ``ttlMs`` cache, or fetch, build and store it."""
        if not force_refresh:
            cached = self._list_cache.get(method)
            if cached is not None:
                return cached
        result = await fetch()
        if method == "tools/list":
            self._check_toolset_digest(result)
        items = build(result)
        self._list_cache.put(method, items, result)
        return items

    # ------------------------------------------------------------------
    # Protocol version
    # ------------------------------------------------------------------

    @property
    def protocol_version(self) -> str:
        """The protocol version negotiated with the server.

        Raises ``RuntimeError`` before :meth:`connect` completes.
        """
        if self._negotiated_protocol_version is None:
            raise RuntimeError("protocol_version is only available after connect()")
        return self._negotiated_protocol_version

    async def _settle_era(self, discover: Callable[[], Awaitable[Any]]) -> str:
        """Decide which era to speak, calling *discover* when the era is not pinned.

        Returns ``"legacy"`` (run the ``initialize`` handshake) or ``"modern"``
        (the discovery frame settled it, so no handshake).  ``era="legacy"`` never
        probes; ``era="modern"`` raises
        :class:`~lauren_mcp._client._protocol.McpEraMismatch` if the server refuses;
        ``era="auto"`` falls back to legacy on ``-32601`` or a timeout.
        """
        from lauren_mcp._client._protocol import McpEraMismatch  # noqa: PLC0415

        if self._era == "legacy":
            self._negotiated_era = "legacy"
            return "legacy"
        found = await discover()
        # A modern era is settled only by a discovery answer that names a modern
        # revision.  We register ``server/discover`` even when ``protocol_eras``
        # narrows the served revisions to legacy, so the method's presence alone
        # says nothing about the era; the version list does.
        versions = found.get("supportedVersions") if found is not None else None
        modern = isinstance(versions, list) and any(
            isinstance(v, str) and v in MODERN_REVISIONS for v in versions
        )
        if found is not None and modern:
            capabilities = found.get("capabilities")
            # The spec carries identity in `_meta`; accept the top-level spelling too
            # so a client can talk to a server that predates the correction.
            meta = found.get("_meta")
            server_info = (
                meta.get("io.modelcontextprotocol/serverInfo") if isinstance(meta, dict) else None
            ) or found.get("serverInfo")
            if isinstance(capabilities, dict):
                self._server_capabilities = dict(capabilities)
            if isinstance(server_info, dict):
                self._server_info = dict(server_info)
            # Prefer a modern revision when several are served.
            assert isinstance(versions, list)
            served: list[str] = [v for v in versions if isinstance(v, str)]
            modern_versions = [v for v in served if v in MODERN_REVISIONS]
            self._negotiated_protocol_version = modern_versions[0] if modern_versions else served[0]
            self._negotiated_era = "modern"
            self._initialized = True
            return "modern"
        if self._era == "modern":
            raise McpEraMismatch("modern", None)
        self._negotiated_era = "legacy"
        return "legacy"

    @property
    def era(self) -> Era:
        """The era this client was asked to speak."""
        return self._era

    @property
    def negotiated_era(self) -> str | None:
        """The era the server agreed to; ``None`` before the first ``connect``."""
        return self._negotiated_era

    @property
    def capabilities(self) -> dict[str, Any]:
        """Capabilities advertised by the server during initialization."""
        return dict(self._server_capabilities)

    @property
    def server_info(self) -> dict[str, Any]:
        """Implementation metadata advertised by the server.

        Includes every ``Implementation`` field the peer sent — at least
        ``name`` and ``version``, plus ``description``, ``websiteUrl`` and
        ``icons`` when present.
        """
        return dict(self._server_info)

    # ------------------------------------------------------------------
    # Handler registration
    # ------------------------------------------------------------------

    def on_progress(self, handler: NotificationHandler) -> Unsubscribe:
        """Register a handler for ``notifications/progress``."""
        self._progress_handlers.append(handler)
        return lambda: self._discard(self._progress_handlers, handler)

    def on_log(self, handler: NotificationHandler) -> Unsubscribe:
        """Register a handler for ``notifications/message`` (server logs)."""
        self._log_handlers.append(handler)
        return lambda: self._discard(self._log_handlers, handler)

    def on_list_changed(self, handler: ListChangedHandler) -> Unsubscribe:
        """Register a handler for tool/resource/prompt ``list_changed``."""
        self._list_changed_handlers.append(handler)
        return lambda: self._discard(self._list_changed_handlers, handler)

    def on_roots_changed(self, handler: Callable[[], Awaitable[None] | None]) -> Unsubscribe:
        """Register a callback for roots/list_changed notifications."""
        self._roots_changed_handlers.append(handler)
        return lambda: self._discard(self._roots_changed_handlers, handler)

    def on_task_status(self, handler: NotificationHandler) -> Unsubscribe:
        """Register a handler for ``notifications/tasks/status``.

        The argument is the spec's ``Task`` object (``taskId``, ``status``,
        ``createdAt``, ``lastUpdatedAt``, optional ``statusMessage``). Servers are not
        required to send these, so treat it as an optimisation over polling
        ``tasks/get``.
        """
        self._task_status_handlers.append(handler)
        return lambda: self._discard(self._task_status_handlers, handler)

    def on_elicitation_complete(self, handler: NotificationHandler) -> Unsubscribe:
        """Register a handler for ``notifications/elicitation/complete``.

        The argument is the ``elicitationId`` established by the original
        ``elicitation/create``. Fires when a URL-mode, out-of-band interaction has
        actually finished — an ``action: "accept"`` response means consent, not
        completion.
        """
        self._elicitation_complete_handlers.append(handler)
        return lambda: self._discard(self._elicitation_complete_handlers, handler)

    def on_resource_updated(self, handler: ResourceUpdatedHandler) -> Unsubscribe:
        """Register a handler for ``notifications/resources/updated``.

        Returns a zero-arg callable that removes the handler when called.

        Parameters
        ----------
        handler:
            Callable invoked with the resource URI string whenever a subscribed
            resource changes.
        """
        self._resource_updated_handlers.append(handler)
        return lambda: self._discard(self._resource_updated_handlers, handler)

    @staticmethod
    def _invoke_all_no_args(handlers: list[Callable[[], Any]]) -> None:
        for handler in list(handlers):
            try:
                result = handler()
                if inspect.isawaitable(result):
                    asyncio.ensure_future(result)
            except Exception:
                _logger.exception("MCP client: roots-change handler error")

    @staticmethod
    def _discard(handlers: list[Any], handler: Any) -> None:
        import contextlib

        with contextlib.suppress(ValueError):
            handlers.remove(handler)

    # ------------------------------------------------------------------
    # Capabilities / handshake support
    # ------------------------------------------------------------------

    def _build_client_capabilities(self) -> dict[str, Any]:
        caps: dict[str, Any] = {}
        if self._roots is not None:
            caps["roots"] = {"listChanged": callable(self._roots)}
        if self._sampling_handler is not None:
            caps["sampling"] = {"tools": True} if self._sampling_tools else {}
        if self._elicitation_handler is not None:
            # The spec's shape is ``{"form": {}, "url": {}}``; an empty object means
            # form only ("an empty capabilities object is equivalent to declaring
            # support for form mode only").  Declaring ``url`` is opt-in because a
            # handler that can render a form cannot necessarily open a browser and
            # track the out-of-band flow, and a server MUST NOT send a mode the
            # client did not declare.
            caps["elicitation"] = {"form": {}, "url": {}} if self._url_elicitation else {}
        if self._tasks:
            # ``2025-11-25`` spelling: list/cancel, and (by omitting ``requests``) no
            # restriction on what the server may task-augment.
            caps["tasks"] = {key: dict(value) for key, value in TASKS_CLIENT_CAPABILITY.items()}
            # ``2026-07-28`` spelling, for a server that only reads the extension map.
            caps["extensions"] = {TASKS_EXTENSION: {}}
        return caps

    # ------------------------------------------------------------------
    # Notification routing
    # ------------------------------------------------------------------

    def _route_notification(self, msg: JsonRpcNotification) -> None:
        params = msg.params if isinstance(msg.params, dict) else {}
        if msg.method == "notifications/progress":
            self._invoke_all(self._progress_handlers, params)
        elif msg.method == "notifications/message":
            self._invoke_all(self._log_handlers, params)
        elif msg.method in _LIST_CHANGED_METHODS:
            self._list_cache.invalidate(_LIST_CACHE_KEYS[_LIST_CHANGED_METHODS[msg.method]])
            self._invoke_all(self._list_changed_handlers, _LIST_CHANGED_METHODS[msg.method])
        elif msg.method == "notifications/resources/updated":
            uri = params.get("uri", "")
            self._invoke_all(self._resource_updated_handlers, uri)
        elif msg.method == "notifications/roots/list_changed":
            self._invoke_all_no_args(self._roots_changed_handlers)
        elif msg.method == "notifications/tasks/status":
            self._invoke_all(self._task_status_handlers, params)
        elif msg.method == "notifications/elicitation/complete":
            # "Clients MUST ignore notifications referencing unknown or
            # already-completed IDs" — the server-side id space is opaque to us, so
            # route it and let a registered handler decide.
            eid = params.get("elicitationId")
            if isinstance(eid, str):
                self._invoke_all(self._elicitation_complete_handlers, eid)

    @staticmethod
    def _invoke_all(handlers: list[Any], arg: Any) -> None:
        for handler in list(handlers):
            try:
                result = handler(arg)
                if inspect.isawaitable(result):
                    asyncio.ensure_future(result)
            except Exception:
                _logger.exception("MCP client: notification handler error")

    # ------------------------------------------------------------------
    # Server-initiated requests
    # ------------------------------------------------------------------

    def _handle_server_request(self, msg: JsonRpcRequest) -> None:
        """Reply to a server-initiated request in a background task."""
        asyncio.ensure_future(self._reply_server_request(msg))

    async def _reply_server_request(self, msg: JsonRpcRequest) -> None:
        params = msg.params if isinstance(msg.params, dict) else {}
        try:
            if msg.method == "ping":
                result: dict[str, Any] = {}
            elif msg.method == "roots/list" and self._roots is not None:
                result = {"roots": [r.to_dict() for r in await self._resolve_roots()]}
            elif msg.method == "sampling/createMessage" and self._sampling_handler is not None:
                result = await self._call_handler(self._sampling_handler, params)
            elif msg.method == "elicitation/create" and self._elicitation_handler is not None:
                result = await self._call_elicitation_handler(params)
            else:
                await self._send_raw(  # type: ignore[attr-defined]
                    {
                        "jsonrpc": "2.0",
                        "id": msg.id,
                        "error": {
                            "code": int(McpErrorCode.METHOD_NOT_FOUND),
                            "message": f"Client does not handle: {msg.method!r}",
                        },
                    }
                )
                return
            await self._send_raw(  # type: ignore[attr-defined]
                {"jsonrpc": "2.0", "id": msg.id, "result": result}
            )
        except Exception as exc:
            _logger.exception("MCP client: server request handler failed")
            try:  # noqa: SIM105
                await self._send_raw(  # type: ignore[attr-defined]
                    {
                        "jsonrpc": "2.0",
                        "id": msg.id,
                        "error": {
                            "code": int(McpErrorCode.INTERNAL_ERROR),
                            "message": str(exc),
                        },
                    }
                )
            except Exception:
                pass

    @staticmethod
    async def _call_handler(
        handler: ServerRequestHandler, params: dict[str, Any]
    ) -> dict[str, Any]:
        result = handler(params)
        if inspect.isawaitable(result):
            result = await result
        return result

    async def _call_elicitation_handler(self, params: dict[str, Any]) -> dict[str, Any]:
        """Invoke the elicitation handler with the request's mode made explicit.

        A form request carries ``requestedSchema`` and may omit ``mode`` (the schema
        declares ``mode?: "form"``, and "an empty capabilities object is equivalent
        to declaring support for form mode only"); a URL request carries
        ``mode: "url"`` plus ``url`` and ``elicitationId``.  The handler therefore
        always receives ``mode`` — ``"form"`` or ``"url"`` — so it can branch
        without re-deriving the mode from the raw wire fields.

        The URL answer is normalised to ``{"action": "accept" | "cancel"}`` with no
        ``content``: the spec says content is "omitted for out-of-band mode
        responses", so a handler that accidentally returns a form-shaped answer
        cannot send one.  A URL request that arrives without the capability being
        declared is answered ``cancel`` rather than dispatched — a server MUST NOT
        send a mode the client did not declare, and this client cannot service one.
        """
        mode = params.get("mode", "form")
        if not isinstance(mode, str) or mode not in ("form", "url"):
            mode = "url" if "url" in params else "form"
        if mode == "url" and not self._url_elicitation:
            _logger.warning(
                "MCP client: server sent a URL elicitation but this client did not "
                "declare the 'url' capability; answering cancel"
            )
            return {"action": "cancel"}
        result = await self._call_handler(
            self._elicitation_handler,  # type: ignore[arg-type]
            {**params, "mode": mode},
        )
        if mode == "url":
            action = result.get("action") if isinstance(result, dict) else None
            return {"action": action if action in ("accept", "cancel") else "cancel"}
        return result

    async def _resolve_roots(self) -> list[Root]:
        roots = self._roots
        if roots is None:
            return []
        if callable(roots):
            resolved = roots()
            if inspect.isawaitable(resolved):
                resolved = await resolved
            return list(resolved)
        return list(roots)

    # ------------------------------------------------------------------
    # Roots change notification
    # ------------------------------------------------------------------

    async def notify_roots_changed(self) -> None:
        """Send ``notifications/roots/list_changed`` to the server.

        Only meaningful when dynamic roots (a callable) were supplied.
        """
        if self._roots is None:
            raise RuntimeError("notify_roots_changed() requires roots to be configured")
        await self._send_raw(  # type: ignore[attr-defined]
            {"jsonrpc": "2.0", "method": "notifications/roots/list_changed"}
        )
