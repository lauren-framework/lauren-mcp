"""A modern client request actually reaches the server sessionlessly."""

from __future__ import annotations

import json
from typing import Any

import pytest

httpx = pytest.importorskip("httpx")

from lauren import LaurenFactory, module  # noqa: E402
from lauren.testing import AsyncTestClient  # noqa: E402

from lauren_mcp import (  # noqa: E402
    McpServerModule,
    McpToolContext,
    mcp_server,
    mcp_tool,
)
from lauren_mcp._client._base_remote import _McpBaseRemoteClient  # noqa: E402
from lauren_mcp._mcp_version import MODERN  # noqa: E402


@mcp_server("/mcp")
class _Server:
    @mcp_tool()
    async def add(self, a: int, b: int) -> int:
        """Add."""
        return a + b


def _app() -> Any:
    @module(imports=[McpServerModule.for_root(_Server, transport="streamable")])
    class _App:
        pass

    return LaurenFactory.create(_App)


class _AsgiClient(_McpBaseRemoteClient):
    """Remote client whose transport is the in-process ASGI app."""

    def __init__(self, app: Any, **kw: Any) -> None:
        super().__init__(**kw)
        self._app = app
        self.sent: list[dict[str, Any]] = []
        self.replies: list[dict[str, Any]] = []

    async def _start_connection(self) -> None:
        self._transport = httpx.ASGITransport(app=self._app)
        self._http = httpx.AsyncClient(
            transport=self._transport, base_url="http://localhost"
        )

    async def _close_connection(self) -> None:
        await self._http.aclose()

    async def connect(self) -> None:
        await self._start_connection()

    async def close(self) -> None:
        await self._close_connection()

    async def _send_raw(self, obj: dict[str, Any]) -> None:
        self.sent.append(obj)
        resp = await self._http.post(
            "/mcp/",
            content=json.dumps(obj).encode(),
            headers={"content-type": "application/json", "accept": "application/json"},
        )
        self.replies.append({"status": resp.status_code, "body": resp.text})
        # Deliver the server's reply to the pending future, as a real transport would.
        fut = self._pending.get(obj.get("id"))
        if fut is not None and not fut.done() and resp.status_code == 200:
            fut.set_result(json.loads(resp.text)["result"])


async def test_modern_request_is_accepted_without_a_session() -> None:
    app = _app()
    async with AsyncTestClient(app, base_url="http://localhost"):
        pass  # trigger @post_construct
    client = _AsgiClient(app, era="modern")
    client._negotiated_protocol_version = MODERN
    await client.connect()
    try:
        await client._request("tools/list", {})
    finally:
        await client.close()

    sent = client.sent[-1]
    assert sent["params"]["_meta"]["io.modelcontextprotocol/protocolVersion"] == MODERN
    reply = client.replies[-1]
    assert reply["status"] == 200, reply
    assert "mcp-session-id" not in reply["body"].lower()
    assert '"tools"' in reply["body"]


@mcp_server("/mcp")
class _NeedsInput:
    @mcp_tool()
    async def greet(self, ctx: McpToolContext) -> str:
        """Ask for a name once, then greet."""
        answer = await ctx.request_input(
            key="name",
            message="Name?",
            schema={"type": "object", "properties": {"name": {"type": "string"}},
                    "required": ["name"]},
        )
        return f"hello {answer['name']}"


async def _answer(key: str, request: Any) -> dict[str, Any]:
    return {"action": "accept", "content": {"name": "Ada"}}


async def test_bundled_client_drives_an_mrtr_round_trip() -> None:
    """The whole path: modern _meta out, input_required back, resume, complete."""
    from lauren_mcp import MrtrStateCodec
    from lauren_mcp._client._mrtr import call_tool_with_mrtr

    codec = MrtrStateCodec(secret=b"k" * 32)

    @module(
        imports=[
            McpServerModule.for_root(
                _NeedsInput, transport="streamable", stateless_http=True, mrtr_codec=codec
            )
        ]
    )
    class _App:
        pass

    app = LaurenFactory.create(_App)
    async with AsyncTestClient(app, base_url="http://localhost"):
        pass

    # A modern peer must declare the capability it is being asked to fulfil.
    client = _AsgiClient(app, era="modern", elicitation_handler=lambda params: {})
    client._negotiated_protocol_version = MODERN
    await client.connect()
    try:
        result = await call_tool_with_mrtr(
            client,
            "greet",
            {},
            on_input=_answer,
        )
    finally:
        await client.close()

    assert "hello Ada" in json.dumps(result)
    assert client.sent[0]["params"]["_meta"]["io.modelcontextprotocol/protocolVersion"] == MODERN
    second = [frame for frame in client.sent if "requestState" in frame.get("params", {})]
    assert second, "the retry must carry the server's requestState"
