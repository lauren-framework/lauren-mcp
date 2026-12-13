"""Shared ABC mixin for remote (network) MCP transports (WebSocket and HTTP+SSE)."""

from __future__ import annotations

import asyncio
import contextlib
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
    ResourceAnnotations,
    ResourceSchema,
    Root,
    ToolExecution,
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
from ._otel_client import inject_trace_context, instrument_send_raw
from ._protocol import _METHOD_CANCELLED, _METHOD_DISCOVER, McpClientProtocol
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
        tasks: bool = True,
        url_elicitation: bool = False,
        era: Any = "legacy",
        pin_toolset_digest: str | None = None,
        on_toolset_change: Callable[[str | None, str], Any] | None = None,
        cancel_on_cancel: bool = True,
        discover_timeout: float = 2.0,
    ) -> None:
        self._client_info = client_info or Implementation(
            name="lauren-mcp-remote-client", version="1.0.0"
        )
        self._headers = headers or {}
        self._max_retries = max_retries
        self._startup_timeout = startup_timeout
        #: Emit ``notifications/cancelled`` when a caller stops awaiting a request.
        self._cancel_on_cancel = cancel_on_cancel
        self._discover_timeout = discover_timeout
        self._init_features(
            client_info=client_info,
            protocol_version=protocol_version,
            roots=roots,
            progress_handler=progress_handler,
            log_handler=log_handler,
            list_changed_handler=list_changed_handler,
            resource_updated_handler=resource_updated_handler,
            sampling_handler=sampling_handler,
            elicitation_handler=elicitation_handler,
            sampling_tools=sampling_tools,
            tasks=tasks,
            url_elicitation=url_elicitation,
            era=era,
            pin_toolset_digest=pin_toolset_digest,
            on_toolset_change=on_toolset_change,
        )

        # Shared state
        self._pending: dict[int, asyncio.Future[Any]] = {}
        #: Ids an explicit cancel() has already asked the server to stop.
        self._cancelled_ids: set[str | int] = set()
        self._notification_listeners: list[Callable[[JsonRpcNotification], None]] = []
        self._reader_task: asyncio.Task[None] | None = None
        self._next_id: int = 0
        self._initialized: bool = False
        self._retry_count: int = 0
        instrument_send_raw(self)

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
    # Shared: era probe + handshake
    # ------------------------------------------------------------------

    async def _handshake_or_discover(self) -> None:
        """Probe with ``server/discover`` when the era is not pinned, else handshake.

        The probe settles the era on the first frame: a modern server needs no
        ``initialize``, a legacy one costs one ``-32601` (or a bounded timeout) and
        then runs today's handshake unchanged.
        """
        self._list_cache.invalidate()
        if await self._settle_era(self.discover) == "legacy":
            await self._handshake()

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
        """Send a JSON-RPC request and await its response future.

        Two guarantees the plain ``await fut`` did not give: a caller that stops
        waiting tells the server (``notifications/cancelled``) and re-raises
        ``CancelledError`` unchanged, and ``_pending`` is emptied on every path, so a
        cancelled request cannot leak a future or have a late response misdelivered.
        """
        loop = asyncio.get_running_loop()
        req_id = self._next_id
        self._next_id += 1
        fut: asyncio.Future[Any] = loop.create_future()
        self._pending[req_id] = fut
        try:
            await self._send_raw(
                inject_trace_context(
                    {
                        "jsonrpc": "2.0",
                        "method": method,
                        "id": req_id,
                        **(
                            {"params": self._with_meta(params)}
                            if self._needs_meta() or params is not None
                            else {}
                        ),
                    }
                )
            )
            return await fut
        except asyncio.CancelledError:
            # Caller stopped waiting: tell the server, then let the cancellation
            # continue.  Never converted into an McpCallError.
            if getattr(self, "_cancel_on_cancel", True):
                with contextlib.suppress(Exception):
                    await self._send_raw(
                        {
                            "jsonrpc": "2.0",
                            "method": _METHOD_CANCELLED,
                            "params": {"requestId": req_id, "reason": "caller cancelled"},
                        }
                    )
            raise
        finally:
            # A late response finds no future and is dropped by _dispatch_message.
            self._pending.pop(req_id, None)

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
                    execution=(
                        ToolExecution.from_dict(execution)
                        if isinstance(execution := t.get("execution"), dict)
                        else None
                    ),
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
                    title=r.get("title"),
                    icons=r.get("icons"),
                    size=r.get("size"),
                    annotations=(
                        ResourceAnnotations.from_dict(r["annotations"])
                        if isinstance(r.get("annotations"), dict)
                        else None
                    ),
                )
                for r in result.get("resources", [])
            ]

        items = await self._cached_list(
            "resources/list", lambda: self._request("resources/list"), build, force_refresh
        )
        return cast("list[ResourceSchema]", items)

    async def list_resource_templates(self) -> list[dict[str, Any]]:
        result = await self._request("resources/templates/list")
        return list(result.get("resourceTemplates", []))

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

    async def discover(self, *, timeout: float | None = None) -> dict[str, Any] | None:
        """Call ``server/discover``; ``None`` when the server is legacy or too slow.

        Both a ``-32601`` (the method does not exist) and a timeout mean "treat this
        server as legacy": the caller falls back to the ``initialize`` handshake, and
        the connection stays usable.
        """
        try:
            result = await asyncio.wait_for(
                self._request(_METHOD_DISCOVER), timeout or self._discover_timeout
            )
        except (TimeoutError, McpCallError):
            return None
        return result if isinstance(result, dict) else None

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
