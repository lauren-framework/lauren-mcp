"""`for_root(host_profile=...)` subtracts before advertising; default is unchanged."""

from __future__ import annotations

from typing import Any

from lauren import LaurenFactory, module

from lauren_mcp import McpServerModule, mcp_prompt, mcp_resource, mcp_server, mcp_tool


@mcp_server("/mcp")
class _Server:
    @mcp_tool()
    async def ping_tool(self) -> str:
        """Ping."""
        return "pong"

    @mcp_resource("mem://a")
    async def a(self) -> str:
        """A."""
        return "a"

    @mcp_prompt()
    async def p(self) -> str:
        """P."""
        return "p"


def _module_cls(**kw: Any) -> type:
    @module(imports=[McpServerModule.for_root(_Server, transport="ws", **kw)])
    class _App:
        pass

    LaurenFactory.create(_App)
    return _App


def _declared_caps(module_cls: type) -> dict[str, Any]:
    """Read what the generated module advertises, without starting a server."""
    meta = getattr(module_cls, "__lauren_metadata__", None) or {}
    return meta


def test_no_profile_advertises_everything() -> None:
    from lauren_mcp._hosts import capabilities_for

    assert capabilities_for(None) == (True, True, True)


def test_zed_profile_drops_resources_subscribe() -> None:
    from lauren_mcp._hosts import capabilities_for

    assert capabilities_for("zed") == (True, True, False)


def test_devin_profile_drops_resources_and_prompts() -> None:
    from lauren_mcp._hosts import capabilities_for

    assert capabilities_for("devin") == (False, False, False)


def test_module_builds_with_a_profile() -> None:
    # Constructing the module must not raise, and the default path must still work.
    _module_cls(host_profile="devin")
    _module_cls()
