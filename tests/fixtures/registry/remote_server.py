"""Fixture MCP server used by the registry manifest tests.

A Streamable HTTP server with two titled tools, so ``registry-init`` derives a
description from the docstring plus the tool titles.
"""

from __future__ import annotations

from lauren_mcp.server._decorators import mcp_server, mcp_tool


@mcp_server("/mcp", transport="streamable")
class RemoteServer:
    """Weather forecasts for Acme customers.

    Second paragraph of the docstring is not part of the manifest description.
    """

    @mcp_tool(title="Get Forecast", description="Return the forecast for a city.")
    async def forecast(self, city: str) -> str:
        """Return the forecast for *city*."""
        return f"sunny in {city}"

    @mcp_tool(title="Get Alerts")
    async def alerts(self, city: str) -> list[str]:
        """Return active alerts for *city*."""
        return []
