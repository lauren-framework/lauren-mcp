"""A missing client capability is -32021, not a tool failure.

The spec's `MissingRequiredClientCapabilityError` carries `data.requiredCapabilities`
and its example is precisely elicitation:

    {"code": -32021, "message": "Server requires the elicitation capability ...",
     "data": {"requiredCapabilities": {"elicitation": {}}}}
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from lauren import LaurenFactory, module
from lauren.testing import TestClient

from lauren_mcp import McpServerModule, McpToolContext, mcp_server, mcp_tool
from lauren_mcp._era import META_REVISION_KEY
from lauren_mcp._mcp_version import MODERN


@mcp_server("/mcp")
class _NeedsInput:
    @mcp_tool()
    async def ask(self, ctx: McpToolContext) -> str:
        """Needs the client's elicitation capability."""
        answer = await ctx.elicit("Name?", str)
        return str(answer.content)

    @mcp_tool()
    async def go(self, ctx: McpToolContext) -> str:
        """Needs the client's URL-elicitation capability."""
        await ctx.elicit_url("Authorise", "https://example.com/a")
        return "ok"


def _client() -> TestClient:
    @module(imports=[McpServerModule.for_root(_NeedsInput, transport="streamable", stateless_http=True)])
    class _App:
        pass

    app = LaurenFactory.create(_App)
    TestClient(app)
    return TestClient(app)


def _call(c: TestClient, name: str, caps: dict[str, Any]) -> dict[str, Any]:
    body = {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {
            "name": name, "arguments": {},
            "_meta": {
                META_REVISION_KEY: MODERN,
                "io.modelcontextprotocol/clientInfo": {"name": "t", "version": "0"},
                "io.modelcontextprotocol/clientCapabilities": caps,
            },
        },
    }
    return c.post(
        "/mcp/", content=json.dumps(body).encode(),
        headers={"content-type": "application/json"},
    ).json()


def test_missing_elicitation_is_32021_not_is_error() -> None:
    reply = _call(_client(), "ask", caps={})
    assert "error" in reply, reply
    err = reply["error"]
    assert err["code"] == -32021
    assert err["data"]["requiredCapabilities"] == {"elicitation": {}}
    assert "isError" not in json.dumps(reply)


def test_missing_url_capability_names_the_url_sub_capability() -> None:
    reply = _call(_client(), "go", caps={"elicitation": {}})
    assert "error" in reply, reply
    err = reply["error"]
    assert err["code"] == -32021
    assert err["data"]["requiredCapabilities"] == {"elicitation": {"url": {}}}


def test_only_the_missing_capability_maps_to_32021() -> None:
    """A different error must not be reported as -32021."""
    from lauren_mcp._server._dispatcher import McpMissingClientCapability

    err = McpMissingClientCapability(RuntimeError("something else"))
    assert err.required_capabilities == {}
    # and the real ones name what they need
    from lauren_mcp._types import McpElicitationNotAvailable

    assert McpElicitationNotAvailable("x").required_capabilities == {"elicitation": {}}
