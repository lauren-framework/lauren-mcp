"""Abstract base class defining the MCP client protocol."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, cast

from lauren_mcp._types import (
    PromptSchema,
    ResourceSchema,
    ToolSchema,
)

from ._tasks import Task


class McpCallError(Exception):
    """Raised when the MCP server returns a JSON-RPC error response.

    Defined here, not in ``_stdio``, so both the transport and the protocol's own
    exceptions can use it without a circular import; ``_stdio`` re-exports it.
    """

    def __init__(self, message: str, code: int = -32000) -> None:
        super().__init__(message)
        self.code = code


#: JSON-RPC notification asking the server to stop work on a request id.
_METHOD_CANCELLED = "notifications/cancelled"
#: The modern-era discovery method; its absence means "assume a legacy server".
_METHOD_DISCOVER = "server/discover"


class McpUntrustedRedirectError(McpCallError):
    """The server tried to redirect an authenticated request to another origin."""


class McpToolsetDigestMismatch(McpCallError):
    """The server's advertised tools differ from the client's approved digest."""

    def __init__(self, expected: str, actual: str | None) -> None:
        super().__init__(f"toolset digest mismatch: expected {expected}, got {actual}")
        self.expected = expected
        self.actual = actual


class McpRequestCancelled(McpCallError):
    """A request was cancelled locally or by the peer.

    Subclasses :class:`McpCallError` on purpose, so an existing handler that
    catches ``McpCallError`` keeps working.  ``asyncio.CancelledError`` is never
    converted into this: task cancellation is the caller's, not a protocol event.
    """

    def __init__(self, request_id: str | int, reason: str | None = None) -> None:
        super().__init__(f"request {request_id!r} cancelled: {reason or 'no reason'}")
        self.request_id = request_id
        self.reason = reason


class McpEraMismatch(McpCallError):
    """``era="modern"`` was requested but the server does not serve the modern era."""

    def __init__(self, requested: str, observed: str | None) -> None:
        super().__init__(
            f"requested era {requested!r} but the server negotiated "
            f"{observed or 'no era'}; pass era='auto' to fall back to the legacy handshake"
        )
        self.requested = requested
        self.observed = observed


class McpClientProtocol(ABC):
    """Abstract interface for all MCP transport clients.

    Concrete implementations must provide transport-specific connect /
    close logic and override all abstract methods.  The protocol methods
    map one-to-one to MCP JSON-RPC methods.
    """

    # ------------------------------------------------------------------
    # Connection lifecycle
    # ------------------------------------------------------------------

    @abstractmethod
    async def connect(self) -> None:
        """Establish the transport connection and complete the MCP handshake.

        Must be called before any protocol method.  Calling connect()
        on an already-connected client has implementation-defined
        behaviour (either a no-op or a re-connect).
        """

    @abstractmethod
    async def close(self) -> None:
        """Tear down the transport connection gracefully.

        Cancels any pending in-flight requests, closes the underlying
        socket / pipe, and cleans up background tasks.
        """

    # ------------------------------------------------------------------
    # Tools
    # ------------------------------------------------------------------

    @abstractmethod
    async def list_tools(self, *, force_refresh: bool = False) -> list[ToolSchema]:
        """Retrieve the server's tool catalogue (``tools/list``).

        Returns a list of :class:`~lauren_mcp._types.ToolSchema` objects
        describing each available tool.

        When the server advertised ``ttlMs`` > 0 the list is served from an
        in-memory cache until it expires, a ``list_changed`` notification
        arrives or the client reconnects; ``force_refresh=True`` bypasses it.
        The same applies to :meth:`list_resources` and :meth:`list_prompts`.
        """

    @abstractmethod
    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        request_state: str | None = None,
        input_responses: dict[str, Any] | None = None,
    ) -> Any:
        """Invoke a tool on the server (``tools/call``).

        Parameters
        ----------
        name:
            The tool name as reported by :meth:`list_tools`.
        arguments:
            Keyword arguments to pass to the tool.  Must conform to the
            tool's ``inputSchema``.
        request_state, input_responses:
            Retry fields of a multi round-trip request: the ``requestState`` the
            server returned (echoed verbatim) and the answers to its
            ``inputRequests``.  Omitted from the request when ``None``.  See
            :func:`~lauren_mcp.call_tool_with_mrtr`, which drives the loop.

        Returns
        -------
        Any
            The raw result value from the server's response.
        """

    # ------------------------------------------------------------------
    # Tasks (concrete: the declaration is on `capabilities.tasks`)
    # ------------------------------------------------------------------

    async def call_tool_with_task(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        ttl: int | None = None,
    ) -> Task | dict[str, Any]:
        """Invoke a tool and ask the server to run it as a task (``params.task``).

        Sends ``tools/call`` with ``params.task`` (``TaskMetadata``), the spec's trigger
        for task-augmented execution.  This is a separate method rather than a ``task=``
        keyword on :meth:`call_tool` because the return type differs: a task-capable
        server answers a *handle*, not the tool's result, and changing ``call_tool``'s
        documented "raw result" contract would break callers that assume a tool result
        dict (the bridge, proxies, the CLI).

        Parameters
        ----------
        name:
            The tool name as reported by :meth:`list_tools`.
        arguments:
            Keyword arguments for the tool.
        ttl:
            Requested retention in milliseconds from creation.  ``None`` omits
            ``TaskMetadata.ttl``; this library's server records ``null`` (unlimited).

        Returns
        -------
        Task | dict[str, Any]
            A :class:`~lauren_mcp.Task` when the server created a task, otherwise the
            ordinary ``CallToolResult`` dict unchanged.  The server only augments when
            the client advertised ``capabilities.tasks`` (the default; set ``tasks=False``
            to suppress it) *and* the tool declared ``@mcp_tool(task=True)``.
        """
        params: dict[str, Any] = {
            "name": name,
            "arguments": arguments or {},
            "task": {} if ttl is None else {"ttl": ttl},
        }
        result: Any = await self._task_request("tools/call", params)
        if isinstance(result, dict) and isinstance(result.get("task"), dict):
            return Task.from_wire(result["task"])
        return cast("dict[str, Any]", result)

    async def list_tasks(self, *, cursor: str | None = None) -> list[Task]:
        """List tasks this server still tracks (``tasks/list``), newest first.

        One page is returned; ``cursor`` is forwarded for servers that page, but
        ``nextCursor`` is not surfaced (this library's server returns every task in one
        response).  Raises :class:`McpCallError` when the server did not negotiate the
        tasks extension (``-32601`` with ``data.notSupported``).
        """
        params: dict[str, Any] = {} if cursor is None else {"cursor": cursor}
        result = await self._task_request("tasks/list", params)
        raw = result.get("tasks")
        if not isinstance(raw, list):
            return []
        return [Task.from_wire(item) for item in raw if isinstance(item, dict)]

    async def get_task(self, task_id: str) -> Task:
        """Poll one task's state (``tasks/get``).

        Returns the current :class:`~lauren_mcp.Task`; poll until
        :attr:`~lauren_mcp.Task.terminal`, or wait for
        ``notifications/tasks/status`` (register with ``on_task_status``).  A server
        that did not negotiate the extension, or an unknown id, raises
        :class:`McpCallError`.
        """
        return Task.from_wire(await self._task_request("tasks/get", {"taskId": task_id}))

    async def cancel_task(self, task_id: str) -> Task:
        """Ask the server to cancel a task (``tasks/cancel``).

        Idempotent: cancelling an already terminal task returns its record unchanged
        (``completed``/``failed``/``cancelled``), never an error.
        """
        return Task.from_wire(await self._task_request("tasks/cancel", {"taskId": task_id}))

    async def get_task_result(self, task_id: str) -> Any:
        """Fetch the payload a completed task produced (``tasks/result``).

        ``GetTaskPayloadResult`` "matches the result type of the original request", so
        this returns the original result **unwrapped** — for a ``tools/call`` task the
        ``CallToolResult`` dict (``{"content": [...], "isError": ...}``), not
        ``{"task": ...}`` and not a wrapper.  Raises :class:`McpCallError` before the
        task is terminal (the server answers ``-32602``: nothing to return yet).
        """
        return await self._task_request("tasks/result", {"taskId": task_id})

    async def _task_request(self, method: str, params: dict[str, Any]) -> Any:
        """Issue *method* through the transport's ``_request`` path.

        Every in-tree transport (and :meth:`cancel`) already relies on this shared
        seam, so it is looked up rather than added to the abstract surface; an
        out-of-tree transport keeps working.
        """
        request = getattr(self, "_request", None)
        if request is None:  # pragma: no cover - every in-tree transport defines it
            raise NotImplementedError(
                f"{type(self).__name__} does not expose _request(); cannot issue {method!r}"
            )
        return await request(method, params)

    # ------------------------------------------------------------------
    # Resources
    # ------------------------------------------------------------------

    @abstractmethod
    async def list_resources(self, *, force_refresh: bool = False) -> list[ResourceSchema]:
        """Retrieve the server's resource catalogue (``resources/list``).

        Returns a list of :class:`~lauren_mcp._types.ResourceSchema`
        objects.
        """

    @abstractmethod
    async def list_resource_templates(self) -> list[dict[str, Any]]:
        """Retrieve the server's resource templates (``resources/templates/list``).

        Returns the raw ``ResourceTemplate`` records. A template's ``uriTemplate`` is
        RFC 6570 and unrendered; render it with concrete values and pass the result to
        :meth:`read_resource`.
        """

    @abstractmethod
    async def read_resource(self, uri: str) -> Any:
        """Read a resource by URI (``resources/read``).

        Parameters
        ----------
        uri:
            The exact URI of the resource to read, which may be a
            concrete instantiation of a URI template returned by
            :meth:`list_resources`.

        Returns
        -------
        Any
            The raw contents returned by the server.
        """

    @abstractmethod
    async def subscribe_resource(self, uri: str) -> None:
        """Subscribe to change notifications for the resource at *uri*.

        Sends ``resources/subscribe`` with ``{"uri": uri}``.  After a
        successful subscription the server will push
        ``notifications/resources/updated`` whenever the resource changes.

        The server returns ``METHOD_NOT_FOUND`` if it does not support
        subscriptions; this is surfaced as :class:`McpCallError` with
        ``code == -32601``.

        Parameters
        ----------
        uri:
            The exact resource URI previously returned by :meth:`list_resources`.
        """

    @abstractmethod
    async def unsubscribe_resource(self, uri: str) -> None:
        """Cancel a previously established resource subscription.

        Sends ``resources/unsubscribe`` with ``{"uri": uri}``.  The server
        will stop pushing ``notifications/resources/updated`` for this URI.

        Parameters
        ----------
        uri:
            The URI that was passed to :meth:`subscribe_resource`.
        """

    # ------------------------------------------------------------------
    # Prompts
    # ------------------------------------------------------------------

    @abstractmethod
    async def list_prompts(self, *, force_refresh: bool = False) -> list[PromptSchema]:
        """Retrieve the server's prompt catalogue (``prompts/list``).

        Returns a list of :class:`~lauren_mcp._types.PromptSchema`
        objects.
        """

    @abstractmethod
    async def get_prompt(
        self,
        name: str,
        arguments: dict[str, str] | None = None,
    ) -> Any:
        """Retrieve a rendered prompt from the server (``prompts/get``).

        Parameters
        ----------
        name:
            The prompt name as reported by :meth:`list_prompts`.
        arguments:
            String arguments to substitute into the prompt template.

        Returns
        -------
        Any
            The raw GetPromptResult value from the server.
        """

    # ------------------------------------------------------------------
    # Utilities
    # ------------------------------------------------------------------

    @abstractmethod
    async def ping(self) -> None:
        """Send a ``ping`` request and await the empty ``{}`` response.

        Useful for connection health-checks and keep-alive probing.
        Raises :class:`McpCallError` (or a subclass) on failure.
        """

    @abstractmethod
    async def set_logging_level(self, level: str) -> None:
        """Ask the server to change its minimum log-notification threshold.

        Sends ``logging/setLevel`` with ``{"level": level}``.  The server
        will suppress ``notifications/message`` entries below *level* from
        that point forward.

        Parameters
        ----------
        level:
            One of ``"debug"``, ``"info"``, ``"notice"``, ``"warning"``,
            ``"error"``, ``"critical"``, ``"alert"``, ``"emergency"``.

        Raises
        ------
        ValueError
            If *level* is not one of the accepted strings.
        McpCallError
            If the server returns a JSON-RPC error response.
        """

    @abstractmethod
    async def complete(self, ref: dict[str, Any], argument: dict[str, Any]) -> Any:
        """Request completion suggestions from the server (``completion/complete``).

        Parameters
        ----------
        ref:
            A reference object identifying the completable item, e.g.
            ``{"type": "ref/prompt", "name": "greet"}``.
        argument:
            The argument being completed, e.g.
            ``{"name": "nam", "value": "Jo"}``.

        Returns
        -------
        Any
            The raw completion result from the server.
        """

    # ------------------------------------------------------------------
    # Era and cancellation (concrete: out-of-tree transports keep working)
    # ------------------------------------------------------------------

    @property
    def era(self) -> str:
        """The era this client was asked to speak: ``"legacy"``, ``"modern"`` or ``"auto"``."""
        return getattr(self, "_era", "legacy")

    @property
    def negotiated_era(self) -> str | None:
        """The era the server agreed to; ``None`` before :meth:`connect` settles it."""
        return getattr(self, "_negotiated_era", None)

    async def cancel(self, request_id: str | int, *, reason: str | None = None) -> bool:
        """Ask the server to stop work on *request_id* (``notifications/cancelled``).

        Returns ``True`` when the notification was sent, ``False`` for an id this
        client is not tracking.  It does not unblock the original caller: a client
        cannot fabricate a response.
        """
        pending = getattr(self, "_pending", None)
        already = getattr(self, "_cancelled_ids", None)
        if not pending or request_id not in pending:
            return False
        if already is not None and request_id in already:
            return False  # already asked once; do not repeat the frame
        params: dict[str, Any] = {"requestId": request_id}
        if reason is not None:
            params["reason"] = reason
        send = getattr(self, "_send_raw", None)
        if send is None:  # pragma: no cover - every in-tree transport defines it
            return False
        # Record only after the frame is away: a failed send must leave the id
        # cancelable, or a retry is refused for a notification the server never saw.
        await send({"jsonrpc": "2.0", "method": _METHOD_CANCELLED, "params": params})
        if already is not None:
            already.add(request_id)
        return True

    async def discover(self, *, timeout: float | None = None) -> dict[str, Any] | None:
        """Call ``server/discover``; ``None`` means the server is legacy (or too slow)."""
        return None
