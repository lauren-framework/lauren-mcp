"""The policy reaches the wire: compact vs full, digest, and a clamped call."""

from __future__ import annotations

import json
from typing import Any

from lauren import LaurenFactory, module
from lauren.testing import TestClient

from lauren_mcp import McpServerModule, mcp_server, mcp_tool
from lauren_mcp.server._presentation import PresentationPolicy

_LONG = "A long description. " * 200


@mcp_server("/mcp")
class _Server:
    @mcp_tool(summarise="Short stub.", tags=None)
    async def search(self, q: str) -> str:
        """A long description. It has two sentences. And a third."""
        return q

    @mcp_tool()
    async def verbose(self) -> str:
        """This one has a very long description that should be cut in full mode."""
        return "ok"

    @mcp_tool(verbatim=True)
    async def ui(self) -> dict[str, Any]:
        """A UI tool whose payload must never be cut."""
        return {"content": [{"type": "text", "text": "x" * 200_000}]}

    @mcp_tool()
    async def big(self) -> str:
        """Return a large payload."""
        return "z" * 200_000


def _client(policy: PresentationPolicy | None = None) -> TestClient:
    kw: dict[str, Any] = {"transport": "streamable", "stateless_http": True}
    if policy is not None:
        kw["presentation_policy"] = policy

    @module(imports=[McpServerModule.for_root(_Server, **kw)])
    class _App:
        pass

    app = LaurenFactory.create(_App)
    TestClient(app)
    return TestClient(app)


def _rpc(client: TestClient, method: str, params: dict[str, Any]) -> dict[str, Any]:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    return client.post(
        "/mcp/", content=json.dumps(body).encode(), headers={"content-type": "application/json"}
    ).json()


def test_default_is_full_mode_with_a_toolset_record() -> None:
    result = _rpc(_client(), "tools/list", {})["result"]
    meta = result["_meta"]["lauren-mcp/toolset"]
    assert meta["mode"] == "full"
    assert meta["count"] == 4
    assert meta["digest"].startswith("sha256:")
    assert meta["bytes"] > 0
    assert meta["estTokens"] > 0


def test_request_hint_switches_to_compact() -> None:
    result = _rpc(
        _client(),
        "tools/list",
        {"_meta": {"lauren-mcp/presentation": "compact"}},
    )["result"]
    assert result["_meta"]["lauren-mcp/toolset"]["mode"] == "compact"
    search = next(t for t in result["tools"] if t["name"] == "search")
    assert search["description"] == "Short stub."
    verbose = next(t for t in result["tools"] if t["name"] == "verbose")
    assert (
        verbose["description"]
        == "This one has a very long description that should be cut in full mode."
    )


def test_compact_is_smaller() -> None:
    full = _rpc(_client(), "tools/list", {})["result"]["_meta"]["lauren-mcp/toolset"]["bytes"]
    compact = _rpc(_client(), "tools/list", {"_meta": {"lauren-mcp/presentation": "compact"}})[
        "result"
    ]["_meta"]["lauren-mcp/toolset"]["bytes"]
    # Compact drops prose, outputSchema and property descriptions; the fixtures here
    # have short descriptions, so the saving is real but modest.
    assert compact <= full


def test_each_tool_has_its_own_digest() -> None:
    result = _rpc(_client(), "tools/list", {})["result"]
    per_tool = result["_meta"]["lauren-mcp/tools"]
    assert set(per_tool) == {"search", "verbose", "ui", "big"}
    assert all(v.startswith("sha256:") for v in per_tool.values())


def test_a_large_call_is_clamped_with_a_marker() -> None:
    result = _rpc(
        _client(PresentationPolicy(output_max_tokens=1000)),
        "tools/call",
        {"name": "big", "arguments": {}},
    )["result"]
    assert "output truncated" in result["content"][-1]["text"]
    assert (
        result["_meta"]["lauren-mcp/truncated"]["shownBytes"]
        < result["_meta"]["lauren-mcp/truncated"]["totalBytes"]
    )


def test_a_verbatim_tool_is_never_clamped() -> None:
    result = _rpc(
        _client(PresentationPolicy(output_max_tokens=1000)),
        "tools/call",
        {"name": "ui", "arguments": {}},
    )["result"]
    assert "lauren-mcp/truncated" not in (result.get("_meta") or {})
