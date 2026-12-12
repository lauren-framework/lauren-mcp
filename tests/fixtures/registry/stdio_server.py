"""Fixture MCP server used by the registry stdio tests."""

from __future__ import annotations

from lauren_mcp.server._decorators import mcp_server, mcp_tool


@mcp_server("/mcp")
class StdioServer:
    """A local filesystem tools server."""

    @mcp_tool(title="Read File")
    async def read_file(self, path: str) -> str:
        """Read a file."""
        return ""
