"""`icons` on the metadata types the spec marks `extends ... Icons`."""

from __future__ import annotations

from lauren_mcp import mcp_tool
from lauren_mcp._types import Icon, Implementation
from lauren_mcp.server._handlers import _tool_list_entry


def test_icon_serialises_only_what_is_set() -> None:
    assert Icon(src="https://x/i.png").to_dict() == {"src": "https://x/i.png"}
    assert Icon(
        src="https://x/i.svg", mimeType="image/svg+xml", sizes=["any"], theme="dark"
    ).to_dict() == {
        "src": "https://x/i.svg",
        "mimeType": "image/svg+xml",
        "sizes": ["any"],
        "theme": "dark",
    }


def test_implementation_accepts_icons() -> None:
    impl = Implementation(name="srv", version="1", icons=[Icon(src="https://x/i.png")])
    assert impl.icons[0].src == "https://x/i.png"


def test_decorator_icons_reach_tools_list() -> None:
    icons = [{"src": "https://x/i.png", "mimeType": "image/png", "sizes": ["48x48"]}]

    @mcp_tool(icons=icons)
    async def with_icon(a: int) -> int:
        """Doc."""
        return a

    entry = _tool_list_entry(with_icon.__mcp_tool_meta__)
    assert entry["icons"] == icons


def test_no_icons_means_no_key() -> None:
    @mcp_tool()
    async def plain(a: int) -> int:
        """Doc."""
        return a

    assert "icons" not in _tool_list_entry(plain.__mcp_tool_meta__)
