"""McpServer — factory / namespace for constructing MCP clients."""

from __future__ import annotations

import logging
from typing import Any

from ._mrtr import McpMrtrRoundLimit, call_tool_with_mrtr
from ._protocol import McpClientProtocol

__all__ = ["McpMrtrRoundLimit", "McpServer", "call_tool_with_mrtr"]

_logger = logging.getLogger(__name__)


def _bind_resource(auth: Any, resource: str | list[str] | None, url: str) -> None:
    """Apply ``resource=`` to *auth* (RFC 8707), or note that the token is unbound.

    ``stdio`` never calls this: stdio has no ``auth`` and no token (the OS user that
    spawned the process is the authority boundary).
    """
    if resource is not None:
        from ._oauth import ClientCredentialsProvider

        if not isinstance(auth, ClientCredentialsProvider):
            raise ValueError(
                "resource= binds the OAuth token request, so auth= must be a "
                "ClientCredentialsProvider (pass resource= to your own provider otherwise)"
            )
        auth.with_resource(resource)
    elif auth is not None and not getattr(auth, "resources", ("n/a",)):
        _logger.info(
            "OAuth token for %s is not bound to a resource (no RFC 8707 resource= given): "
            "the authorization server may issue a token that works at other servers too",
            url,
        )


class McpServer:
    """Static factory for creating MCP clients for different transports.

    Usage::

        # stdio subprocess
        client = McpServer.stdio(["python", "-m", "my_mcp_server"])

        # WebSocket (requires lauren-mcp[ws])
        client = McpServer.ws("ws://localhost:8000/mcp/ws")

        # HTTP + SSE, legacy 2024-11-05 transport (requires lauren-mcp[http])
        client = McpServer.http("http://localhost:8000/mcp")

        # Streamable HTTP, 2025-03-26 transport (requires lauren-mcp[http])
        client = McpServer.streamable_http("http://localhost:8000/mcp")

        await client.connect()
        tools = await client.list_tools()
        await client.close()

    All factories accept these optional keyword arguments:

    ``protocol_version``
        Protocol version to request during the handshake (defaults to the
        latest the library supports).
    ``roots``
        Static list of :class:`~lauren_mcp.Root` or a callable returning the
        current roots; advertised via the ``roots`` capability.
    ``progress_handler`` / ``log_handler`` / ``list_changed_handler``
        Callbacks invoked when the server pushes the matching notification.
    ``resource_updated_handler``
        Callback invoked with the resource URI string whenever the server
        pushes a ``notifications/resources/updated`` notification.  Only
        fired for resources that the client has subscribed to via
        :meth:`~McpClientProtocol.subscribe_resource`.
    ``sampling_handler`` / ``elicitation_handler``
        Callbacks answering server-initiated ``sampling/createMessage`` /
        ``elicitation/create`` requests.
    ``sampling_tools``
        When ``True`` and a ``sampling_handler`` is provided, advertises
        ``{"tools": True}`` in the ``sampling`` capability during the
        handshake, indicating the client can handle tool-use sampling loops.
    ``url_elicitation``
        When ``True`` and an ``elicitation_handler`` is provided, advertises
        ``{"form": {}, "url": {}}`` in the ``elicitation`` capability instead of
        the form-only ``{}``, telling servers that a URL-mode
        ``elicitation/create`` (``mode: "url"``, ``url``, ``elicitationId``) is
        handled.  Leave it ``False`` unless the handler really can open a URL
        and track the out-of-band flow: a server MUST NOT send a mode the client
        did not declare, and a URL request that still arrives is answered
        ``{"action": "cancel"}``.
    ``era``
        ``"legacy"`` (the default: never probe, today's frames unchanged),
        ``"modern"`` (probe with ``server/discover`` and raise
        :class:`~lauren_mcp.McpEraMismatch` if the server is not modern) or
        ``"auto"`` (probe, then fall back to the legacy handshake).
    ``cancel_on_cancel``
        When ``True`` (the default), cancelling the task awaiting a request also
        sends ``notifications/cancelled`` to the server.
    ``discover_timeout``
        Seconds to wait for the ``server/discover`` probe before assuming a
        legacy server (default ``2.0``).

    ``tasks``
        When ``True`` (the default) the client advertises ``capabilities.tasks``
        (``tasks/list`` and ``tasks/cancel``, plus the
        ``io.modelcontextprotocol/tasks`` extension), which is what makes a server
        honour ``params.task``.  Set ``False`` to leave the capability object
        unchanged for a peer that must not see it.

    After ``connect()``, all clients expose:

    ``set_logging_level(level)``
        Send ``logging/setLevel`` to the server.  *level* is one of
        ``"debug"``, ``"info"``, ``"notice"``, ``"warning"``, ``"error"``,
        ``"critical"``, ``"alert"``, ``"emergency"``.
    ``subscribe_resource(uri)`` / ``unsubscribe_resource(uri)``
        Subscribe / unsubscribe to ``notifications/resources/updated`` for
        the given URI.
    ``complete(ref, argument)``
        Request completion suggestions (``completion/complete``).
    ``call_tool_with_task(name, arguments, *, ttl=None)``
        Run a ``@mcp_tool(task=True)`` tool as a task: returns a
        :class:`~lauren_mcp.Task` handle, or the ordinary result when the server
        did not create one.
    ``list_tasks()`` / ``get_task(id)`` / ``cancel_task(id)`` / ``get_task_result(id)``
        The four ``tasks/*`` methods; ``get_task_result`` returns the payload the
        original request produced (the ``CallToolResult`` for ``tools/call``).
    """

    @staticmethod
    def stdio(
        command: list[str] | tuple[str, ...],
        *,
        max_retries: int = 3,
        startup_timeout: float = 10.0,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        protocol_version: str | None = None,
        roots: Any = None,
        progress_handler: Any = None,
        log_handler: Any = None,
        list_changed_handler: Any = None,
        resource_updated_handler: Any = None,
        sampling_handler: Any = None,
        elicitation_handler: Any = None,
        sampling_tools: bool = False,
        tasks: bool = True,
        url_elicitation: bool = False,
        era: Any = "legacy",
        pin_toolset_digest: str | None = None,
        on_toolset_change: Any = None,
        cancel_on_cancel: bool = True,
        discover_timeout: float = 2.0,
    ) -> McpClientProtocol:
        """Create an MCP stdio client that launches *command* as a subprocess.

        Parameters
        ----------
        command:
            Argv sequence, e.g. ``["python", "-m", "myserver"]``.
        max_retries:
            Subprocess restart attempts on unexpected EOF.
            startup_timeout:
                Seconds to wait for the ``initialize`` handshake response.
            cwd:
                Optional working directory for the child process.
            env:
                Optional complete child environment. The command is always
                executed directly, never through a shell.
        """
        from ._stdio import McpStdioClient

        return McpStdioClient(
            command,
            max_retries=max_retries,
            startup_timeout=startup_timeout,
            cwd=cwd,
            env=env,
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
            cancel_on_cancel=cancel_on_cancel,
            discover_timeout=discover_timeout,
        )

    @staticmethod
    def ws(
        url: str,
        *,
        headers: dict[str, str] | None = None,
        max_retries: int = 3,
        startup_timeout: float = 10.0,
        protocol_version: str | None = None,
        roots: Any = None,
        progress_handler: Any = None,
        log_handler: Any = None,
        list_changed_handler: Any = None,
        resource_updated_handler: Any = None,
        sampling_handler: Any = None,
        elicitation_handler: Any = None,
        sampling_tools: bool = False,
        tasks: bool = True,
        url_elicitation: bool = False,
        era: Any = "legacy",
        pin_toolset_digest: str | None = None,
        on_toolset_change: Any = None,
        cancel_on_cancel: bool = True,
        discover_timeout: float = 2.0,
    ) -> McpClientProtocol:
        """Create an MCP WebSocket client.

        Requires ``pip install 'lauren-mcp[ws]'``.

        Parameters
        ----------
        url:
            Full WebSocket URL, e.g. ``"ws://localhost:8000/mcp/ws"``.
        headers:
            Optional extra HTTP headers sent during the upgrade handshake.
        max_retries:
            Reconnect attempts after unexpected disconnect.
        startup_timeout:
            Seconds to wait for the ``initialize`` handshake response.
        """
        from ._ws import McpWebSocketClient

        return McpWebSocketClient(
            url,
            headers=headers,
            max_retries=max_retries,
            startup_timeout=startup_timeout,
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
            cancel_on_cancel=cancel_on_cancel,
            discover_timeout=discover_timeout,
        )

    @staticmethod
    def http(
        url: str,
        *,
        headers: dict[str, str] | None = None,
        auth: Any = None,
        resource: str | list[str] | None = None,
        max_retries: int = 3,
        startup_timeout: float = 10.0,
        protocol_version: str | None = None,
        roots: Any = None,
        progress_handler: Any = None,
        log_handler: Any = None,
        list_changed_handler: Any = None,
        resource_updated_handler: Any = None,
        sampling_handler: Any = None,
        elicitation_handler: Any = None,
        sampling_tools: bool = False,
        tasks: bool = True,
        url_elicitation: bool = False,
        era: Any = "legacy",
        pin_toolset_digest: str | None = None,
        on_toolset_change: Any = None,
        cancel_on_cancel: bool = True,
        discover_timeout: float = 2.0,
    ) -> McpClientProtocol:
        """Create an MCP HTTP+SSE client (legacy 2024-11-05 transport).

        Requires ``pip install 'lauren-mcp[http]'``.

        For servers speaking the 2025-03-26 Streamable HTTP transport use
        :meth:`streamable_http` instead.

        Parameters
        ----------
        url:
            Base URL of the MCP HTTP+SSE server, e.g.
            ``"http://localhost:8000/mcp"``.
        headers:
            Optional extra HTTP headers included in every request.
        auth:
            Optional ``httpx``-compatible auth object (e.g.
            :class:`~lauren_mcp._client._oauth.ClientCredentialsProvider`).
        resource:
            Bind the OAuth token to this resource (RFC 8707): the canonical URI of the
            MCP server, usually *url* itself.  Applied to *auth*, which must then be a
            :class:`~lauren_mcp._client._oauth.ClientCredentialsProvider` not yet
            bound.  Without it the token is requested unbound and an ``INFO`` line says
            so.
        max_retries:
            Reconnect attempts after SSE stream closes unexpectedly.
        startup_timeout:
            Seconds to wait for the ``initialize`` handshake response.
        """
        from ._sse import McpHttpSseClient

        _bind_resource(auth, resource, url)

        return McpHttpSseClient(
            url,
            headers=headers,
            auth=auth,
            max_retries=max_retries,
            startup_timeout=startup_timeout,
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
            cancel_on_cancel=cancel_on_cancel,
            discover_timeout=discover_timeout,
        )

    @staticmethod
    def streamable_http(
        url: str,
        *,
        headers: dict[str, str] | None = None,
        auth: Any = None,
        resource: str | list[str] | None = None,
        max_retries: int = 3,
        startup_timeout: float = 10.0,
        request_timeout: float = 30.0,
        max_response_bytes: int = 8 * 1024 * 1024,
        protocol_version: str | None = None,
        roots: Any = None,
        progress_handler: Any = None,
        log_handler: Any = None,
        list_changed_handler: Any = None,
        resource_updated_handler: Any = None,
        sampling_handler: Any = None,
        elicitation_handler: Any = None,
        sampling_tools: bool = False,
        tasks: bool = True,
        url_elicitation: bool = False,
        era: Any = "legacy",
        pin_toolset_digest: str | None = None,
        on_toolset_change: Any = None,
        cancel_on_cancel: bool = True,
        discover_timeout: float = 2.0,
    ) -> McpClientProtocol:
        """Create an MCP Streamable HTTP client (2025-03-26 transport).

        Requires ``pip install 'lauren-mcp[http]'``.

        Parameters
        ----------
        url:
            Base URL of the MCP endpoint, e.g. ``"http://localhost:8000/mcp"``.
        headers:
            Optional extra HTTP headers included in every request.
        auth:
            Optional ``httpx``-compatible auth object (e.g.
            :class:`~lauren_mcp._client._oauth.ClientCredentialsProvider`).
        resource:
            Bind the OAuth token to this resource (RFC 8707): the canonical URI of the
            MCP server, usually *url* itself.  Applied to *auth*, which must then be a
            :class:`~lauren_mcp._client._oauth.ClientCredentialsProvider` not yet
            bound.  Without it the token is requested unbound and an ``INFO`` line says
            so.
        max_retries:
            Reconnect attempts after the connection drops.
        startup_timeout:
            Seconds to wait for the ``initialize`` handshake response.
        request_timeout:
            Maximum seconds for each HTTP request (default 30.0); avoids a server
            hanging a tool call forever.
        max_response_bytes:
            Maximum bytes read from any server response (default 8 MiB).
        pin_toolset_digest:
            A ``sha256:…`` digest to enforce, ``"tofu"`` for trust-on-first-use,
            or ``None`` to disable pinning.
        on_toolset_change:
            Optional callback called with ``(expected, actual)`` when the digest changes.
        """
        from ._streamable import McpStreamableHttpClient

        _bind_resource(auth, resource, url)

        return McpStreamableHttpClient(
            url,
            headers=headers,
            auth=auth,
            max_retries=max_retries,
            startup_timeout=startup_timeout,
            request_timeout=request_timeout,
            max_response_bytes=max_response_bytes,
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
            cancel_on_cancel=cancel_on_cancel,
            discover_timeout=discover_timeout,
        )
