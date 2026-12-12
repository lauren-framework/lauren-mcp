"""Newline-delimited JSON-RPC server for local MCP subprocesses.

The HTTP transports are exposed through Lauren controllers, while stdio is a
small process-level gateway.  Keeping the gateway here lets the CLI launch any
``@mcp_server`` class through the same Lauren module and handler registration
path as the network transports.
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

from lauren_mcp._server._binding import CURRENT_BINDING, TransportBinding
from lauren_mcp._server._cancel import handle_cancel, is_cancel_notification
from lauren_mcp._server._dispatcher import McpDispatcher
from lauren_mcp._server._meta_envelope import parse_client_capabilities
from lauren_mcp._types import (
    JsonRpcNotification,
    JsonRpcRequest,
    McpErrorCode,
    build_error_response,
    parse_message,
)

#: stdin/stdout is exactly one connection, so every request shares this key.
_STDIO_CONNECTION = "stdio"


async def run_stdio_server(app: Any) -> None:
    """Serve *app* over stdin/stdout until the client closes stdin.

    MCP stdio messages are one JSON-RPC object per line.  Notifications are
    handled without writing a response, as required by JSON-RPC 2.0.  Server
    output is written only to stdout as protocol messages; application logs
    should use stderr.
    """

    await app.startup()
    dispatcher: McpDispatcher = await app.container.resolve(McpDispatcher)

    reader = asyncio.StreamReader()
    protocol = asyncio.StreamReaderProtocol(reader)
    loop = asyncio.get_running_loop()
    await loop.connect_read_pipe(lambda: protocol, sys.stdin)

    # In-flight request tasks: requests run concurrently so the read loop can
    # observe notifications/cancelled while a call is still running.
    pending: set[asyncio.Task[None]] = set()
    # One connection, one binding: ``initialize`` records the peer's capabilities
    # on it (legacy requests carry no ``_meta`` envelope to read them from), and
    # every later request inherits them.
    binding = TransportBinding(subscription_key=_STDIO_CONNECTION)

    try:
        while True:
            line = await reader.readline()
            if not line:
                break
            if not line.strip():
                continue

            try:
                message = parse_message(line)
            except Exception as exc:  # noqa: BLE001
                parse_error = build_error_response(
                    id=None,
                    code=McpErrorCode.PARSE_ERROR,
                    message=f"Parse error: {exc}",
                )
                _write_message(parse_error.to_json())
                continue

            if isinstance(message, JsonRpcRequest):
                task = asyncio.create_task(_dispatch_and_write(dispatcher, message, binding))
                pending.add(task)
                task.add_done_callback(pending.discard)
            elif isinstance(message, JsonRpcNotification):
                await _handle_notification(dispatcher, message)
            # Responses are client-side messages and are not expected on the
            # server stdin; ignore them rather than echoing them back.
    finally:
        # Let in-flight calls finish so a closing stdin does not truncate results.
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        await app.shutdown()


async def _dispatch_and_write(
    dispatcher: McpDispatcher, message: JsonRpcRequest, binding: TransportBinding
) -> None:
    """Dispatch one request and write its response unless the peer cancelled it."""

    if message.method == "initialize":
        params = message.params if isinstance(message.params, dict) else {}
        binding.client_capabilities = parse_client_capabilities(params.get("capabilities"))

    # stdio has exactly one connection: the binding gives dispatch a cancel key.
    token = CURRENT_BINDING.set(binding)
    try:
        response = await dispatcher.dispatch(message)
    finally:
        CURRENT_BINDING.reset(token)
    if dispatcher.was_peer_cancelled(message.id, _STDIO_CONNECTION):
        return
    _write_message(response.to_json())


async def _handle_notification(dispatcher: McpDispatcher, message: JsonRpcNotification) -> None:
    """Handle the stdio notifications that affect dispatcher state."""

    if is_cancel_notification(message.method):
        handle_cancel(dispatcher, message.method, message.params, connection=_STDIO_CONNECTION)


def _write_message(raw: str) -> None:
    """Write one protocol message without allowing stdout buffering."""

    sys.stdout.write(json.dumps(json.loads(raw), separators=(",", ":")) + "\n")
    sys.stdout.flush()
