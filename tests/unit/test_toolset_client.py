"""Client-side toolset pinning, TOFU and untrusted-response handling."""

from __future__ import annotations

from typing import Any

import pytest

from lauren_mcp._client._base_remote import _McpBaseRemoteClient
from lauren_mcp import McpToolsetDigestMismatch
from lauren_mcp._toolset_digest import compute_toolset_digest


class _Client(_McpBaseRemoteClient):
    def __init__(self, result: dict[str, Any], **kw: Any) -> None:
        super().__init__(**kw)
        self.result = result
        self.sent: list[dict[str, Any]] = []

    async def _send_raw(self, obj: dict[str, Any]) -> None:
        self.sent.append(obj)

    async def _start_connection(self) -> None:
        pass

    async def _close_connection(self) -> None:
        pass

    async def connect(self) -> None:
        pass

    async def close(self) -> None:
        pass

    async def _request(self, method: str, params: Any = None) -> Any:
        return self.result


TOOLS = [{"name": "read", "description": "Read", "inputSchema": {"type": "object"}}]
DIGEST = compute_toolset_digest(TOOLS)


async def test_fixed_pin_accepts_matching_tools_list() -> None:
    client = _Client(
        {"tools": TOOLS, "_meta": {"lauren-mcp/toolsetDigest": DIGEST}}, pin_toolset_digest=DIGEST
    )
    got = await client.list_tools()
    assert [t.name for t in got] == ["read"]


async def test_fixed_pin_rejects_mismatch() -> None:
    client = _Client(
        {"tools": TOOLS, "_meta": {"lauren-mcp/toolsetDigest": "sha256:wrong"}},
        pin_toolset_digest=DIGEST,
    )
    with pytest.raises(McpToolsetDigestMismatch):
        await client.list_tools()


async def test_fixed_pin_rejects_missing_digest() -> None:
    client = _Client({"tools": TOOLS}, pin_toolset_digest=DIGEST)
    with pytest.raises(McpToolsetDigestMismatch) as exc:
        await client.list_tools()
    assert exc.value.actual is None


async def test_tofu_records_then_calls_change_handler_without_repinning() -> None:
    changed: list[tuple[str | None, str]] = []
    client = _Client(
        {"tools": TOOLS, "_meta": {"lauren-mcp/toolsetDigest": DIGEST}},
        pin_toolset_digest="tofu",
        on_toolset_change=lambda old, new: changed.append((old, new)),
    )
    await client.list_tools()
    client.result = {
        "tools": [{"name": "write"}],
        "_meta": {"lauren-mcp/toolsetDigest": "sha256:new"},
    }
    await client.list_tools(force_refresh=True)
    assert client._observed_toolset_digest == "sha256:new"
    assert changed == [(DIGEST, "sha256:new")]


def test_same_origin_helper() -> None:
    from lauren_mcp._client._streamable import _same_origin

    assert _same_origin("https://example.test/mcp", "https://example.test/mcp/")
    assert not _same_origin("https://example.test/mcp", "https://evil.test/mcp")
    assert not _same_origin("https://example.test/mcp", "http://example.test/mcp")
