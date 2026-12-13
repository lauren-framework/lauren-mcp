"""The bundled client can service a URL-mode elicitation end to end.

Before this, ``_build_client_capabilities`` declared ``{"elicitation": {}}`` for
every client with an ``elicitation_handler``.  ``{}`` means form only ("For
backwards compatibility, an empty capabilities object is equivalent to declaring
support for form mode only"), so the server-side gate added in #147 refused every
URL elicitation and ``ctx.elicit_url`` was unreachable through the bundled
clients.  ``url_elicitation=True`` now declares ``{"form": {}, "url": {}}``, and
the handler receives ``mode: "url"`` with ``url`` and ``elicitationId``.

A real ``McpWebSocketClient`` talks to a real Lauren app served by uvicorn: the
client's reader loop and the server's per-connection message loop are the real
ones, so a server-initiated request arriving *during* ``tools/call`` is exercised
rather than simulated.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest

pytest.importorskip("uvicorn", reason="requires lauren-mcp[cli]")
pytest.importorskip("websockets", reason="requires lauren-mcp[ws]")

from lauren import LaurenFactory, module  # noqa: E402

from lauren_mcp import (  # noqa: E402
    McpCallError,
    McpServerModule,
    McpToolContext,
    mcp_server,
    mcp_tool,
)
from lauren_mcp._client._ws import McpWebSocketClient  # noqa: E402

pytestmark = pytest.mark.asyncio

_URL = "https://auth.example.com/authorize?state=abc"


@mcp_server("/mcp")
class _PayServer:
    @mcp_tool()
    async def pay(self, ctx: McpToolContext) -> str:
        """Ask the user to authorise an out-of-band flow."""
        result = await ctx.elicit_url("Authorise payment", _URL)
        return f"action={result.action}"


class _RecordingWsClient(McpWebSocketClient):
    """A WS client that keeps every frame it sends, so ``initialize`` is observable."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.frames: list[dict[str, Any]] = []

    async def _send_raw(self, obj: dict[str, Any]) -> None:
        self.frames.append(json.loads(json.dumps(obj)))
        await super()._send_raw(obj)

    def initialize_capabilities(self) -> dict[str, Any]:
        """The ``capabilities`` map this client actually put on the wire."""
        init = next(f for f in self.frames if f.get("method") == "initialize")
        return init["params"]["capabilities"]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_port(port: int, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.05)
    raise TimeoutError(f"server on port {port} did not start within {timeout}s")


@pytest.fixture(scope="module")
def ws_url() -> Iterator[str]:
    import uvicorn

    @module(imports=[McpServerModule.for_root(_PayServer, transport="ws")])
    class _App:
        pass

    app = LaurenFactory.create(_App)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        _wait_port(port)
        yield f"ws://127.0.0.1:{port}/mcp/ws"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


async def test_url_elicitation_reaches_the_handler_and_completes(ws_url: str) -> None:
    seen: list[dict[str, Any]] = []

    async def handler(params: dict[str, Any]) -> dict[str, Any]:
        seen.append(params)
        return {"action": "accept"}

    client = _RecordingWsClient(
        ws_url,
        max_retries=0,
        elicitation_handler=handler,
        url_elicitation=True,
    )
    await client.connect()
    try:
        assert client.initialize_capabilities()["elicitation"] == {"form": {}, "url": {}}
        result = await client.call_tool("pay", {})
    finally:
        await client.close()

    assert json.loads(json.dumps(result))["content"][0]["text"] == "action=accept"
    assert len(seen) == 1
    request = seen[0]
    assert request["mode"] == "url"
    assert request["url"] == _URL
    assert request["elicitationId"]
    assert request["message"] == "Authorise payment"
    assert "requestedSchema" not in request


async def test_form_only_client_still_declares_empty_and_is_refused(ws_url: str) -> None:
    """The rule is not weakened: no URL support means form-only ``{}``."""
    client = _RecordingWsClient(
        ws_url, max_retries=0, elicitation_handler=lambda params: {"action": "accept"}
    )
    await client.connect()
    try:
        assert client.initialize_capabilities()["elicitation"] == {}
        with pytest.raises(McpCallError) as excinfo:
            await client.call_tool("pay", {})
    finally:
        await client.close()

    # The server refuses with the spec's -32021 and names what it needs.
    assert excinfo.value.code == -32021
