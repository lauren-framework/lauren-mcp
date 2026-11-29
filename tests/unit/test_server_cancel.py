"""Unit tests for the cancellation wire contract and ``McpDispatcher.cancel``."""

from __future__ import annotations

import asyncio
import logging
from unittest.mock import MagicMock

import pytest

from lauren_mcp._server._cancel import (
    CANCEL_METHOD,
    LEGACY_CANCEL_METHOD,
    cancel_request_id,
    handle_cancel,
    is_cancel_notification,
)
from lauren_mcp._server._context import McpToolContext
from lauren_mcp._server._dispatcher import McpDispatcher
from lauren_mcp._types import JsonRpcErrorResponse, JsonRpcRequest, McpErrorCode


def test_is_cancel_notification_accepts_spec_and_legacy_names() -> None:
    assert is_cancel_notification(CANCEL_METHOD)
    assert is_cancel_notification(LEGACY_CANCEL_METHOD)


def test_is_cancel_notification_rejects_other_methods() -> None:
    assert not is_cancel_notification("notifications/initialized")
    assert not is_cancel_notification("tools/call")


def test_cancel_request_id_prefers_request_id_and_falls_back_to_id() -> None:
    assert cancel_request_id({"requestId": 7}) == 7
    assert cancel_request_id({"requestId": "abc", "id": 1}) == "abc"
    assert cancel_request_id({"id": 9}) == 9


@pytest.mark.parametrize("params", [{}, None, [], {"requestId": {"a": 1}}, {"requestId": None}])
def test_cancel_request_id_returns_none_for_unusable_params(params: object) -> None:
    assert cancel_request_id(params) is None


def test_handle_cancel_without_id_is_noop() -> None:
    dispatcher = MagicMock()
    assert handle_cancel(dispatcher, CANCEL_METHOD, {}) is False
    dispatcher.cancel.assert_not_called()


def test_handle_cancel_forwards_reason() -> None:
    dispatcher = MagicMock()
    dispatcher.cancel.return_value = True
    assert handle_cancel(dispatcher, CANCEL_METHOD, {"requestId": 7, "reason": "user cancelled"})
    dispatcher.cancel.assert_called_once_with(7, reason="user cancelled")


def test_legacy_alias_logs_warning(caplog: pytest.LogCaptureFixture) -> None:
    dispatcher = MagicMock()
    with caplog.at_level(logging.WARNING, logger="lauren_mcp._server._cancel"):
        handle_cancel(dispatcher, LEGACY_CANCEL_METHOD, {"id": 3})
    assert any("not an MCP method" in r.message for r in caplog.records)
    dispatcher.cancel.assert_called_once_with(3, reason=None)


@pytest.mark.asyncio
async def test_dispatcher_ignores_cancel_of_initialize() -> None:
    dispatcher = McpDispatcher()
    started = asyncio.Event()
    release = asyncio.Event()

    async def _init(params: dict | None) -> dict:
        started.set()
        await release.wait()
        return {"ok": True}

    dispatcher.register("initialize", _init)
    task = asyncio.create_task(dispatcher.dispatch(JsonRpcRequest(method="initialize", id=1)))
    await started.wait()
    assert handle_cancel(dispatcher, CANCEL_METHOD, {"requestId": 1}) is False
    release.set()
    resp = await task
    assert not isinstance(resp, JsonRpcErrorResponse)
    assert dispatcher.was_peer_cancelled(1) is False


@pytest.mark.asyncio
async def test_cancel_sets_cooperative_flag_before_hard_cancel() -> None:
    dispatcher = McpDispatcher()
    ctx = McpToolContext(tool_name="slow")
    started = asyncio.Event()
    observed: dict[str, object] = {}

    async def _slow(params: dict | None) -> dict:
        dispatcher.register_context(5, ctx)
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            # The flag and reason must already be visible when the hard cancel lands.
            observed["flag"] = ctx.cancel_requested.is_set()
            observed["reason"] = ctx.cancel_reason
            raise
        return {}

    dispatcher.register("tools/call", _slow)
    task = asyncio.create_task(dispatcher.dispatch(JsonRpcRequest(method="tools/call", id=5)))
    await started.wait()
    assert handle_cancel(dispatcher, CANCEL_METHOD, {"requestId": 5, "reason": "stop"})
    resp = await task
    assert isinstance(resp, JsonRpcErrorResponse)
    assert resp.error.code == McpErrorCode.REQUEST_CANCELLED
    assert observed == {"flag": True, "reason": "stop"}
    # Peer-cancelled exactly once (consumed) so the transport drops the frame.
    assert dispatcher.was_peer_cancelled(5) is True
    assert dispatcher.was_peer_cancelled(5) is False
