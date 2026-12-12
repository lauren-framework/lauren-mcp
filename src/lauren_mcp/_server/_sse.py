"""HTTP + SSE transport controller factory for MCP over Server-Sent Events."""

from __future__ import annotations

import json
import logging
import secrets
from collections.abc import AsyncGenerator
from typing import Any, Literal

from lauren import (
    controller,
    get,
    post,
    use_guards,
    use_interceptors,
    use_middlewares,
)
from lauren.sse import EventStream, ServerSentEvent
from lauren.types import ExecutionContext, Headers, Request, Response

from lauren_mcp._server._binding import CURRENT_BINDING, TransportBinding
from lauren_mcp._server._cancel import handle_cancel, is_cancel_notification
from lauren_mcp._server._dispatcher import McpDispatcher
from lauren_mcp._server._meta_envelope import parse_client_capabilities
from lauren_mcp._server._otel import carrier_from_headers, use_carrier
from lauren_mcp._server._propagate import _apply_server_metadata
from lauren_mcp._server._registry import McpConnectionRegistry
from lauren_mcp._server._session import SseSessionStore
from lauren_mcp._server._subscriptions import ResourceSubscriptionManager
from lauren_mcp._server._transport_security import (
    McpTransportSecurityGuard,
    TransportSecuritySettings,
)
from lauren_mcp._types import (
    ClientCapabilities,
    JsonRpcErrorResponse,
    JsonRpcNotification,
    JsonRpcRequest,
    JsonRpcResponse,
    McpErrorCode,
    McpParseError,
    build_error_response,
    parse_message,
)

_logger = logging.getLogger(__name__)

# Header name carrying the SSE session token
_SESSION_HEADER = "mcp-session-id"


def mcp_http_sse_controller(
    base_path: str,
    *,
    source: Any | None = None,
    guard_classes: tuple[type, ...] = (),
    interceptor_classes: tuple[type, ...] = (),
    middleware_classes: tuple[type, ...] = (),
    transport_security: TransportSecuritySettings | None = None,
    transport_security_mode: Literal["enforce", "warn"] = "enforce",
) -> type:
    """Return a ``@controller(base_path)`` class implementing the MCP HTTP+SSE transport.

    The returned controller exposes two endpoints:

    ``GET  <base_path>/sse``
        Opens the SSE stream for a new client.  Generates a ``session_id``,
        yields an ``endpoint`` event carrying that id, then blocks on the
        session queue — forwarding each enqueued payload as a ``message``
        event until the sentinel ``None`` is received or the client
        disconnects.

    ``POST <base_path>/``
        Receives a JSON-RPC message from the client, identified by the
        ``mcp-session-id`` header.  Notifications are handled locally;
        requests are dispatched and the serialised response is put onto the
        session queue so the SSE stream delivers it asynchronously.
        Always returns ``202 Accepted``.

    Parameters
    ----------
    base_path:
        URL prefix for both endpoints (e.g. ``"/mcp"``).
    source:
        Source class (typically the ``@mcp_server``-decorated class) whose
        Lauren ``@use_*`` metadata is propagated onto the generated
        controller via :func:`~lauren.propagate_metadata`.  Covers guards,
        interceptors, middlewares, exception handlers, encoder, and user
        metadata.  When *source* is provided, *guard_classes*,
        *interceptor_classes*, and *middleware_classes* are ignored.
    guard_classes:
        Explicit guard classes — used only when *source* is ``None``.
    interceptor_classes:
        Explicit interceptor classes — used only when *source* is ``None``.
    middleware_classes:
        Explicit middleware classes — used only when *source* is ``None``.
    """

    @controller(base_path)
    class McpSseController:
        """MCP HTTP + SSE transport controller."""

        def __init__(
            self,
            dispatcher: McpDispatcher,
            sessions: SseSessionStore,
            registry: McpConnectionRegistry,
            subscriptions: ResourceSubscriptionManager,
        ) -> None:
            self._dispatcher = dispatcher
            self._sessions = sessions
            self._registry = registry
            self._subscriptions = subscriptions
            #: ``initialize`` capabilities per session.  Legacy requests carry no
            #: ``_meta`` envelope, so this is the only record of what the peer
            #: negotiated (e.g. ``capabilities.tasks``).
            self._client_caps: dict[str, ClientCapabilities] = {}

        @get("/sse")
        async def open_stream(self, request: Request) -> EventStream:
            """Open a new SSE stream and return the session endpoint event."""
            session_id = secrets.token_urlsafe(16)
            queue = self._sessions.create(session_id)

            async def _push(raw: str) -> None:
                await queue.put(raw)

            registry_key = self._registry.register(_push)

            async def _generator() -> AsyncGenerator[ServerSentEvent, None]:
                try:
                    # First event: tell the client its session id so it can
                    # address subsequent POST requests.
                    yield ServerSentEvent(
                        event="endpoint",
                        data=json.dumps({"session_id": session_id}),
                    )
                    while True:
                        payload = await queue.get()
                        if payload is None:
                            # Sentinel — server is closing the stream.
                            break
                        yield ServerSentEvent(event="message", data=payload)
                finally:
                    self._registry.unregister(registry_key)
                    self._subscriptions.unsubscribe_all(session_id)
                    self._sessions.remove(session_id)
                    self._client_caps.pop(session_id, None)

            return EventStream(_generator())

        @post("/")
        async def handle_rpc(
            self, request: Request, execution_context: ExecutionContext
        ) -> Response:
            """Handle an inbound JSON-RPC message from the MCP client.

            Reads the ``mcp-session-id`` header to locate the correct SSE
            queue, then:

            * Notifications are handled locally (no queue write needed).
            * Requests are dispatched asynchronously; the serialised
              response is pushed onto the session queue so the open SSE
              stream delivers it to the client.

            Always returns ``202 Accepted`` — the actual response travels
            over the SSE channel.
            """
            session_id: str | None = request.headers.get(_SESSION_HEADER)
            if not session_id:
                return Response(
                    body=json.dumps({"error": f"Missing '{_SESSION_HEADER}' header"}).encode(),
                    status=400,
                    headers=Headers([("content-type", "application/json")]),
                )

            queue = self._sessions.get(session_id)
            if queue is None:
                return Response(
                    body=json.dumps({"error": f"Unknown session: {session_id!r}"}).encode(),
                    status=404,
                    headers=Headers([("content-type", "application/json")]),
                )

            # Read and parse the request body.
            try:
                raw_body = await request.body()
                msg = parse_message(raw_body)
            except McpParseError as exc:
                err = build_error_response(
                    id=None,
                    code=McpErrorCode.PARSE_ERROR,
                    message=str(exc),
                )
                await queue.put(err.to_json())
                return Response(body=b"", status=202)
            except Exception as exc:  # noqa: BLE001
                _logger.exception("MCP SSE: error reading/parsing request body")
                err = build_error_response(
                    id=None,
                    code=McpErrorCode.INTERNAL_ERROR,
                    message=f"Could not read request body: {exc}",
                )
                await queue.put(err.to_json())
                return Response(body=b"", status=202)

            # Notifications do not generate a response.
            if isinstance(msg, JsonRpcNotification):
                if is_cancel_notification(msg.method):
                    # Cancellation is scoped to this SseSessionStore session.
                    handle_cancel(self._dispatcher, msg.method, msg.params, connection=session_id)
                else:
                    _logger.debug(
                        "MCP SSE: received notification method=%r session=%s",
                        msg.method,
                        session_id,
                    )
                return Response(body=b"", status=202)

            if isinstance(msg, JsonRpcRequest):
                if msg.method == "initialize":
                    params = msg.params if isinstance(msg.params, dict) else {}
                    caps = parse_client_capabilities(params.get("capabilities"))
                    if caps is not None:
                        self._client_caps[session_id] = caps

                async def _send_notification(payload: dict[str, Any]) -> None:
                    await queue.put(json.dumps(payload))

                binding = TransportBinding(
                    headers=request.headers,
                    execution_context=execution_context,
                    session_id=session_id,
                    subscription_key=session_id,
                    send_notification=_send_notification,
                    # Legacy SSE cannot carry server-to-client requests, so
                    # sampling / elicitation are unavailable on this transport.
                    client_rpc=None,
                    client_capabilities=self._client_caps.get(session_id),
                )
                token = CURRENT_BINDING.set(binding)
                try:
                    with use_carrier(carrier_from_headers(request.headers)):
                        response: (
                            JsonRpcResponse | JsonRpcErrorResponse
                        ) = await self._dispatcher.dispatch(msg)
                finally:
                    CURRENT_BINDING.reset(token)
                if self._dispatcher.was_peer_cancelled(msg.id, session_id):
                    return Response(body=b"", status=202)
                await queue.put(response.to_json())
                return Response(body=b"", status=202)

            # Received a response frame from the client — unexpected, ignore.
            _logger.warning(
                "MCP SSE: client sent a response frame (unexpected), session=%s",
                session_id,
            )
            return Response(body=b"", status=202)

    McpSseController.__name__ = "McpSseController"
    McpSseController.__qualname__ = (
        f"mcp_http_sse_controller.<locals>.McpSseController[{base_path}]"
    )

    # Apply Lauren cross-cutting metadata.  Because McpSseController is a
    # real Lauren @controller, the HTTP pipeline processes these natively —
    # guards run per-request, interceptors wrap handlers, encoder overrides
    # the app-level encoder for all SSE/POST routes, etc.
    controller_cls: type = McpSseController
    if source is not None:
        _apply_server_metadata(source, controller_cls)
    else:
        # Legacy explicit params — kept for backward compatibility.
        if middleware_classes:
            controller_cls = use_middlewares(*middleware_classes)(controller_cls)
        if guard_classes:
            controller_cls = use_guards(*guard_classes)(controller_cls)
        if interceptor_classes:
            controller_cls = use_interceptors(*interceptor_classes)(controller_cls)

    # Apply transport security guard if configured.
    if transport_security is not None:
        _guard = McpTransportSecurityGuard()
        _guard.configure(transport_security, mode=transport_security_mode)

        class _BoundSseTransportSecurityGuard:
            async def can_activate(self, ctx: ExecutionContext) -> bool:
                return await _guard.can_activate(ctx)

        controller_cls = use_guards(_BoundSseTransportSecurityGuard)(controller_cls)

    return controller_cls
