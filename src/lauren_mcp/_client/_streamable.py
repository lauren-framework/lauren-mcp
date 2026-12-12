"""MCP client over Streamable HTTP transport (MCP 2025-03-26)."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

from lauren_mcp._types import (
    Implementation,
    JsonRpcErrorResponse,
    JsonRpcResponse,
    parse_message,
)

from ._base_remote import _McpBaseRemoteClient
from ._otel_client import inject_trace_headers
from ._protocol import McpUntrustedRedirectError
from ._stdio import McpCallError

_logger = logging.getLogger(__name__)

try:
    import httpx

    _HTTPX_AVAILABLE = True
except ImportError:
    _HTTPX_AVAILABLE = False

_SESSION_HEADER = "mcp-session-id"
_PROTOCOL_HEADER = "mcp-protocol-version"


class McpStreamableHttpClient(_McpBaseRemoteClient):
    """MCP client speaking the 2025-03-26 Streamable HTTP transport.

    All messages POST to the single MCP endpoint.  Responses arrive either
    as direct ``application/json`` bodies or as ``text/event-stream`` bodies
    (when the server streams notifications before the final response).  A
    background GET stream is opened after the handshake to receive
    server-push notifications.

    The underlying ``httpx.AsyncClient`` is configured to follow HTTP
    redirects (up to ``httpx``'s default of 20 hops).  This makes the
    client transparent to common server-side normalisations such as a
    trailing-slash redirect (e.g. ``POST /api/mcp/`` → ``307`` → ``/api/mcp``)
    that some web frameworks emit automatically.

    Requires ``httpx``::

        pip install 'lauren-mcp[http]'
    """

    def __init__(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        auth: Any = None,
        max_retries: int = 3,
        startup_timeout: float = 10.0,
        client_info: Implementation | None = None,
        request_timeout: float = 30.0,
        max_response_bytes: int = 8 * 1024 * 1024,
        **feature_kwargs: Any,
    ) -> None:
        if not _HTTPX_AVAILABLE:
            raise ImportError(
                "Install lauren-mcp[http] to use Streamable HTTP MCP transport: "
                "pip install 'lauren-mcp[http]'"
            )
        super().__init__(
            client_info=client_info,
            headers=headers,
            max_retries=max_retries,
            startup_timeout=startup_timeout,
            **feature_kwargs,
        )
        self._url = url.rstrip("/")
        self._auth = auth
        if request_timeout <= 0 or max_response_bytes <= 0:
            raise ValueError("request_timeout and max_response_bytes must be positive")
        self._request_timeout = request_timeout
        self._max_response_bytes = max_response_bytes
        self._session_id: str | None = None
        self._http_client: httpx.AsyncClient | None = None
        self._push_task: asyncio.Task[None] | None = None
        #: Newest SSE ``id:`` the GET push channel delivered, for ``Last-Event-ID``
        #: resumption after a dropped stream (legacy sessions only).
        self._last_event_id: str | None = None

    # ------------------------------------------------------------------
    # Public lifecycle
    # ------------------------------------------------------------------

    async def connect(self) -> None:
        """Open the transport and complete the MCP handshake."""
        await self._start_connection()
        await self._handshake_or_discover()
        # Open the optional server-push channel once a session exists.
        if self._session_id is not None:
            self._push_task = asyncio.create_task(self._push_loop())

    async def close(self) -> None:
        """Terminate the session and close the HTTP client."""
        self._fail_all_pending("Client closed")
        await self._close_connection()

    # ------------------------------------------------------------------
    # Transport hooks
    # ------------------------------------------------------------------

    async def _start_connection(self) -> None:
        self._http_client = httpx.AsyncClient(
            headers={**self._headers},
            auth=self._auth,
            timeout=httpx.Timeout(self._request_timeout, connect=min(10.0, self._request_timeout)),
            follow_redirects=False,
            limits=httpx.Limits(max_connections=8),
        )
        self._session_id = None

    async def _close_connection(self) -> None:
        if self._push_task and not self._push_task.done():
            self._push_task.cancel()
            try:  # noqa: SIM105
                await self._push_task
            except (asyncio.CancelledError, Exception):
                pass
            self._push_task = None

        if self._http_client is not None:
            if self._session_id is not None:
                try:  # noqa: SIM105
                    await self._http_client.delete(
                        f"{self._url}/", headers={_SESSION_HEADER: self._session_id}
                    )
                except Exception:
                    pass
            try:  # noqa: SIM105
                await self._http_client.aclose()
            except Exception:
                pass
            self._http_client = None

        self._session_id = None

    async def _send_raw(self, obj: dict[str, Any]) -> None:
        """POST *obj*; responses in the reply body are dispatched inline."""
        if self._http_client is None:
            raise McpCallError("HTTP client not connected", code=-32000)

        headers: dict[str, str] = inject_trace_headers(
            {
                "content-type": "application/json",
                "accept": "application/json, text/event-stream",
            }
        )
        if self._session_id is not None:
            headers[_SESSION_HEADER] = self._session_id
        headers[_PROTOCOL_HEADER] = (
            self._negotiated_protocol_version or self._requested_protocol_version
        )

        is_initialize = obj.get("method") == "initialize"

        try:
            resp = await self._post_bounded(f"{self._url}/", json.dumps(obj).encode(), headers)
        except McpCallError:
            raise  # our own diagnosis (e.g. an untrusted redirect) stands as-is
        except Exception as exc:
            raise McpCallError(f"HTTP send failed: {exc}", code=-32000) from exc

        if is_initialize:
            session_id = resp.headers.get(_SESSION_HEADER)
            if session_id:
                self._session_id = session_id

        if resp.status_code in (202, 204):
            return
        if resp.status_code >= 400:
            text = await self._bounded_text(resp)
            if not self._dispatch_error_body(text):
                raise McpCallError(f"HTTP {resp.status_code}: {text[:200]}", code=-32000)
            return

        content_type = resp.headers.get("content-type", "")
        if "text/event-stream" in content_type:
            for data in _iter_sse_data(await self._bounded_text(resp)):
                if data.strip():
                    self._dispatch_message(data)
        else:
            text = await self._bounded_text(resp)
            if text.strip():
                self._dispatch_message(text)

    def _dispatch_error_body(self, text: str) -> bool:
        """Dispatch a 4xx/5xx body that is a JSON-RPC response; True when it was one.

        Streamable HTTP carries protocol meaning in the status — the MCP errors
        ``-32020``/``-32021``/``-32022`` are ``400`` and an unimplemented method is
        ``404`` — but the body is still the JSON-RPC response the caller branches on.
        Flattening it into a generic ``HTTP 400`` would lose the error code, so a
        response body is routed to its pending request as usual.  A body that is not
        JSON-RPC (a proxy's HTML page, say) is left to the caller's generic error.
        """
        try:
            msg = parse_message(text)
        except Exception:  # noqa: BLE001
            return False
        if not isinstance(msg, (JsonRpcResponse, JsonRpcErrorResponse)):
            return False
        self._dispatch_message(text)
        return True

    async def _bounded_text(self, response: Any) -> str:
        """Read a response body up to the configured cap; never trust a peer's size."""
        # Real ``httpx.Response`` supports streaming; the unit tests use a mock with
        # only ``.text``, and a ``MagicMock`` fabricates any attribute name, so check
        # the type rather than ``hasattr``.
        streaming = _HTTPX_AVAILABLE and isinstance(response, httpx.Response)
        if not streaming:
            text = getattr(response, "text", "")
            if len(text.encode()) > self._max_response_bytes:
                raise McpCallError(
                    f"MCP response exceeded {self._max_response_bytes} bytes", code=-32603
                )
            return str(text)
        chunks: list[bytes] = []
        size = 0
        async for chunk in response.aiter_bytes():
            size += len(chunk)
            if size > self._max_response_bytes:
                raise McpCallError(
                    f"MCP response exceeded {self._max_response_bytes} bytes", code=-32603
                )
            chunks.append(chunk)
        return b"".join(chunks).decode("utf-8", errors="replace")

    async def _post_bounded(self, url: str, content: bytes, headers: dict[str, str]) -> Any:
        """POST with one same-origin 307/308 hop; never forward auth cross-origin."""
        client = self._http_client
        if client is None:
            raise McpCallError("HTTP client not connected", code=-32000)
        response = await client.post(url, content=content, headers=headers)
        if response.status_code not in (307, 308):
            return response
        location = response.headers.get("location")
        if not location:
            return response
        target = str(response.url.join(location))
        if not _same_origin(url, target):
            raise McpUntrustedRedirectError(
                f"refused cross-origin redirect from {url!r} to {target!r}"
            )
        return await client.post(target, content=content, headers=headers)

    # ------------------------------------------------------------------
    # Server-push channel
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # subscriptions/listen
    # ------------------------------------------------------------------

    async def listen(
        self,
        *,
        notifications: dict[str, Any],
        snapshot: bool = True,
        coalesce_ms: int = 0,
    ) -> AsyncIterator[dict[str, Any]]:
        """Open a ``subscriptions/listen`` stream and yield its notifications.

        The first frame is the acknowledgment, which is returned by this method's
        checks and then yielded as the first item.  Frames are the server's legacy
        notification methods (``notifications/resources/updated``,
        ``notifications/<kind>/list_changed``, ``notifications/message``) with stream
        identity under ``params._meta``.  The iterator ends at ``event: end`` or EOF; a
        dropped-connection gap is reported by the ``seq``/``dropped`` fields, not
        repaired.
        """
        if self._http_client is None:
            raise McpCallError("HTTP client not connected", code=-32000)

        self._next_id += 1
        request_id = self._next_id
        body = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "subscriptions/listen",
            "params": {
                "notifications": notifications,
                "snapshot": snapshot,
                "coalesceMs": coalesce_ms,
            },
        }
        headers: dict[str, str] = {
            "content-type": "application/json",
            "accept": "text/event-stream",
            _PROTOCOL_HEADER: self._requested_protocol_version,
        }
        if self._session_id is not None:
            headers[_SESSION_HEADER] = self._session_id

        first = True
        buffer = ""
        async with self._http_client.stream(
            "POST", f"{self._url}/", content=json.dumps(body).encode(), headers=headers
        ) as resp:
            if resp.status_code >= 400:
                # The body is still the JSON-RPC response (-32602 for an undeliverable
                # stream, say), so surface its code rather than a generic HTTP error.
                text = (await resp.aread()).decode()
                payload = json.loads(text) if text.strip() else {}
                error = payload.get("error") or {}
                raise McpCallError(
                    error.get("message", f"HTTP {resp.status_code}"),
                    code=error.get("code", -32000),
                )
            content_type = resp.headers.get("content-type", "")
            if "text/event-stream" not in content_type:
                # The server answered with a JSON-RPC error instead of a stream.
                text = (await resp.aread()).decode()
                payload = json.loads(text) if text.strip() else {}
                error = payload.get("error") or {}
                raise McpCallError(
                    error.get("message", "subscriptions/listen was refused"),
                    code=error.get("code", -32000),
                )
            async for chunk in resp.aiter_text():
                buffer += chunk
                while "\n\n" in buffer:
                    block, buffer = buffer.split("\n\n", 1)
                    event = _parse_sse_event(block)
                    if event.name == "end":
                        return
                    data = event.data.strip()
                    if not data:
                        continue
                    frame = json.loads(data)
                    if first:
                        first = False
                        if frame.get("id") is not None and "result" in frame:
                            yield frame
                            continue
                    yield frame

    async def _push_loop(self) -> None:
        client = self._http_client
        if client is None or self._session_id is None:
            return
        try:
            push_headers = {
                "accept": "text/event-stream",
                _SESSION_HEADER: self._session_id,
            }
            if self._last_event_id is not None:
                # Resume where the previous stream broke, if the server kept the
                # events (an ``event_store``); a server without one ignores it.
                push_headers["last-event-id"] = self._last_event_id
            async with client.stream("GET", f"{self._url}/", headers=push_headers) as resp:
                if resp.status_code != 200:
                    _logger.debug(
                        "MCP streamable client: push channel unavailable (%d)",
                        resp.status_code,
                    )
                    return
                buffer = ""
                async for chunk in resp.aiter_text():
                    buffer += chunk
                    while "\n\n" in buffer:
                        event, buffer = buffer.split("\n\n", 1)
                        event_id = _sse_field(event, "id")
                        if event_id is not None:
                            self._last_event_id = event_id
                        for data in _iter_sse_data(event + "\n\n"):
                            if data.strip():
                                self._dispatch_message(data)
        except asyncio.CancelledError:
            raise
        except Exception:
            _logger.exception("MCP streamable client: push channel error")


def _sse_field(block: str, name: str) -> str | None:
    """The value of SSE field *name* in *block*, if present."""
    for line in block.splitlines():
        field, sep, value = line.partition(":")
        if sep and field == name:
            return value.strip()
    return None


def _same_origin(source: str, target: str) -> bool:
    """Compare scheme, host and port; relative same-origin redirects are permitted."""
    from urllib.parse import urlsplit

    a, b = urlsplit(source), urlsplit(target)

    def port(u: Any) -> int | None:
        return u.port or (443 if u.scheme == "https" else 80 if u.scheme == "http" else None)

    return (a.scheme.lower(), (a.hostname or "").lower(), port(a)) == (
        b.scheme.lower(),
        (b.hostname or "").lower(),
        port(b),
    )


class _SseEvent:
    """One parsed SSE block: its ``event:`` name and joined ``data:`` lines."""

    __slots__ = ("data", "name")

    def __init__(self, name: str, data: str) -> None:
        self.name = name
        self.data = data


def _parse_sse_event(block: str) -> _SseEvent:
    """Parse one SSE block (fields separated by ``\\n``)."""
    name = "message"
    data: list[str] = []
    for line in block.split("\n"):
        field, _, value = line.partition(":")
        if field == "event":
            name = value.lstrip()
        elif field == "data":
            data.append(value.removeprefix(" "))
    return _SseEvent(name, "\n".join(data))


def _iter_sse_data(text: str) -> list[str]:
    payloads: list[str] = []
    current: list[str] = []
    for line in text.splitlines():
        if line.startswith("data:"):
            current.append(line[5:].lstrip())
        elif not line.strip() and current:
            payloads.append("\n".join(current))
            current = []
    if current:
        payloads.append("\n".join(current))
    return payloads
