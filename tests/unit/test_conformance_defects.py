"""Regression tests for the defects the official conformance suite reported."""

from __future__ import annotations

import pytest

from lauren_mcp._server._dispatcher import McpForbiddenError, McpInvalidParamsError
from lauren_mcp._types import JsonRpcRequest
from lauren_mcp.server import mcp_prompt, mcp_server
from lauren_mcp.server._handlers import (
    make_prompts_list_handler,
    make_resources_read_handler,
    make_tools_call_handler,
)
from lauren_mcp.server._meta import McpResourceMeta, McpToolMeta


def _req(method: str, params: dict | None = None) -> JsonRpcRequest:
    return JsonRpcRequest(method=method, params=params, id=1)


class _Srv:
    async def boom(self) -> str:
        raise RuntimeError("kaboom")

    async def silent(self) -> str:
        raise KeyError

    async def forbidden(self) -> str:
        raise McpForbiddenError("nope", "G")

    async def invalid(self) -> str:
        raise McpInvalidParamsError("x", "bad")

    async def text(self) -> str:
        return "hello"


def _tool(name: str) -> McpToolMeta:
    return McpToolMeta(
        name=name,
        description="d",
        input_schema={
            "type": "object",
            "properties": {},
        },
        method_name=name,
    )


async def test_tool_exception_becomes_is_error_result() -> None:
    handler = make_tools_call_handler(_Srv(), [_tool("boom")])
    result = await handler(_req("tools/call", {"name": "boom", "arguments": {}}))
    assert result["isError"] is True
    assert result["content"] == [{"type": "text", "text": "kaboom"}]


async def test_tool_exception_without_message_still_has_text() -> None:
    handler = make_tools_call_handler(_Srv(), [_tool("silent")])
    result = await handler(_req("tools/call", {"name": "silent", "arguments": {}}))
    assert result["isError"] is True
    assert result["content"][0]["text"]


@pytest.mark.parametrize(
    "name,exc", [("forbidden", McpForbiddenError), ("invalid", McpInvalidParamsError)]
)
async def test_protocol_errors_stay_protocol_errors(name: str, exc: type) -> None:
    handler = make_tools_call_handler(_Srv(), [_tool(name)])
    with pytest.raises(exc):
        await handler(_req("tools/call", {"name": name, "arguments": {}}))


async def test_unknown_tool_stays_protocol_error() -> None:
    handler = make_tools_call_handler(_Srv(), [_tool("text")])
    with pytest.raises(ValueError, match="Unknown tool"):
        await handler(_req("tools/call", {"name": "nope", "arguments": {}}))


async def test_text_resource_without_declared_mime_type_defaults_to_text_plain() -> None:
    meta = McpResourceMeta(
        uri_template="test://t", name="t", description=None, mime_type=None, method_name="text"
    )
    handler = make_resources_read_handler(_Srv(), [meta])
    result = await handler(_req("resources/read", {"uri": "test://t"}))
    assert result["contents"][0]["mimeType"] == "text/plain"
    assert result["contents"][0]["text"] == "hello"


async def test_text_resource_declared_mime_type_wins() -> None:
    meta = McpResourceMeta(
        uri_template="test://t",
        name="t",
        description=None,
        mime_type="text/markdown",
        method_name="text",
    )
    handler = make_resources_read_handler(_Srv(), [meta])
    result = await handler(_req("resources/read", {"uri": "test://t"}))
    assert result["contents"][0]["mimeType"] == "text/markdown"


async def test_prompt_arguments_omit_description_when_undocumented() -> None:
    @mcp_server("/m")
    class S:
        @mcp_prompt()
        async def p(self, documented: str, bare: str) -> str:
            """A prompt.

            Args:
                documented: Has docs.
            """
            return documented + bare

    from lauren_mcp.server._meta import MCP_PROMPT_META

    meta = getattr(S.p, MCP_PROMPT_META)
    result = await make_prompts_list_handler([meta])(_req("prompts/list"))
    args = {a["name"]: a for a in result["prompts"][0]["arguments"]}
    assert args["documented"]["description"] == "Has docs."
    assert "description" not in args["bare"]
    assert all(v is not None for a in args.values() for v in a.values())
