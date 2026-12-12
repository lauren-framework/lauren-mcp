"""A tiny MCP server the inspector examples and scenarios use.

Two tools (`add`, `greet`), one resource and one prompt: enough to exercise schemas,
`--call`, `--raw` and a scenario's assertions without needing a sandbox or a network.

    lmcp inspect examples/demo_server.py
    lmcp inspect examples/demo_server.py --call add --args '{"a": 1, "b": 2}' --raw
"""

from __future__ import annotations

from lauren import LaurenFactory, module

from lauren_mcp import McpServerModule, mcp_prompt, mcp_resource, mcp_server, mcp_tool


@mcp_server("/demo")
class DemoServer:
    """The reference server for the `lmcp inspect` examples."""

    @mcp_tool()
    async def add(self, a: float, b: float) -> float:
        """Add two numbers and return the sum.

        Args:
            a: The first addend.
            b: The second addend.
        """
        return a + b

    @mcp_tool()
    async def greet(self, name: str = "world") -> str:
        """Greet someone by name."""
        return f"Hello, {name}!"

    @mcp_resource("mem://demo/readme")
    async def readme(self) -> str:
        """A resource with no external dependency."""
        return "The demo server has two tools: add and greet."

    @mcp_prompt()
    async def summarise(self, topic: str) -> str:
        """A prompt that takes one argument."""
        return f"Summarise {topic} in one sentence."


@module(imports=[McpServerModule.for_root(DemoServer, transport="streamable")])
class DemoApp:
    """The Lauren app that mounts :class:`DemoServer`."""


if __name__ == "__main__":
    LaurenFactory.create(DemoApp)
