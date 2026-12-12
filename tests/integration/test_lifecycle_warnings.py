"""Deprecation warnings fire at the points the lifecycle table names."""

from __future__ import annotations

import warnings

import pytest

from lauren_mcp import lifecycle
from lauren_mcp.lifecycle import McpFeatureLifecycleWarning


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle._reset_warnings_for_tests()
    monkeypatch.delenv("LAUREN_MCP_LIFECYCLE_WARNINGS", raising=False)


def test_ctx_log_warns_once_for_the_deprecated_logging_feature() -> None:
    from lauren_mcp._server._context import McpToolContext

    ctx = McpToolContext(tool_name="t", tool_use_id=None, headers=None)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        import asyncio

        asyncio.run(ctx.log("info", "one"))
        asyncio.run(ctx.log("info", "two"))
    hits = [w for w in caught if issubclass(w.category, McpFeatureLifecycleWarning)]
    # ``log`` drops silently without a transport, but the warning is still issued once.
    assert len(hits) == 1
    assert "logging.setLevel" in str(hits[0].message)
