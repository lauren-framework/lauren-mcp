"""MCP client over stdio (subprocess) transport."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import signal
from asyncio.subprocess import PIPE
from collections.abc import Callable, Mapping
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
    ToolExecution,
    ToolSchema,
    parse_message,
)

from ._features import _VALID_LOG_LEVELS, _ClientFeaturesMixin
from ._otel_client import inject_trace_context, instrument_send_raw
from ._protocol import _METHOD_CANCELLED, _METHOD_DISCOVER, McpCallError, McpClientProtocol

__all__ = ["McpCallError", "McpStdioClient"]

_logger = logging.getLogger(__name__)


class McpStdioClient(_ClientFeaturesMixin, McpClientProtocol):
    """MCP client that communicates with a subprocess over stdin/stdout.

    Each JSON-RPC message is a single newline-terminated JSON line.
    The subprocess is started fresh on :meth:`connect`; on :meth:`close`
    it receives SIGTERM followed (after 3 s) by SIGKILL if it has not
    already exited.

    Parameters
    ----------
    command:
        Sequence of strings forming the subprocess command, e.g.
        ``["python", "-m", "my_mcp_server"]``.
    client_info:
        Optional :class:`~lauren_mcp._types.Implementation` describing
        this client sent in the ``initialize`` handshake.
    max_retries:
        How many times to restart the subprocess after EOF before giving
        up.  Defaults to ``3``.
    startup_timeout:
        Seconds to wait for the ``initialize`` response before raising
        ``asyncio.TimeoutError``.  Defaults to ``10.0``.
    cwd:
        Optional working directory for the child process.
    env:
        Optional complete child environment. The argv is passed directly to
        ``create_subprocess_exec`` and is never interpreted by a shell.
    """

    def __init__(
        self,
        command: list[str] | tuple[str, ...],
        *,
        client_info: Implementation | None = None,
        max_retries: int = 3,
        startup_timeout: float = 10.0,
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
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
        on_toolset_change: Callable[[str | None, str], Any] | None = None,
        cancel_on_cancel: bool = True,
        discover_timeout: float = 2.0,
    ) -> None:
        self._command = command
        self._client_info = client_info or Implementation(
            name="lauren-mcp-stdio-client", version="1.0.0"
        )
        self._max_retries = max_retries
        self._startup_timeout = startup_timeout
        self._cancel_on_cancel = cancel_on_cancel
        self._discover_timeout = discover_timeout
        self._cwd = cwd
        self._env = dict(env) if env is not None else None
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

        # Internal state (reset by _start_process)
        self._proc: asyncio.subprocess.Process | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._stderr_tail: list[str] = []
        self._pending: dict[int, asyncio.Future[Any]] = {}
        #: Ids an explicit cancel() has already asked the server to stop.
        self._cancelled_ids: set[str | int] = set()
        self._notification_listeners: list[Callable[[JsonRpcNotification], None]] = []
        self._next_id: int = 0
        self._initialized: bool = False
        self._retry_count: int = 0
        instrument_send_raw(self)

    # ------------------------------------------------------------------
    # Public lifecycle
    # ------------------------------------------------------------------

    async def connect(self) -> None:
        """Start the subprocess and settle the era (probe or handshake)."""
        await self._start_process()
        self._list_cache.invalidate()
        if await self._settle_era(self.discover) == "legacy":
            await self._handshake()

    async def close(self) -> None:
        """Terminate the subprocess and cancel the reader task."""
        if self._reader_task and not self._reader_task.done():
            self._reader_task.cancel()
            try:  # noqa: SIM105
                await self._reader_task
            except (asyncio.CancelledError, Exception):
                pass
            self._reader_task = None
        if self._stderr_task and not self._stderr_task.done():
            self._stderr_task.cancel()
            try:  # noqa: SIM105
                await self._stderr_task
            except (asyncio.CancelledError, Exception):
                pass
            self._stderr_task = None

        proc = self._proc
        if proc is not None and proc.returncode is None:
            try:
                self._signal_process(proc, signal.SIGTERM)
                try:
                    await asyncio.wait_for(proc.wait(), timeout=3.0)
                except TimeoutError:
                    self._signal_process(proc, signal.SIGKILL)
                    await proc.wait()
            except (ProcessLookupError, PermissionError):
                pass
        self._proc = None
        self._initialized = False

        # Fail any lingering pending futures
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(McpCallError("Client closed", code=-32000))
        self._pending.clear()

    # ------------------------------------------------------------------
    # Internal: process management
    # ------------------------------------------------------------------

    async def _start_process(self) -> None:
        """Launch the subprocess and start the background reader task."""
        self._proc = await asyncio.create_subprocess_exec(
            *self._command,
            stdin=PIPE,
            stdout=PIPE,
            stderr=PIPE,
            cwd=self._cwd,
            env=self._env,
            start_new_session=os.name == "posix",
        )
        self._pending = {}
        self._next_id = 0
        # Ids are reused after a restart, so a cancel recorded against the old
        # process must not block one for the new process's request with the same id.
        self._cancelled_ids = set()
        self._initialized = False
        self._reader_task = asyncio.create_task(self._read_loop())
        self._stderr_tail = []
        stderr = getattr(self._proc, "stderr", None)
        if stderr is not None:
            self._stderr_task = asyncio.create_task(self._read_stderr(stderr))

    async def _read_stderr(self, stream: Any) -> None:
        """Drain stderr without treating it as MCP protocol data.

        Keep only a bounded tail for diagnostics.  The caller decides whether
        and how to redact it before exposing it to a user or event sink.
        """
        while True:
            line = await stream.readline()
            if not line:
                return
            text = line.decode("utf-8", errors="replace").rstrip()
            if text:
                self._stderr_tail.append(text[-2048:])
                self._stderr_tail = self._stderr_tail[-16:]

    @property
    def stderr_tail(self) -> str:
        """Return the bounded stderr tail captured from the child process."""
        return "\n".join(self._stderr_tail)

    @staticmethod
    def _signal_process(proc: asyncio.subprocess.Process, sig: signal.Signals) -> None:
        """Signal the owned process group, falling back to the child only."""
        pid = getattr(proc, "pid", None)
        if os.name == "posix" and isinstance(pid, int) and pid > 0:
            try:
                os.killpg(pid, sig)
                return
            except ProcessLookupError:
                raise
            except PermissionError:
                raise
        if sig == signal.SIGKILL:
            proc.kill()
        else:
            proc.terminate()

    # ------------------------------------------------------------------
    # Internal: handshake
    # ------------------------------------------------------------------

    async def _handshake(self) -> None:
        self._list_cache.invalidate()  # never serve a list from a previous connection
        """Send ``initialize`` and await the response, then confirm with notification."""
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
        _logger.debug("MCP stdio handshake complete: %s", result)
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
    # Internal: request / send / read loop
    # ------------------------------------------------------------------

    async def _request(self, method: str, params: Any = None) -> Any:
        """Send a JSON-RPC request and await its response future.

        Same two guarantees as the remote transports: task cancellation sends
        ``notifications/cancelled`` and re-raises ``CancelledError`` unchanged, and
        ``_pending`` is emptied on every path so nothing leaks.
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
            self._pending.pop(req_id, None)

    async def _send_raw(self, obj: dict[str, Any]) -> None:
        """Encode *obj* as JSON + newline and write it to the process stdin."""
        if self._proc is None or self._proc.stdin is None:
            raise McpCallError("Not connected", code=-32000)
        line = json.dumps(obj) + "\n"
        self._proc.stdin.write(line.encode())
        await self._proc.stdin.drain()

    async def _read_loop(self) -> None:
        """Read newline-delimited JSON from stdout and dispatch messages."""
        proc = self._proc
        if proc is None or proc.stdout is None:
            return

        try:
            while True:
                line_bytes = await proc.stdout.readline()
                if not line_bytes:
                    # EOF — process exited or closed stdout
                    break
                raw = line_bytes.decode("utf-8", errors="replace").strip()
                if not raw:
                    continue
                try:
                    msg = parse_message(raw)
                except Exception as exc:
                    _logger.warning("MCP stdio: parse error — %s", exc)
                    continue
                self._dispatch(msg)
        except asyncio.CancelledError:
            raise
        except Exception:
            _logger.exception("MCP stdio: unexpected error in read loop")

        # EOF reached — fail all pending futures
        _error = McpCallError("Subprocess exited unexpectedly", code=-32000)
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_exception(_error)
        self._pending.clear()

        # Attempt reconnect if budget allows
        if self._retry_count < self._max_retries:
            self._retry_count += 1
            _logger.warning(
                "MCP stdio: subprocess EOF — retrying (%d/%d)",
                self._retry_count,
                self._max_retries,
            )
            try:
                await self._start_process()
                await self._handshake()
            except Exception:
                _logger.exception("MCP stdio: reconnect attempt failed")
        else:
            _logger.error(
                "MCP stdio: subprocess exited and max retries (%d) exceeded",
                self._max_retries,
            )

    def _dispatch(
        self,
        msg: JsonRpcRequest | JsonRpcNotification | JsonRpcResponse | JsonRpcErrorResponse,
    ) -> None:
        """Route a parsed message to the appropriate future or listener."""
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
                    _logger.exception("MCP stdio: notification listener error")
            return

        # Server-initiated requests (roots/list, sampling, elicitation, ping)
        if isinstance(msg, JsonRpcRequest):
            self._handle_server_request(msg)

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
        result = await self._request(
            "tools/call",
            {
                "name": name,
                "arguments": arguments or {},
                **({"requestState": request_state} if request_state is not None else {}),
                **({"inputResponses": input_responses} if input_responses is not None else {}),
            },
        )
        return result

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
        result = await self._request("resources/read", {"uri": uri})
        return result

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
        result = await self._request(
            "prompts/get",
            {"name": name, "arguments": arguments or {}},
        )
        return result

    async def ping(self) -> None:
        await self._request("ping")

    async def discover(self, *, timeout: float | None = None) -> dict[str, Any] | None:
        """Call ``server/discover``; ``None`` when the server is legacy or too slow.

        Starts the subprocess if it is not running, so the probe can be issued before
        the handshake or by a caller that has not called :meth:`connect` yet.
        """
        if self._proc is None:
            await self._start_process()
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
