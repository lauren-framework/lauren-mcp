"""Shared ABC mixin for remote (network) MCP transports (WebSocket and HTTP+SSE)."""

from __future__ import annotations

import asyncio
import logging
from abc import abstractmethod
from collections.abc import Callable
from typing import Any, cast

from lauren_mcp._types import (
    Implementation,
    JsonRpcErrorResponse,
    JsonRpcNotification,
    JsonRpcRequest,
    JsonRpcResponse,
    PromptSchema,
    ResourceSchema,
    Root,
    ToolSchema,
    parse_message,
)

from ._features import (
    _VALID_LOG_LEVELS,
    ListChangedHandler,
    NotificationHandler,
    ResourceUpdatedHandler,
    RootsProvider,
    ServerRequestHandler,
    _ClientFeaturesMixin,
)
from ._protocol import McpClientProtocol
from ._stdio import McpCallError  # reuse the same error class

_logger = logging.getLogger(__name__)


class _McpBaseRemoteClient(_ClientFeaturesMixin, McpClientProtocol):
    """Abstract mixin with shared state and logic for WebSocket and HTTP+SSE clients.

    Subclasses must implement:
    - :meth:`_send_raw`        — serialise and transmit a dict over the wire.
    - :meth:`_start_connection` — open the transport and start :meth:`_read_loop`.
    - :meth:`_close_connection` — tear down the transport.
    - :meth:`connect`           — orchestrate _start_connection + _handshake.
    - :meth:`close`             — orchestrate cleanup + _close_connection.

    The ``_read_loop`` must be started by ``_start_connection`` as a background
    task and must call :meth:`_dispatch_message` for each raw line it receives.
    """

    def __init__(
        self,
        *,
        client_info: Implementation | None = None,
        headers: dict[str, str] | None = None,
        max_retries: int = 3,
        startup_timeout: float = 10.0,
        protocol_version: str | None = None,
        roots: list[Root] | RootsProvider | None = None,
        progress_handler: NotificationHandler | None = None,
        log_handler: NotificationHandler | None = None,
        list_changed_handler: ListChangedHandler | None = None,
        resource_updated_handler: ResourceUpdatedHandler | None = None,
        sampling_handler: ServerRequestHandler | None = None,
        elicitation_handler: ServerRequestHandler | None = None,
        sampling_tools: bool = False,
    ) -> None:
        self._client_info = client_info or Implementation(
            name="lauren-mcp-remote-client", version="1.0.0"
        )
        self._headers = headers or {}
        self._max_retries = max_retries
        self._startup_timeout = startup_timeout
        self._init_features(
            protocol_version=protocol_version,
            roots=roots,
            progress_handler=progress_handler,
            log_handler=log_handler,
            list_changed_handler=list_changed_handler,
            resource_updated_handler=resource_updated_handler,
            sampling_handler=sampling_handler,
            elicitation_handler=elicitation_handler,
            sampling_tools=sampling_tools,
        )

        # Shared state
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._notification_listeners: list[Callable[[JsonRpcNotification], None]] = []
        self._reader_task: asyncio.Task[None] | None = None
        self._next_id: int = 0
        self._initialized: bool = False
        self._retry_count: int = 0

    # ------------------------------------------------------------------
    # Abstract transport hooks
    # ------------------------------------------------------------------

    @abstractmethod
    async def _send_raw(self, obj: dict[str, Any]) -> None:
        """Serialise *obj* to JSON and write it to the transport."""

    @abstractmethod
    async def _start_connection(self) -> None:
        """Open the underlying transport and start the ``_read_loop`` task."""

    @abstractmethod
    async def _close_connection(self) -> None:
        """Close the underlying transport."""

    # ------------------------------------------------------------------
    # Shared: handshake
    # ------------------------------------------------------------------

    async def _handshake(self) -> None:
        self._list_cache.invalidate()  # never serve a list from a previous connection
        """Execute the MCP initialize handshake."""
        result = await asyncio.wait_for(
            self._request(
                "initialize",
                {
                    "protocolVersion": self._requested_protocol_version,
                    "capabilities": self._build_client_capabilities(),
                    "clientInfo": {
                        "name": self._client_info.name,
                        "version": self._client_info.version,
                    },
                },
            ),
            timeout=self._startup_timeout,
        )
        _logger.debug("MCP remote handshake complete: %s", result)
        if isinstance(result, dict):
            self._negotiated_protocol_version = result.get(
                "protocolVersion", self._requested_protocol_version
            )
            capabilities = result.get("capabilities")
            server_info = result.get("serverInfo")
            self._server_capabilities = dict(capabilities) if isinstance(capabilities, dict) else {}
            self._server_info = dict(server_info) if isinstance(server_info, dict) else {}
        self._initialized = True
        # Send the initialized notification (no response expected)
        await self._send_raw(
            {
                "jsonrpc": "2.0",
                "method": "notifications/initialized",
            }
        )

    # ------------------------------------------------------------------
    # Shared: request / dispatch
    # ------------------------------------------------------------------

    async def _request(self, method: str, params: Any = None) -> Any:
        """Send a JSON-RPC request and await its response future."""
        loop = asyncio.get_running_loop()
        req_id = self._next_id
        self._next_id += 1
        fut: asyncio.Future[Any] = loop.create_future()
        self._pending[req_id] = fut
        await self._send_raw(
            {
                "jsonrpc": "2.0",
                "method": method,
                "id": req_id,
                **({"params": params} if params is not None else {}),
            }
        )
        return await fut

    def _dispatch_message(self, raw: str) -> None:
        """Parse *raw* JSON-RPC text and route to pending futures or listeners."""
        try:
            msg = parse_message(raw)
        except Exception as exc:
            _logger.warning("MCP remote: parse error — %s (raw=%r)", exc, raw[:200])
            return

        if isinstance(msg, JsonRpcResponse):
            fut = self._pending.pop(msg.id, None)  # type: ignore[arg-type]
            if fut is not None and not fut.done():
                fut.set_result(msg.result)
            return

        if isinstance(msg, JsonRpcErrorResponse):
            fut = self._pending.pop(msg.id, None)  # type: ignore[arg-type]
            if fut is not None and not fut.done():
                err = McpCallError(msg.error.message, code=msg.error.code)
                fut.set_exception(err)
            return

        if isinstance(msg, JsonRpcNotification):
            self._route_notification(msg)
            for listener in self._notification_listeners:
                try:
                    listener(msg)
                except Exception:
                    _logger.exception("MCP remote: notification listener error")
            return

        # Server-initiated requests (roots/list, sampling, elicitation, ping)
        if isinstance(msg, JsonRpcRequest):
            self._handle_server_request(msg)

    def _fail_all_pending(self, reason: str = "Connection lost") -> None:
        """Fail all pending futures with a McpCallError.

        Futures that still have at least one result-callback registered
        (i.e. an active ``await fut`` somewhere on the stack) receive the
        ``McpCallError`` exception, so the awaiting code surfaces a clear,
        attributable error.  Futures that are pending but have *no*
        registered callback are already abandoned: the caller that created
        the ``_request`` has moved on (or was cancelled) and will never
        ``.result()`` the future.  Setting an exception on those abandoned
        futures is pointless, and worse, it triggers Python's
        ``asyncio`` ``"Future exception was never retrieved"`` log
        message at garbage-collection time — the exact warning that
        surfaces as ``ERROR asyncio: Future exception was never
        retrieved`` during normal ``McpStreamableHttpClient.close()``
        teardown once a session has been established and torn down.

        Those abandoned futures are ``cancel()``-ed instead, which is
        silent at GC time and still drains ``_pending`` so the
        subsequent ``_close_connection`` sees a clean state.
        """
        error = McpCallError(reason, code=-32000)
        for fut in list(self._pending.values()):
            if fut.done():
                continue
            if fut._callbacks:  # type: ignore[attr-defined]
                fut.set_exception(error)
            else:
                fut.cancel()
        self._pending.clear()

    # ------------------------------------------------------------------
    # McpClientProtocol implementation
    # ------------------------------------------------------------------

    async def list_tools(self, *, force_refresh: bool = False) -> list[ToolSchema]:
        def build(result: dict[str, Any]) -> list[ToolSchema]:
            return [
                ToolSchema(
                    name=t["name"],
                    description=t.get("description", ""),
                    inputSchema=t.get("inputSchema", {}),
                )
                for t in result.get("tools", [])
            ]

        items = await self._cached_list(
            "tools/list", lambda: self._request("tools/list"), build, force_refresh
        )
        return cast("list[ToolSchema]", items)

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        request_state: str | None = None,
        input_responses: dict[str, Any] | None = None,
    ) -> Any:
        return await self._request(
            "tools/call",
            {
                "name": name,
                "arguments": arguments or {},
                **({"requestState": request_state} if request_state is not None else {}),
                **({"inputResponses": input_responses} if input_responses is not None else {}),
            },
        )

    async def list_resources(self, *, force_refresh: bool = False) -> list[ResourceSchema]:
        def build(result: dict[str, Any]) -> list[ResourceSchema]:
            return [
                ResourceSchema(
                    uri=r["uri"],
                    name=r.get("name", r["uri"]),
                    description=r.get("description"),
                    mimeType=r.get("mimeType"),
                )
                for r in result.get("resources", [])
            ]

        items = await self._cached_list(
            "resources/list", lambda: self._request("resources/list"), build, force_refresh
        )
        return cast("list[ResourceSchema]", items)

    async def read_resource(self, uri: str) -> Any:
        return await self._request("resources/read", {"uri": uri})

    async def list_prompts(self, *, force_refresh: bool = False) -> list[PromptSchema]:
        def build(result: dict[str, Any]) -> list[PromptSchema]:
            return [
                PromptSchema(
                    name=p["name"],
                    description=p.get("description"),
                )
                for p in result.get("prompts", [])
            ]

        items = await self._cached_list(
            "prompts/list", lambda: self._request("prompts/list"), build, force_refresh
        )
        return cast("list[PromptSchema]", items)

    async def get_prompt(
        self,
        name: str,
        arguments: dict[str, str] | None = None,
    ) -> Any:
        return await self._request(
            "prompts/get",
            {"name": name, "arguments": arguments or {}},
        )

    async def ping(self) -> None:
        await self._request("ping")

    async def set_logging_level(self, level: str) -> None:
        """Ask the server to change its minimum log-notification threshold.

        Sends ``logging/setLevel`` with ``{"level": level}``.

        Raises
        ------
        ValueError
            If *level* is not one of the accepted strings.
        McpCallError
            If the server returns a JSON-RPC error response.
        """
        if level not in _VALID_LOG_LEVELS:
            raise ValueError(
                f"Invalid log level {level!r}; expected one of {sorted(_VALID_LOG_LEVELS)}"
            )
        await self._request("logging/setLevel", {"level": level})

    async def subscribe_resource(self, uri: str) -> None:
        """Subscribe to change notifications for the resource at *uri*."""
        await self._request("resources/subscribe", {"uri": uri})

    async def unsubscribe_resource(self, uri: str) -> None:
        """Cancel a previously established resource subscription."""
        await self._request("resources/unsubscribe", {"uri": uri})

    async def complete(self, ref: dict[str, Any], argument: dict[str, Any]) -> Any:
        """Request completion suggestions (``completion/complete``)."""
        return await self._request("completion/complete", {"ref": ref, "argument": argument})
