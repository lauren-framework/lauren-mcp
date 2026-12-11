"""Consumer-side typing fixture: `mypy --strict` must see through the decorators.

This file is not collected as a runtime test (there is no `test_` function that
asserts); it is type-checked by the `typing` CI job, which is what proves PEP 561
holds for a consumer and not only inside this package.
"""

from __future__ import annotations

from typing import Any, reveal_type

from lauren_mcp import mcp_prompt, mcp_resource, mcp_server, mcp_tool


@mcp_server("/mcp")
class Server:
    @mcp_tool()
    async def add(self, a: int, b: int) -> int:
        """Add two integers."""
        return a + b

    @mcp_resource("mem://item/{key}")
    async def item(self, key: str) -> str:
        """Read an item."""
        return key

    @mcp_prompt()
    async def greet(self, name: str) -> str:
        """Greet someone."""
        return f"hello {name}"


async def _exercise() -> None:
    server = Server()
    # The decorators return the method unchanged, so a consumer keeps its signature.
    reveal_type(server.add)
    reveal_type(server.item)
    await server.add(1, 2)
    await server.add(a=1, b=2)
    await server.item("k")
    await server.greet("ada")


def _accepts_any(value: Any) -> None:
    _ = value
