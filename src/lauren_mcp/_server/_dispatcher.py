"""MCP request dispatcher — routes JSON-RPC requests to registered handlers."""

from __future__ import annotations

import asyncio
import contextvars
import logging
from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Any, cast

from lauren import Scope, injectable, post_construct

from lauren_mcp._era import MODERN_REMOVED_METHODS, ProtocolEra, resolve_era
from lauren_mcp._mcp_version import SUPPORTED
from lauren_mcp._server._binding import CURRENT_BINDING
from lauren_mcp._server._cancel import UNCANCELLABLE_METHODS
from lauren_mcp._server._discover import SERVER_DISCOVER, ordered_revisions
from lauren_mcp._server._envelope import EnvelopePolicy, stamp_result
from lauren_mcp._server._meta_envelope import (
    META_PROTOCOL_VERSION,
    RequestMeta,
    RequestMetaError,
    _current_meta,
    parse_request_meta,
)
from lauren_mcp._types import (
    JsonRpcErrorResponse,
    JsonRpcRequest,
    JsonRpcResponse,
    McpErrorCode,
    build_error_response,
)

if TYPE_CHECKING:
    from lauren_mcp._server._listen import ListenStream

logger = logging.getLogger(__name__)


class McpMissingClientCapability(RuntimeError):
    """A request needs a client capability the client did not declare (-32021)."""

    def __init__(self, cause: BaseException) -> None:
        super().__init__(str(cause) or type(cause).__name__)
        self.required_capabilities = getattr(cause, "required_capabilities", {})


_MISSING_CAPABILITY = (McpMissingClientCapability,)


class _NullExtensions:
    """Stand-in before a registrar attaches the real registry."""

    def owner_of(self, method: str) -> str | None:
        return None

    def is_negotiated(self, extension_id: str) -> bool:
        return False

    def observe_client(self, extensions: Any) -> None:
        return None


_NULL_EXTENSIONS = _NullExtensions()

#: Id of the request whose handler task is running (inherited by the handler
#: task), so handlers that only receive ``params`` can register their context
#: for cancellation.
CURRENT_REQUEST_ID: contextvars.ContextVar[str | int | None] = contextvars.ContextVar(
    "lauren_mcp_current_request_id", default=None
)

#: Era of the request whose handler task is running (inherited by the handler
#: task).  Per-task, so interleaved peers never see each other's era.  This is
#: the seam later PRDs (result shaping, MRTR) read via :func:`current_era`.
_ERA: contextvars.ContextVar[ProtocolEra] = contextvars.ContextVar(
    "lauren_mcp_era", default=ProtocolEra.LEGACY
)


def current_era() -> ProtocolEra:
    """Era of the request being handled; ``LEGACY`` outside a request."""
    return _ERA.get()


# Type alias for an async handler: receives the request params dict (or None)
# and returns a plain Python value that will be placed in `result`.
AsyncHandler = Callable[[dict[str, Any] | None], Coroutine[Any, Any, Any]]


#: Opens a stream: receives the request params and the JSON-RPC id, returns the stream.
#: Unlike an :data:`AsyncHandler` (one request, one response) it hands the transport a
#: frame iterator that outlives the call.
StreamHandler = Callable[[dict[str, Any] | None, "str | int"], Coroutine[Any, Any, "ListenStream"]]


class McpInvalidParamsError(Exception):
    """Raised by tool/resource handlers when a parameter fails pipe validation.

    Converted to an ``INVALID_PARAMS`` JSON-RPC error response by the dispatcher
    instead of the default ``INTERNAL_ERROR``.
    """

    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field
        self.message = message


class McpResourceNotFoundError(LookupError):
    """Raised when resources/read targets an unregistered resource URI."""


class McpForbiddenError(RuntimeError):
    """Raised when a per-tool guard rejects a tool/resource/prompt call.

    Converted to an ``INTERNAL_ERROR`` JSON-RPC response with a
    ``data.type = "FORBIDDEN"`` payload by :class:`McpDispatcher`.
    The WebSocket connection or SSE session is *not* closed; only this
    specific call fails.

    Attributes
    ----------
    guard_name:
        ``__name__`` of the guard class that rejected the call, or an
        empty string when the rejection did not come from a named guard.
    """

    def __init__(self, message: str, guard_name: str = "") -> None:
        super().__init__(message)
        self.guard_name = guard_name


@injectable(scope=Scope.SINGLETON)
class McpDispatcher:
    """SINGLETON request dispatcher for MCP JSON-RPC messages.

    Handlers are registered by method name and called asynchronously via
    ``asyncio.Task`` so long-running tool invocations can be cancelled
    individually without blocking the connection loop.

    Built-in ``ping`` handler is registered during ``@post_construct``
    so it is always available regardless of what the application registers.
    """

    def __init__(self) -> None:
        self._handlers: dict[str, AsyncHandler] = {}
        self._stream_handlers: dict[str, StreamHandler] = {}
        #: ``(request id, connection key) -> task``.  The connection key scopes a
        #: cancel to the connection that sent the request: JSON-RPC ids are chosen
        #: by the peer, so two clients may legitimately both use id ``1``, and a
        #: cancel from one must not reach the other's call.
        self._in_flight: dict[tuple[str | int, str | None], asyncio.Task[Any]] = {}
        # Per-request context registry, same key: (request id, connection) -> context.
        # Used by cancel() to set the cooperative cancel_requested event.
        self._contexts: dict[tuple[str | int, str | None], Any] = {}
        # (request id, connection) -> method, so cancel() can refuse uncancellable ones.
        self._method_of: dict[tuple[str | int, str | None], str] = {}
        # Keys cancelled by a peer notification; transports drop their response.
        self._peer_cancelled: set[tuple[str | int, str | None]] = set()
        #: Revisions this dispatcher serves (``for_root(protocol_eras=...)``).
        self.served_revisions: frozenset[str] = SUPPORTED
        #: Extension ownership and negotiation (set by the registrar).
        self.extensions: Any = _NULL_EXTENSIONS
        #: Cache policy advertised on modern list results (set by the registrar).
        #: ``None`` means modern results get ``resultType`` only.
        self.envelope: EnvelopePolicy | None = None
        #: ``{name, version}`` merged into every modern result's ``_meta`` under
        #: ``io.modelcontextprotocol/serverInfo``.  ``None`` advertises nothing.
        self.server_info_meta: dict[str, Any] | None = None

    @post_construct
    def _register_builtins(self) -> None:
        """Register built-in MCP method handlers."""

        async def _ping(params: dict[str, Any] | None) -> dict[str, Any]:
            return {}

        self.register("ping", _ping)

    def register_context(
        self, request_id: str | int, ctx: Any, connection: str | None = None
    ) -> None:
        """Register the tool context for *request_id* so :meth:`cancel` can signal it.

        Called by ``make_tools_call_handler`` after building the
        :class:`~lauren_mcp._server._context.McpToolContext` for a request.
        *connection* must be the same key the dispatcher used for the request
        (``TransportBinding.subscription_key``); it is what stops a cancel from one
        connection reaching another connection's call with the same id.
        """
        self._contexts[(request_id, connection)] = ctx

    def register(self, method: str, handler: AsyncHandler) -> None:
        """Register *handler* for *method*.

        Overwrites any previously registered handler for the same method
        name.  Handlers must be coroutine functions (``async def``).
        """
        self._handlers[method] = handler

    def register_stream(self, method: str, handler: StreamHandler) -> None:
        """Register *handler* for *method*: opens a stream instead of returning a result.

        Stream methods are kept apart from :meth:`register`: ``dispatch`` returns one
        JSON-RPC response, a stream method answers with a frame iterator the transport
        writes for as long as the client stays.  Only :meth:`open_stream` serves them;
        ``dispatch`` answers ``-32601`` for them, which is what a transport with no
        streaming response (stdio, WebSocket, legacy HTTP+SSE) gives its peer.
        """
        self._stream_handlers[method] = handler

    def has_stream(self, method: str) -> bool:
        """True when *method* is registered with :meth:`register_stream`."""
        return method in self._stream_handlers

    def _observe_extensions(self, meta: Any) -> None:
        """Record the peer's extension declarations for *this* request.

        Called unconditionally: an empty or absent declaration must clear the
        previous request's, or one client declaring an extension would make its
        methods routable for the next client that declared nothing.

        A ``2025-11-25`` peer negotiates tasks through ``capabilities.tasks`` rather
        than the ``2026-07-28`` extension map, so that declaration is folded into the
        same view or its ``tasks/*`` requests would answer ``-32601``.  Legacy peers
        state their capabilities once at ``initialize``, so when the per-request
        envelope carries none the binding's copy is used.
        """
        from lauren_mcp._extensions import TASKS_EXTENSION  # noqa: PLC0415

        caps = getattr(meta, "client_capabilities", None)
        if caps is None:
            binding = CURRENT_BINDING.get()
            caps = binding.client_capabilities if binding is not None else None
        extensions = dict(getattr(caps, "extensions", None) or {})
        tasks = getattr(caps, "tasks", None)
        if isinstance(tasks, dict) and TASKS_EXTENSION not in extensions:
            extensions[TASKS_EXTENSION] = {}
        self.extensions.observe_client(extensions or None)

    def _missing_capability(
        self, request: JsonRpcRequest, exc: BaseException
    ) -> JsonRpcErrorResponse:
        """Map "the client cannot do this" onto the spec's -32021.

        The spec's ``MissingRequiredClientCapabilityError`` carries
        ``data.requiredCapabilities``; the example is elicitation, which is exactly the
        case our ``*NotAvailable`` errors describe. Reporting it as a tool failure
        (``isError``) hid a protocol mismatch inside a tool message.
        """
        needed = getattr(exc, "required_capabilities", None) or {"elicitation": {}}
        return build_error_response(
            request.id,
            McpErrorCode.MISSING_REQUIRED_CLIENT_CAPABILITY,
            str(exc) or "This request requires a capability the client did not declare",
            data={"requiredCapabilities": needed},
        )

    def _unknown_method(self, request: JsonRpcRequest) -> JsonRpcErrorResponse:
        return build_error_response(
            id=request.id,
            code=McpErrorCode.METHOD_NOT_FOUND,
            message=f"Method not found: {request.method!r}",
        )

    def resolve_era(
        self, params: dict[str, Any] | None = None, header: str | None = None
    ) -> ProtocolEra:
        """Resolve one request's era against the revisions this server serves."""
        return resolve_era(params, header, served=self.served_revisions)

    def _check_envelope_version(
        self, request: JsonRpcRequest, meta: RequestMeta, era: ProtocolEra
    ) -> JsonRpcErrorResponse | None:
        """Reject a request whose modern envelope names no or an unserved revision."""
        version = meta.protocol_version
        if version is None:
            # Modern keys without a version, and no header supplied one either:
            # the peer used the envelope but never said which revision it speaks.
            if meta.has_modern_keys and era is not ProtocolEra.MODERN:
                return build_error_response(
                    id=request.id,
                    code=McpErrorCode.INVALID_PARAMS,
                    message=f"Invalid _meta envelope: {META_PROTOCOL_VERSION} is required",
                    data={"supported": ordered_revisions(self.served_revisions)},
                )
            return None
        if version not in self.served_revisions:
            return build_error_response(
                id=request.id,
                code=McpErrorCode.UNSUPPORTED_PROTOCOL_VERSION,
                message="Unsupported protocol version",
                data={"supported": ordered_revisions(self.served_revisions)},
            )
        return None

    def _prepare(
        self, request: JsonRpcRequest, era: ProtocolEra | None
    ) -> tuple[dict[str, Any] | None, ProtocolEra, RequestMeta] | JsonRpcErrorResponse:
        """Resolve the era and validate the ``_meta`` envelope, before any handler runs."""
        params: dict[str, Any] | None = request.params if isinstance(request.params, dict) else None
        if era is None:
            era = self.resolve_era(params)
        try:
            meta = parse_request_meta(params)
        except RequestMetaError as exc:
            return build_error_response(
                id=request.id,
                code=McpErrorCode.INVALID_PARAMS,
                message=f"Invalid _meta envelope: {exc}",
            )
        if request.method != SERVER_DISCOVER:
            # ``server/discover`` is how a peer learns the served revisions, so it
            # is exempt: it must answer even for a revision we do not serve.
            envelope_error = self._check_envelope_version(request, meta, era)
            if envelope_error is not None:
                return envelope_error
        return params, era, meta

    async def open_stream(
        self, request: JsonRpcRequest, *, era: ProtocolEra | None = None
    ) -> ListenStream | JsonRpcErrorResponse:
        """Open the stream a stream-method *request* asks for, or say why not.

        Runs the same era and ``_meta`` envelope checks as :meth:`dispatch`.  A stream
        method exists only in the modern era: a legacy peer gets ``-32601``, exactly as
        for any unknown method.  The handler's errors map the way ``dispatch`` maps
        them (``McpInvalidParamsError`` -> ``-32602``, anything else -> ``-32603``).
        """
        prepared = self._prepare(request, era)
        if isinstance(prepared, JsonRpcErrorResponse):
            return prepared
        params, era, _meta = prepared
        handler = self._stream_handlers.get(request.method)
        if handler is None or era is not ProtocolEra.MODERN or request.id is None:
            return build_error_response(
                id=request.id,
                code=McpErrorCode.METHOD_NOT_FOUND,
                message=f"Method not found: {request.method!r}",
            )
        try:
            # A stream's acknowledgment is a Result as well, so a modern peer gets the
            # same `resultType` stamping every other result does.
            stream = await handler(params, request.id)
            return cast(
                "ListenStream | JsonRpcErrorResponse",
                stamp_result(stream, era, server_info=self.server_info_meta),
            )
        except _MISSING_CAPABILITY as exc:
            return self._missing_capability(request, exc)
        except McpInvalidParamsError as exc:
            return build_error_response(
                id=request.id,
                code=McpErrorCode.INVALID_PARAMS,
                message=f"Invalid parameter: {exc.field}",
                data={"field": exc.field, "message": exc.message},
            )
        except Exception as exc:  # noqa: BLE001
            return build_error_response(
                id=request.id,
                code=McpErrorCode.INTERNAL_ERROR,
                message=f"Internal error: {exc}",
                data={"type": type(exc).__name__},
            )

    async def dispatch(
        self, request: JsonRpcRequest, *, era: ProtocolEra | None = None
    ) -> JsonRpcResponse | JsonRpcErrorResponse:
        """Dispatch *request* to its registered handler.

        The handler is wrapped in an ``asyncio.Task`` so it can be
        cancelled by a concurrent ``notifications/cancelled`` notification via
        :meth:`cancel`.  The task is tracked in ``_in_flight`` by
        request id for the duration of its execution.

        Error handling:
        - ``asyncio.CancelledError``  → ``REQUEST_CANCELLED`` error response
        - any other ``Exception``     → ``INTERNAL_ERROR`` error response
        - method not registered       → ``METHOD_NOT_FOUND`` error response

        *era* is the request's protocol era.  Transports that know it from
        out-of-band data (the ``Mcp-Protocol-Version`` header) pass it; when
        omitted it is resolved from the request's ``_meta`` envelope.  It is
        exposed to handlers through :func:`current_era`.
        """
        prepared = self._prepare(request, era)
        if isinstance(prepared, JsonRpcErrorResponse):
            return prepared
        params, era, meta = prepared
        handler = self._handlers.get(request.method)
        if era is ProtocolEra.MODERN and request.method in MODERN_REMOVED_METHODS:
            handler = None  # removed in the modern era (not "helpfully" kept alive)
        if handler is None:
            return self._unknown_method(request)
        # An extension method exists but the peer did not declare the extension:
        # that is "not supported", not "you typed it wrong".
        self._observe_extensions(meta)
        owner = self.extensions.owner_of(request.method)
        if owner is not None and not self.extensions.is_negotiated(owner):
            return build_error_response(
                id=request.id,
                code=McpErrorCode.METHOD_NOT_FOUND,
                message=(
                    f"Method {request.method!r} belongs to extension {owner!r}, "
                    "which this client did not declare"
                ),
                data={"extension": owner, "notSupported": True},
            )

        # The connection a request arrived on scopes its cancel: ids are chosen by
        # the peer, so two clients may both use id 1 without colliding.
        binding = CURRENT_BINDING.get()
        connection = binding.subscription_key if binding is not None else None
        request_id = request.id
        key: tuple[str | int, str | None] = (
            (request_id, connection) if request_id is not None else (0, connection)
        )

        id_token = CURRENT_REQUEST_ID.set(request.id)
        era_token = _ERA.set(era)
        meta_token = _current_meta.set(meta)
        try:
            task: asyncio.Task[Any] = asyncio.create_task(handler(params))
        finally:
            _current_meta.reset(meta_token)
            _ERA.reset(era_token)
            CURRENT_REQUEST_ID.reset(id_token)

        if request_id is not None:
            self._in_flight[key] = task
            self._method_of[key] = request.method

        try:
            result = await task
            # Result shaping seam: one place, keyed on the resolved era.  Legacy
            # peers get the handler's object back unchanged.
            result = stamp_result(
                result,
                era,
                self.envelope.policy_for(request.method) if self.envelope else None,
                server_info=self.server_info_meta,
            )
            return JsonRpcResponse(id=request.id, result=result)
        except asyncio.CancelledError:
            return build_error_response(
                id=request.id,
                code=McpErrorCode.REQUEST_CANCELLED,
                message=f"Request {request.id!r} was cancelled",
            )
        except McpInvalidParamsError as exc:
            return build_error_response(
                id=request.id,
                code=McpErrorCode.INVALID_PARAMS,
                message=f"Invalid parameter: {exc.field}",
                data={"field": exc.field, "message": exc.message},
            )
        except McpResourceNotFoundError as exc:
            return build_error_response(
                id=request.id,
                code=McpErrorCode.RESOURCE_NOT_FOUND,
                message=str(exc),
            )
        except McpForbiddenError as exc:
            return build_error_response(
                id=request.id,
                code=McpErrorCode.INTERNAL_ERROR,
                message=str(exc),
                data={"type": "FORBIDDEN", "guard": exc.guard_name},
            )
        except _MISSING_CAPABILITY as exc:
            return self._missing_capability(request, exc)
        except Exception as exc:  # noqa: BLE001
            return build_error_response(
                id=request.id,
                code=McpErrorCode.INTERNAL_ERROR,
                message=f"Internal error: {exc}",
                data={"type": type(exc).__name__},
            )
        finally:
            if request_id is not None:
                self._in_flight.pop(key, None)
                self._contexts.pop(key, None)
                self._method_of.pop(key, None)

    def cancel(
        self,
        request_id: str | int,
        *,
        reason: str | None = None,
        connection: str | None = None,
    ) -> bool:
        """Cancel the in-flight task for *request_id* on *connection*.

        Sets the cooperative ``cancel_requested`` event on the registered
        :class:`~lauren_mcp._server._context.McpToolContext` (if any) *before*
        hard-cancelling the task, then records the key so the transport can
        drop the response frame (see :meth:`was_peer_cancelled`).

        *connection* is the connection the cancel arrived on
        (``TransportBinding.subscription_key``).  Only a request in flight on that
        same connection can be cancelled: request ids come from the peer, so a cancel
        from one client must not reach another client's call that happens to use the
        same id.

        ``initialize`` cannot be cancelled (the spec forbids it).

        Returns ``True`` if a task was found and cancelled, ``False``
        if the request was already complete, never registered, on another
        connection, or uncancellable.
        """
        key = (request_id, connection)
        task = self._in_flight.get(key)
        if task is None or task.done():
            return False
        if self._method_of.get(key) in UNCANCELLABLE_METHODS:
            logger.debug("Ignoring cancel for uncancellable request %r", request_id)
            return False
        ctx = self._contexts.get(key)
        if ctx is not None:
            # ``cancel_requested`` allocates the event lazily, so use it (not the
            # private field) to guarantee a tool that reads it only *after* the
            # cancel still observes it set.
            if isinstance(getattr(type(ctx), "cancel_requested", None), property):
                cancel_event = ctx.cancel_requested
            else:
                cancel_event = getattr(ctx, "_cancel_event", None)
            if cancel_event is not None:
                cancel_event.set()
            object.__setattr__(ctx, "_cancel_reason", reason)
        self._peer_cancelled.add(key)
        logger.debug("Cancelling request %r (%s)", request_id, reason or "no reason")
        task.cancel()
        return True

    def was_peer_cancelled(
        self, request_id: str | int | None, connection: str | None = None
    ) -> bool:
        """Return ``True`` (once) if this request was cancelled by a peer notification.

        Consuming: the key is removed so the set cannot grow across a session.
        Transports call this after ``dispatch()`` returns and, when ``True``,
        do not write the ``-32800`` response.  *connection* must match the one the
        request was dispatched on.
        """
        if request_id is None:
            return False
        key: tuple[str | int, str | None] = (request_id, connection)
        if key not in self._peer_cancelled:
            return False
        self._peer_cancelled.discard(key)
        return True
