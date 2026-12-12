"""Streamable HTTP transport — single-endpoint controller, two request shapes.

Legacy-era peers (``2024-11-05`` .. ``2025-11-25``) use sessions: ``initialize`` mints
``Mcp-Session-Id``, later requests carry it, ``GET`` opens a push channel and
``DELETE`` tears the session down.  *Sessionless* requests carry no session and
touch no process-local state, so any replica can answer any request:

* every modern-era (``2026-07-28``) request, and
* every request to a controller built with ``stateless=True`` (legacy peers on a
  deployment that cannot pin clients to a replica).

:func:`route_request` decides, as a pure function of the message and the headers,
which shape a request gets.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
from collections.abc import AsyncGenerator, Callable, Collection, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from lauren import Scope, controller, delete, get, injectable, post, use_guards
from lauren.sse import EventStream, ServerSentEvent
from lauren.types import ExecutionContext, Headers, Request, Response

from lauren_mcp._era import ProtocolEra, resolve_era, revision_from_meta
from lauren_mcp._mcp_version import SUPPORTED
from lauren_mcp._server._auth import authenticate_bearer, build_challenge, resolve_enforcement
from lauren_mcp._server._binding import CURRENT_BINDING, TransportBinding
from lauren_mcp._server._cancel import handle_cancel, is_cancel_notification
from lauren_mcp._server._discover import SERVER_DISCOVER, ordered_revisions
from lauren_mcp._server._dispatcher import McpDispatcher
from lauren_mcp._server._event_store import EventStore
from lauren_mcp._server._handshake import negotiate_version
from lauren_mcp._server._listen import ListenStream
from lauren_mcp._server._meta_envelope import declares_modern_envelope
from lauren_mcp._server._otel import carrier_from_headers, use_carrier
from lauren_mcp._server._propagate import _apply_server_metadata
from lauren_mcp._server._registry import McpConnectionRegistry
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

_SESSION_HEADER = "mcp-session-id"
_PROTOCOL_HEADER = "mcp-protocol-version"
_CLIENT_RPC_TIMEOUT = 120.0

#: Methods that may arrive before (or instead of) a settled protocol version, so the
#: ``Mcp-Protocol-Version`` header is not validated for them.
_HEADER_EXEMPT_METHODS = frozenset({"initialize", SERVER_DISCOVER})

_session_with_modern_warned = False


@dataclass(frozen=True, slots=True)
class RequestRoute:
    """How the transport serves one request."""

    era: ProtocolEra
    #: True when no session is read, minted or required for this request.
    sessionless: bool
    #: Why: ``"stateless-server"``, ``"modern-era"``, ``"discover"``, ``"modern-envelope"``
    #: or ``"session"`` (the legacy, session-bound shape).
    reason: str


def route_request(
    msg: object | None,
    headers: Mapping[str, str],
    *,
    served: Collection[str] = SUPPORTED,
    stateless: bool = False,
) -> RequestRoute:
    """Decide, with no HTTP layer involved, whether a request is served sessionless.

    *msg* is the parsed JSON-RPC message, or ``None`` for ``GET`` / ``DELETE`` (which
    have no body; only the ``Mcp-Protocol-Version`` header can say they are modern).
    A request is sessionless when the controller is ``stateless``, when it is
    modern-era (``_meta`` revision or header, in a revision the server *served*), when
    it is ``server/discover`` (the bootstrap call, needed in every era), or when it
    uses the modern ``_meta`` envelope even if malformed (it gets a precise ``-32602``
    from the dispatcher, not a session ``400``).  Everything else is the legacy,
    session-bound shape and is left exactly as it always was.

    A modern request that also carries ``Mcp-Session-Id`` is still served sessionless:
    the session id is ignored (the caller logs it once).
    """
    params = (
        msg.params if isinstance(msg, JsonRpcRequest) and isinstance(msg.params, dict) else None
    )
    era = resolve_era(params, headers.get(_PROTOCOL_HEADER), served=served)
    if stateless:
        return RequestRoute(era, True, "stateless-server")
    if era is ProtocolEra.MODERN:
        return RequestRoute(era, True, "modern-era")
    if isinstance(msg, JsonRpcRequest) and msg.method == SERVER_DISCOVER:
        return RequestRoute(era, True, "discover")
    if declares_modern_envelope(params):
        return RequestRoute(era, True, "modern-envelope")
    return RequestRoute(era, False, "session")


def check_protocol_header(
    msg: object,
    headers: Mapping[str, str],
    *,
    served: Collection[str] = SUPPORTED,
) -> JsonRpcErrorResponse | None:
    """Validate ``Mcp-Protocol-Version`` on a sessionless request; ``None`` when fine.

    There is no session to remember the negotiated revision, so the header (and the
    modern ``_meta`` envelope) is the only record of it.  An absent header is fine
    (the spec's default applies).  A header naming a revision this server does not
    serve, or one that disagrees with the revision in ``_meta``, is a client error
    (``400``).  ``initialize`` and ``server/discover`` are exempt: they exist to
    settle or reveal the revision.
    """
    header = headers.get(_PROTOCOL_HEADER)
    if not header:
        return None
    if isinstance(msg, JsonRpcRequest) and msg.method in _HEADER_EXEMPT_METHODS:
        return None
    request_id = msg.id if isinstance(msg, JsonRpcRequest) else None
    supported = {"supported": ordered_revisions(served)}
    if header not in served:
        return build_error_response(
            request_id,
            McpErrorCode.UNSUPPORTED_PROTOCOL_VERSION,
            f"Unsupported {_PROTOCOL_HEADER} header",
            data=supported,
        )
    params = (
        msg.params if isinstance(msg, JsonRpcRequest) and isinstance(msg.params, dict) else None
    )
    declared = revision_from_meta(params)
    if declared is not None and declared != header:
        return build_error_response(
            request_id,
            McpErrorCode.HEADER_MISMATCH,
            f"{_PROTOCOL_HEADER} header does not match the _meta protocolVersion",
            data=supported,
        )
    return None


def _note_session_with_modern(request: Request) -> None:
    """Log, once per process, that a modern request carried a (now ignored) session id."""
    global _session_with_modern_warned  # noqa: PLW0603
    if _session_with_modern_warned or not request.headers.get(_SESSION_HEADER):
        return
    _session_with_modern_warned = True
    _logger.warning(
        "A 2026-07-28 request carried %s; the header is ignored (sessions do not exist in "
        "that revision) and the request is served sessionless. Logged once per process.",
        _SESSION_HEADER,
    )


@dataclass
class StreamableSession:
    """State for one Streamable HTTP session."""

    session_id: str
    protocol_version: str
    client_capabilities: ClientCapabilities | None = None
    initialized: bool = False
    #: Queue feeding the optional GET push channel.
    push_queue: asyncio.Queue[str | None] = field(default_factory=asyncio.Queue)
    #: Server-initiated RPCs awaiting a client response (via a later POST).
    pending_client_rpcs: dict[str, asyncio.Future[Any]] = field(default_factory=dict)
    next_srv_id: int = 0
    #: Counter for SSE event IDs on the GET push channel.
    next_event_id: int = 0


@injectable(scope=Scope.SINGLETON)
class StreamableSessionStore:
    """SINGLETON store of live Streamable HTTP sessions."""

    def __init__(self) -> None:
        self._sessions: dict[str, StreamableSession] = {}

    def create(self, protocol_version: str) -> StreamableSession:
        session_id = secrets.token_urlsafe(16)
        session = StreamableSession(session_id=session_id, protocol_version=protocol_version)
        self._sessions[session_id] = session
        return session

    def get(self, session_id: str) -> StreamableSession | None:
        return self._sessions.get(session_id)

    def remove(self, session_id: str) -> None:
        session = self._sessions.pop(session_id, None)
        if session is not None:
            session.push_queue.put_nowait(None)
            for fut in session.pending_client_rpcs.values():
                if not fut.done():
                    fut.set_exception(RuntimeError("Session terminated"))


def _json_response(
    payload: str, status: int = 200, headers: list[tuple[str, str]] | None = None
) -> Response:
    all_headers = [("content-type", "application/json"), *(headers or [])]
    return Response(body=payload.encode(), status=status, headers=Headers(all_headers))


#: HTTP status each JSON-RPC error code carries when the response is a whole HTTP
#: body.  The published schema pins only these: ``HEADER_MISMATCH`` (-32020),
#: ``MISSING_REQUIRED_CLIENT_CAPABILITY`` (-32021) and
#: ``UNSUPPORTED_PROTOCOL_VERSION`` (-32022) MUST be ``400``, and a method the server
#: does not implement (``METHOD_NOT_FOUND``, -32601) is ``404``.  Anything else,
#: ``-32602`` included, is left at ``200``: JSON-RPC is transport-agnostic about it.
_HTTP_STATUS: dict[int, int] = {
    McpErrorCode.HEADER_MISMATCH: 400,
    McpErrorCode.MISSING_REQUIRED_CLIENT_CAPABILITY: 400,
    McpErrorCode.UNSUPPORTED_PROTOCOL_VERSION: 400,
    McpErrorCode.METHOD_NOT_FOUND: 404,
}


def status_for(response: JsonRpcResponse | JsonRpcErrorResponse) -> int:
    """The HTTP status a whole JSON-RPC response carries over Streamable HTTP.

    This is the only place the mapping lives, so every POST branch that returns a
    response as an HTTP body agrees.  It applies to this transport only: stdio and
    WebSocket have no status, and a JSON-RPC error written as a frame *inside* an
    already-open SSE stream cannot change the status the stream was opened with.
    """
    if not isinstance(response, JsonRpcErrorResponse):
        return 200
    return _HTTP_STATUS.get(response.error.code, 200)


def _sessionless_refusal(verb: str, route: RequestRoute) -> Response:
    """``405`` for ``GET`` / ``DELETE`` on a sessionless request (nothing to open or close)."""
    if route.era is ProtocolEra.MODERN:
        what = (
            "GET push channel was removed in 2026-07-28; its replacement is the "
            "'subscriptions/listen' request (POST it with Accept: text/event-stream)"
            if verb == "GET"
            else "DELETE is not supported in 2026-07-28: there is no session to tear down"
        )
    else:
        what = f"{verb} is not supported in stateless mode"
    return Response(
        body=json.dumps({"error": what}).encode(),
        status=405,
        headers=Headers([("content-type", "application/json"), ("allow", "POST")]),
    )


#: Synthetic connection key for sessionless requests, shared by every peer of a
#: stateless server (there is no session to scope a cancel to).
_STATELESS_CONNECTION = "stateless"

_UNAUTHORIZED_BODY = json.dumps({"error": "unauthorized"})


def _challenge_response(decision: Any, policy: Any) -> Response:
    """A ``401``/``403`` carrying the RFC 6750 ``WWW-Authenticate`` challenge.

    The body is a fixed string: nothing from the request or the token is reflected.
    """
    return _json_response(
        _UNAUTHORIZED_BODY,
        status=decision.status,
        headers=[
            ("www-authenticate", build_challenge(decision, policy)),
            ("cache-control", "no-store"),
        ],
    )


async def _watch_disconnect(request: Request, stream: ListenStream) -> None:
    """Close *stream* when the client goes away.

    The generator that writes the stream is parked on an empty queue, so it would not
    notice a closed connection until the next frame (ASGI servers drop writes to a dead
    peer silently).  The request body is already consumed, so ``receive()`` now blocks
    until the server reports ``http.disconnect``.
    """
    receive = getattr(request, "_receive", None)
    if receive is None:
        return
    try:
        while True:
            message = await receive()
            if message.get("type") == "http.disconnect":
                stream.close("disconnected")
                return
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001
        _logger.debug("subscriptions/listen: disconnect watcher stopped", exc_info=True)


def _accepts_sse(request: Request) -> bool:
    accept = request.headers.get("accept") or ""
    return "text/event-stream" in accept


async def _listen_events(
    request: Request, stream: ListenStream
) -> AsyncGenerator[ServerSentEvent, None]:
    """SSE events of one ``subscriptions/listen`` stream.

    No ``id:`` is ever set: the revision that introduced this stream removed SSE
    resumability, so there is nothing a client could resume from.  Whatever ends the
    iteration (the stream ending, the client leaving, a cancelled response task) runs
    the ``finally``: the disconnect watcher is cancelled and the stream's own
    generator is closed, which unregisters it from the hub.
    """
    watcher = asyncio.create_task(_watch_disconnect(request, stream))
    try:
        async with contextlib.aclosing(stream.frames()) as frames:
            async for frame in frames:
                yield ServerSentEvent(event=frame.event, data=frame.data)
    finally:
        watcher.cancel()


def mcp_streamable_http_controller(
    base_path: str,
    *,
    source: Any | None = None,
    stateless: bool = False,
    event_store: EventStore | None = None,
    transport_security: TransportSecuritySettings | None = None,
    transport_security_mode: Literal["enforce", "warn"] = "enforce",
    oauth_settings: Any | None = None,
    toolset_digest_path: str | None = None,
    toolset_digest_getter: Callable[[], tuple[str, int] | None] | None = None,
) -> type:
    """Return a ``@controller(base_path)`` implementing Streamable HTTP.

    Endpoints (all on the single MCP endpoint per the 2025-03-26 spec):

    ``POST <base_path>/``
        Receives one JSON-RPC message.  ``initialize`` creates a session and
        returns the ``mcp-session-id`` header.  Requests return either a
        direct ``application/json`` response or — when the client sends
        ``Accept: text/event-stream`` — an SSE response body carrying any
        notifications generated during the call followed by the final
        response.  Notifications return ``202``.  JSON-RPC *responses* from
        the client resolve pending server-initiated RPCs.

        Modern-era (``2026-07-28``) requests are always served *sessionless*,
        with or without this controller being ``stateless``: no session is read,
        minted or required, and ``initialize`` is not a modern method.  When
        *stateless* is ``True`` legacy-era requests are served sessionless too
        (``initialize`` is answered but mints nothing); a sessionless request
        whose ``Mcp-Protocol-Version`` header names an unserved revision, or
        disagrees with its ``_meta`` revision, is a ``400``.

    ``GET <base_path>/``
        Optional server-push channel: an SSE stream delivering server
        notifications and server-initiated requests for the session.
        ``405`` for a sessionless request (*stateless* controller, or a modern
        ``Mcp-Protocol-Version``): the modern replacement for the channel is the
        ``subscriptions/listen`` request.

    ``DELETE <base_path>/``
        Explicit session teardown.  ``405`` for a sessionless request.

    *event_store* replays missed events on the legacy GET channel (``Last-Event-ID``).
    It is process-local state keyed by session, so it only ever serves legacy
    sessions; sessionless traffic never reaches it (``2026-07-28`` removed SSE
    resumability) and combining it with ``stateless=True`` logs a warning.

    ``GET <base_path>/.well-known/oauth-authorization-server``
        OAuth 2.1 authorization server discovery (RFC 8414).  Only
        available when *oauth_settings* is provided and its
        ``authorization_server_metadata`` field is set.

    ``GET <base_path>/.well-known/oauth-protected-resource``
        OAuth 2.1 protected resource discovery (RFC 9728).  Only
        available when *oauth_settings* is provided and its
        ``protected_resource_metadata`` field is set.

    **Token enforcement (opt-in).**  When *oauth_settings* carries both a
    ``verifier`` and a ``resource_policy`` (see :class:`lauren_mcp.OAuthSettings`),
    every ``POST``, ``GET`` and ``DELETE`` on the MCP endpoint must present a bearer
    token that the verifier authenticates and whose ``aud`` / RFC 8707 ``resource``
    names this server; otherwise the response is ``401`` (``403`` for insufficient
    scope) with a ``WWW-Authenticate`` challenge, *before* the request body is read.
    The two ``.well-known`` discovery endpoints stay unauthenticated.  With neither set,
    nothing is read or checked and behaviour is unchanged.
    """
    if stateless and event_store is not None:
        _logger.warning(
            "event_store is ignored with stateless=True: a stateless endpoint has no "
            "GET channel, so there is nothing to replay."
        )
    # Capture OAuth metadata from settings for use in handlers
    _oauth_as_meta = (
        None if oauth_settings is None else oauth_settings.authorization_server_metadata
    )
    _oauth_pr_meta = None if oauth_settings is None else oauth_settings.protected_resource_metadata
    # ``None`` = no enforcement.  Raises ValueError for a half-configured pair here,
    # at construction, not on the first request.
    _enforcement = resolve_enforcement(oauth_settings)

    async def _authorize_with_expiry(request: Request) -> tuple[Response | None, float | None]:
        """Authorise *request*: ``(challenge, None)`` when refused, else ``(None, exp)``.

        *exp* is the token's expiry (epoch seconds) when it has one, so a long-lived
        stream can end when the token that opened it expires.
        """
        if _enforcement is None:
            return None, None
        verifier, policy = _enforcement
        decision = await authenticate_bearer(request.headers.get("authorization"), verifier, policy)
        if not decision.allowed:
            return _challenge_response(decision, policy), None
        exp = decision.claims.get("exp") if decision.claims is not None else None
        valid = isinstance(exp, (int, float)) and not isinstance(exp, bool)
        return None, float(exp) if valid else None  # type: ignore[arg-type]

    async def _authorize(request: Request) -> Response | None:
        """Return a challenge response when the request is not authorised, else ``None``."""
        return (await _authorize_with_expiry(request))[0]

    @controller(base_path)
    class McpStreamableController:
        """MCP Streamable HTTP transport controller."""

        def __init__(
            self,
            dispatcher: McpDispatcher,
            sessions: StreamableSessionStore,
            registry: McpConnectionRegistry,
            subscriptions: ResourceSubscriptionManager,
        ) -> None:
            self._dispatcher = dispatcher
            self._sessions = sessions
            self._registry = registry
            self._subscriptions = subscriptions

        # --------------------------------------------------------------
        # POST — the main MCP endpoint
        # --------------------------------------------------------------

        @post("/")
        async def handle_post(
            self, request: Request, execution_context: ExecutionContext
        ) -> Response | EventStream:
            # Authenticate before the body is read, so an unauthenticated caller
            # never reaches the JSON-RPC parser.
            denied, token_expires_at = await _authorize_with_expiry(request)
            if denied is not None:
                return denied
            try:
                raw_body = await request.body()
                msg = parse_message(raw_body)
            except McpParseError as exc:
                err = build_error_response(None, McpErrorCode.PARSE_ERROR, str(exc))
                return _json_response(err.to_json(), status=400)
            except Exception as exc:  # noqa: BLE001
                err = build_error_response(
                    None, McpErrorCode.INTERNAL_ERROR, f"Could not read request body: {exc}"
                )
                return _json_response(err.to_json(), status=400)

            route = route_request(
                msg,
                request.headers,
                served=self._dispatcher.served_revisions,
                stateless=stateless,
            )
            if route.sessionless:
                if route.era is ProtocolEra.MODERN and not stateless:
                    _note_session_with_modern(request)
                header_error = check_protocol_header(
                    msg, request.headers, served=self._dispatcher.served_revisions
                )
                if header_error is not None:
                    return _json_response(header_error.to_json(), status=400)
                return await self._handle_stateless(
                    request,
                    msg,
                    execution_context=execution_context,
                    era=route.era,
                    token_expires_at=token_expires_at,
                )

            # --- Client responses to server-initiated RPCs ---
            if isinstance(msg, (JsonRpcResponse, JsonRpcErrorResponse)):
                session = self._require_session(request)
                if isinstance(session, Response):
                    return session
                fut = session.pending_client_rpcs.get(str(msg.id))
                if fut is not None and not fut.done():
                    if isinstance(msg, JsonRpcResponse):
                        fut.set_result(msg.result)
                    else:
                        fut.set_exception(
                            RuntimeError(
                                f"Client RPC failed ({msg.error.code}): {msg.error.message}"
                            )
                        )
                return Response(body=b"", status=202)

            # --- Notifications ---
            if isinstance(msg, JsonRpcNotification):
                session = self._require_session(request)
                if isinstance(session, Response):
                    return session
                if msg.method == "notifications/initialized":
                    session.initialized = True
                elif is_cancel_notification(msg.method):
                    handle_cancel(
                        self._dispatcher,
                        msg.method,
                        msg.params,
                        connection=session.session_id,
                    )
                return Response(body=b"", status=202)

            # --- Requests ---
            if isinstance(msg, JsonRpcRequest):
                if msg.method == "initialize":
                    return await self._handle_initialize(request, msg)
                session = self._require_session(request)
                if isinstance(session, Response):
                    return session
                return await self._dispatch_request(
                    request, msg, session, execution_context=execution_context
                )

            err = build_error_response(None, McpErrorCode.INVALID_REQUEST, "Unsupported message")
            return _json_response(err.to_json(), status=400)

        async def _handle_stateless(
            self,
            request: Request,
            msg: Any,
            *,
            execution_context: ExecutionContext | None = None,
            era: ProtocolEra | None = None,
            token_expires_at: float | None = None,
        ) -> Response | EventStream:
            """Process a single JSON-RPC message with no session state.

            Used for ``stateless=True`` servers and for modern-era peers, which
            never carry ``Mcp-Session-Id``.  No session header is minted.
            """

            # Notifications in stateless mode: accept and discard.
            if isinstance(msg, JsonRpcNotification):
                if is_cancel_notification(msg.method):
                    handle_cancel(
                        self._dispatcher,
                        msg.method,
                        msg.params,
                        connection=_STATELESS_CONNECTION,
                    )
                return Response(body=b"", status=202)

            # Client response frames in stateless mode: unexpected, discard.
            if isinstance(msg, (JsonRpcResponse, JsonRpcErrorResponse)):
                return Response(body=b"", status=202)

            if not isinstance(msg, JsonRpcRequest):
                err = build_error_response(
                    None, McpErrorCode.INVALID_REQUEST, "Unsupported message"
                )
                return _json_response(err.to_json(), status=400)

            # ``subscriptions/listen`` (modern only) answers with a stream that outlives
            # the request.  A legacy peer never reaches this branch: its call falls
            # through to ``dispatch``, which has no such method (``-32601``).
            if era is ProtocolEra.MODERN and self._dispatcher.has_stream(msg.method):
                return await self._handle_listen(request, msg, token_expires_at)

            # Build a per-request binding with a local queue for notifications.
            local_queue: asyncio.Queue[str] = asyncio.Queue()
            # Only pass an explicit era for modern peers: legacy dispatch is
            # byte-for-byte the call it always was.
            era_kw: dict[str, Any] = {"era": era} if era is ProtocolEra.MODERN else {}

            async def _send_notification(payload: dict[str, Any]) -> None:
                await local_queue.put(json.dumps(payload))

            async def _client_rpc_unavailable(method: str, params: dict[str, Any]) -> Any:
                raise RuntimeError(
                    "Stateless mode does not support server-to-client requests "
                    f"(attempted: {method!r})"
                )

            binding = TransportBinding(
                headers=request.headers,
                execution_context=execution_context or ExecutionContext(request=request),
                session_id=None,
                # Sessionless requests share one synthetic connection: there is no
                # session to scope a cancel to, and a stateless cancel can only reach
                # a request running in this same process anyway.
                subscription_key=_STATELESS_CONNECTION,
                send_notification=_send_notification,
                client_rpc=_client_rpc_unavailable,
                client_capabilities=None,
            )

            if not _accepts_sse(request):
                # Plain JSON: dispatch, return response; notifications silently dropped
                # (no push channel in stateless mode).
                token = CURRENT_BINDING.set(binding)
                try:
                    with use_carrier(carrier_from_headers(request.headers)):
                        response = await self._dispatcher.dispatch(msg, **era_kw)
                finally:
                    CURRENT_BINDING.reset(token)
                if self._dispatcher.was_peer_cancelled(msg.id, _STATELESS_CONNECTION):
                    return Response(body=b"", status=202)
                return _json_response(response.to_json(), status=status_for(response))

            # SSE: buffer notifications and return them before the final response.
            async def _run() -> str:
                tok = CURRENT_BINDING.set(binding)
                try:
                    with use_carrier(carrier_from_headers(request.headers)):
                        resp = await self._dispatcher.dispatch(msg, **era_kw)
                finally:
                    CURRENT_BINDING.reset(tok)
                return resp.to_json()

            dispatch_task: asyncio.Task[str] = asyncio.create_task(_run())

            async def _stateless_generator() -> AsyncGenerator[ServerSentEvent, None]:
                try:
                    while True:
                        queue_get: asyncio.Task[str] = asyncio.create_task(local_queue.get())
                        done, _ = await asyncio.wait(
                            {queue_get, dispatch_task},
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        if queue_get in done:
                            yield ServerSentEvent(event="message", data=queue_get.result())
                            continue
                        queue_get.cancel()
                        while not local_queue.empty():
                            yield ServerSentEvent(event="message", data=local_queue.get_nowait())
                        if self._dispatcher.was_peer_cancelled(msg.id, _STATELESS_CONNECTION):
                            break  # peer cancelled: no response frame
                        yield ServerSentEvent(event="message", data=dispatch_task.result())
                        break
                except asyncio.CancelledError:
                    dispatch_task.cancel()
                    raise

            return EventStream(_stateless_generator())

        async def _handle_listen(
            self, request: Request, msg: JsonRpcRequest, token_expires_at: float | None
        ) -> Response | EventStream:
            """Open a ``subscriptions/listen`` stream.

            Authorization and the transport-security guard have already run (the guard
            wraps the controller; ``handle_post`` authorises before reading the body), so
            nothing here is reachable by an unauthenticated caller.  The stream is only
            built after the request validated, and it registers with the hub when the
            response starts being written, so a response that never starts holds nothing.
            """
            if not _accepts_sse(request):
                return _json_response(
                    json.dumps(
                        {"error": "subscriptions/listen requires 'Accept: text/event-stream'"}
                    ),
                    status=406,
                )
            hub = self._subscriptions.hub
            if hub.at_capacity():
                return _json_response(
                    json.dumps({"error": "too many open subscriptions/listen streams"}),
                    status=503,
                    headers=[("retry-after", "5")],
                )
            opened = await self._dispatcher.open_stream(msg, era=ProtocolEra.MODERN)
            if isinstance(opened, JsonRpcErrorResponse):
                return _json_response(opened.to_json(), status=status_for(opened))
            opened.expires_at = token_expires_at
            return EventStream(_listen_events(request, opened), keep_alive=hub.config.keep_alive_s)

        async def _handle_initialize(self, request: Request, msg: JsonRpcRequest) -> Response:
            params = msg.params if isinstance(msg.params, dict) else {}
            client_version = params.get("protocolVersion") or (
                request.headers.get(_PROTOCOL_HEADER) or ""
            )
            version = negotiate_version(client_version, self._dispatcher.served_revisions)
            session = self._sessions.create(version)
            raw_caps = params.get("capabilities") or {}
            session.client_capabilities = ClientCapabilities(
                roots=raw_caps.get("roots"),
                sampling=raw_caps.get("sampling"),
                elicitation=raw_caps.get("elicitation"),
                experimental=raw_caps.get("experimental"),
                extensions=raw_caps.get("extensions"),
            )
            with use_carrier(carrier_from_headers(request.headers)):
                response = await self._dispatcher.dispatch(msg)
            return _json_response(
                response.to_json(),
                status=status_for(response),
                headers=[(_SESSION_HEADER, session.session_id), (_PROTOCOL_HEADER, version)],
            )

        def _require_session(self, request: Request) -> StreamableSession | Response:
            session_id = request.headers.get(_SESSION_HEADER)
            if not session_id:
                return _json_response(
                    json.dumps({"error": f"Missing '{_SESSION_HEADER}' header"}), status=400
                )
            session = self._sessions.get(session_id)
            if session is None:
                return _json_response(
                    json.dumps({"error": f"Unknown session: {session_id!r}"}), status=404
                )
            return session

        def _make_binding(
            self,
            request: Request,
            session: StreamableSession,
            notification_queue: asyncio.Queue[str] | None,
            *,
            execution_context: ExecutionContext | None = None,
        ) -> TransportBinding:
            async def _send_notification(payload: dict[str, Any]) -> None:
                raw = json.dumps(payload)
                if notification_queue is not None:
                    await notification_queue.put(raw)
                else:
                    await session.push_queue.put(raw)

            async def _client_rpc(method: str, params: dict[str, Any]) -> Any:
                req_id = f"srv-{session.next_srv_id}"
                session.next_srv_id += 1
                fut: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
                session.pending_client_rpcs[req_id] = fut
                raw = json.dumps(
                    {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
                )
                try:
                    if notification_queue is not None:
                        await notification_queue.put(raw)
                    else:
                        await session.push_queue.put(raw)
                    return await asyncio.wait_for(fut, timeout=_CLIENT_RPC_TIMEOUT)
                finally:
                    session.pending_client_rpcs.pop(req_id, None)

            return TransportBinding(
                headers=request.headers,
                execution_context=execution_context or ExecutionContext(request=request),
                session_id=session.session_id,
                subscription_key=session.session_id,
                send_notification=_send_notification,
                client_rpc=_client_rpc,
                client_capabilities=session.client_capabilities,
            )

        async def _dispatch_request(
            self,
            request: Request,
            msg: JsonRpcRequest,
            session: StreamableSession,
            *,
            execution_context: ExecutionContext | None = None,
        ) -> Response | EventStream:
            if not _accepts_sse(request):
                # Plain JSON mode: in-flight notifications go to the GET
                # push channel (if open); the response is returned directly.
                binding = self._make_binding(
                    request, session, None, execution_context=execution_context
                )
                token = CURRENT_BINDING.set(binding)
                try:
                    with use_carrier(carrier_from_headers(request.headers)):
                        response = await self._dispatcher.dispatch(msg)
                finally:
                    CURRENT_BINDING.reset(token)
                if self._dispatcher.was_peer_cancelled(msg.id, binding.subscription_key):
                    return Response(body=b"", status=202)
                return _json_response(
                    response.to_json(),
                    status=status_for(response),
                    headers=[(_PROTOCOL_HEADER, session.protocol_version)],
                )

            # SSE mode: notifications generated during the call stream onto
            # the response body, followed by the final response.
            stream_queue: asyncio.Queue[str] = asyncio.Queue()
            binding = self._make_binding(
                request, session, stream_queue, execution_context=execution_context
            )

            async def _run() -> str:
                token = CURRENT_BINDING.set(binding)
                try:
                    with use_carrier(carrier_from_headers(request.headers)):
                        response = await self._dispatcher.dispatch(msg)
                finally:
                    CURRENT_BINDING.reset(token)
                return response.to_json()

            dispatch_task: asyncio.Task[str] = asyncio.create_task(_run())

            async def _generator() -> AsyncGenerator[ServerSentEvent, None]:
                try:
                    while True:
                        queue_get: asyncio.Task[str] = asyncio.create_task(stream_queue.get())
                        done, _ = await asyncio.wait(
                            {queue_get, dispatch_task},
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        if queue_get in done:
                            yield ServerSentEvent(event="message", data=queue_get.result())
                            continue
                        queue_get.cancel()
                        # Dispatch finished — drain any remaining notifications
                        # then emit the final response.
                        while not stream_queue.empty():
                            yield ServerSentEvent(event="message", data=stream_queue.get_nowait())
                        final = dispatch_task.result()
                        if self._dispatcher.was_peer_cancelled(msg.id, binding.subscription_key):
                            break  # peer cancelled: no response frame
                        yield ServerSentEvent(event="message", data=final)
                        break
                except asyncio.CancelledError:
                    dispatch_task.cancel()
                    raise

            return EventStream(_generator())

        # --------------------------------------------------------------
        # GET — optional server-push channel
        # --------------------------------------------------------------

        @get("/")
        async def handle_get(self, request: Request) -> Response | EventStream:
            denied = await _authorize(request)
            if denied is not None:
                return denied
            route = route_request(
                None,
                request.headers,
                served=self._dispatcher.served_revisions,
                stateless=stateless,
            )
            if route.sessionless:
                return _sessionless_refusal("GET", route)

            if not _accepts_sse(request):
                return _json_response(
                    json.dumps({"error": "GET requires 'Accept: text/event-stream'"}),
                    status=405,
                )
            session = self._require_session(request)
            if isinstance(session, Response):
                return session

            last_event_id: str | None = request.headers.get("last-event-id")
            queue = session.push_queue

            async def _push(raw: str) -> None:
                await queue.put(raw)

            registry_key = self._registry.register(_push)

            async def _push_generator() -> AsyncGenerator[ServerSentEvent, None]:
                # Replay missed events first if event_store is configured
                if event_store is not None and last_event_id is not None:
                    replayed: list[tuple[str, str]] = []

                    async def _collect(eid: str, data: str) -> None:
                        replayed.append((eid, data))

                    await event_store.replay_events_after(
                        session.session_id, last_event_id, _collect
                    )
                    for eid, data in replayed:
                        yield ServerSentEvent(event="message", data=data, id=eid)

                # Normal queue-drain loop (with event ID assignment if event_store set)
                try:
                    while True:
                        payload = await queue.get()
                        if payload is None:
                            break
                        if event_store is not None:
                            eid = f"{session.session_id}:{session.next_event_id}"
                            session.next_event_id += 1
                            await event_store.store_event(session.session_id, eid, payload)
                            yield ServerSentEvent(event="message", data=payload, id=eid)
                        else:
                            yield ServerSentEvent(event="message", data=payload)
                finally:
                    self._registry.unregister(registry_key)
                    if event_store is not None:
                        pass  # session eviction handled by StreamableSessionStore.remove

            return EventStream(_push_generator())

        # --------------------------------------------------------------
        # DELETE — explicit session teardown
        # --------------------------------------------------------------

        if toolset_digest_path is not None:
            digest_route = toolset_digest_path.removeprefix(base_path).lstrip("/")

            @get("/" + digest_route)
            async def handle_toolset_digest(self, request: Request) -> Response:
                denied = await _authorize(request)
                if denied is not None:
                    return denied
                current = toolset_digest_getter() if toolset_digest_getter is not None else None
                if current is None:
                    return Response(body=b"", status=404)
                digest, tool_count = current
                return _json_response(
                    json.dumps({"digest": digest, "toolCount": tool_count}),
                    headers=[("cache-control", "no-store")],
                )

        @delete("/")
        async def handle_delete(self, request: Request) -> Response:
            denied = await _authorize(request)
            if denied is not None:
                return denied
            route = route_request(
                None,
                request.headers,
                served=self._dispatcher.served_revisions,
                stateless=stateless,
            )
            if route.sessionless:
                return _sessionless_refusal("DELETE", route)

            session_id = request.headers.get(_SESSION_HEADER)
            if not session_id:
                return _json_response(
                    json.dumps({"error": f"Missing '{_SESSION_HEADER}' header"}), status=400
                )
            self._sessions.remove(session_id)
            self._subscriptions.unsubscribe_all(session_id)
            return Response(body=b"", status=204)

        # --------------------------------------------------------------
        # OAuth 2.1 discovery endpoints (unauthenticated)
        # These are only active when oauth_settings is provided.
        # --------------------------------------------------------------

        @get("/.well-known/oauth-authorization-server")
        async def oauth_authorization_server(self, request: Request) -> Response:
            if _oauth_as_meta is None:
                return Response(body=b"", status=404)
            body = json.dumps(_oauth_as_meta.to_dict()).encode()
            return Response(
                body=body,
                status=200,
                headers=Headers([("content-type", "application/json")]),
            )

        @get("/.well-known/oauth-protected-resource")
        async def oauth_protected_resource(self, request: Request) -> Response:
            if _oauth_pr_meta is None:
                return Response(body=b"", status=404)
            body = json.dumps(_oauth_pr_meta.to_dict()).encode()
            return Response(
                body=body,
                status=200,
                headers=Headers([("content-type", "application/json")]),
            )

    McpStreamableController.__name__ = "McpStreamableController"
    McpStreamableController.__qualname__ = (
        f"mcp_streamable_http_controller.<locals>.McpStreamableController[{base_path}]"
    )

    if source is not None:
        _apply_server_metadata(source, McpStreamableController)

    # Apply transport security guard if configured.
    if transport_security is not None:
        _guard = McpTransportSecurityGuard()
        _guard.configure(transport_security, mode=transport_security_mode)
        _ts = transport_security

        class _BoundTransportSecurityGuard:
            async def can_activate(self, ctx: ExecutionContext) -> bool:
                return await _guard.can_activate(ctx)

        McpStreamableController = use_guards(_BoundTransportSecurityGuard)(McpStreamableController)  # type: ignore[misc]

    return McpStreamableController
