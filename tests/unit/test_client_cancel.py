"""Client-side cancellation: ``notifications/cancelled``, no leaked futures."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from lauren_mcp._client._base_remote import _McpBaseRemoteClient
from lauren_mcp._client._protocol import McpClientProtocol, McpRequestCancelled


class _FakeRemote(_McpBaseRemoteClient):
    """A remote client whose ``_send_raw`` records frames instead of writing them."""

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.frames: list[dict[str, Any]] = []

    async def _send_raw(self, obj: dict[str, Any]) -> None:
        self.frames.append(obj)

    async def _start_connection(self) -> None:
        return None

    async def _close_connection(self) -> None:
        return None

    async def connect(self) -> None:
        return None

    async def close(self) -> None:
        self._fail_all_pending("closed")


def _cancelled(frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [f for f in frames if f.get("method") == "notifications/cancelled"]


async def test_explicit_cancel_sends_one_notification() -> None:
    client = _FakeRemote()
    task = asyncio.create_task(client._request("tools/call", {"name": "slow"}))
    await asyncio.sleep(0)  # let _request register the future and write the frame
    req_id = client.frames[-1]["id"]

    assert await client.cancel(req_id, reason="stop") is True
    sent = _cancelled(client.frames)
    assert len(sent) == 1
    assert sent[0]["params"] == {"requestId": req_id, "reason": "stop"}

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    client._pending.pop(req_id, None)


async def test_second_cancel_returns_false_and_writes_nothing() -> None:
    client = _FakeRemote()
    task = asyncio.create_task(client._request("ping"))
    await asyncio.sleep(0)
    req_id = client.frames[-1]["id"]

    assert await client.cancel(req_id) is True
    assert await client.cancel(req_id) is False
    assert len(_cancelled(client.frames)) == 1

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_unknown_id_cancel_is_a_no_op() -> None:
    client = _FakeRemote()
    assert await client.cancel(999) is False
    assert client.frames == []


async def test_task_cancellation_sends_notification_and_leaks_nothing() -> None:
    client = _FakeRemote()
    task = asyncio.create_task(client._request("tools/call", {"name": "slow"}))
    await asyncio.sleep(0)
    req_id = client.frames[-1]["id"]

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    sent = _cancelled(client.frames)
    assert [f["params"]["requestId"] for f in sent] == [req_id]
    assert client._pending == {}


async def test_task_cancellation_can_be_silenced() -> None:
    client = _FakeRemote(cancel_on_cancel=False)
    task = asyncio.create_task(client._request("ping"))
    await asyncio.sleep(0)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert _cancelled(client.frames) == []


async def test_late_response_after_cancel_is_dropped() -> None:
    client = _FakeRemote()
    task = asyncio.create_task(client._request("ping"))
    await asyncio.sleep(0)
    req_id = client.frames[-1]["id"]

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    # The server still answers; nothing is waiting for it, and nothing raises.
    client._dispatch_message(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {}}))
    assert client._pending == {}


async def test_cancelled_error_is_not_converted_to_mcp_error() -> None:
    client = _FakeRemote()
    task = asyncio.create_task(client._request("ping"))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_request_cancelled_subclasses_mcp_call_error() -> None:
    from lauren_mcp import McpCallError

    exc = McpRequestCancelled(7, "why")
    assert isinstance(exc, McpCallError)
    assert exc.request_id == 7
    assert exc.reason == "why"
    assert "cancelled" in str(exc)


def test_protocol_declares_cancel() -> None:
    assert hasattr(McpClientProtocol, "cancel")
    assert "cancel" in dir(McpClientProtocol)
