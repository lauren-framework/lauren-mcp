"""Tasks extension over the real transport: handle, poll, result, degrade."""

from __future__ import annotations

import json
from typing import Any

from lauren import LaurenFactory, module
from lauren.testing import TestClient

from lauren_mcp import McpServerModule, TASKS_EXTENSION, mcp_server, mcp_tool

#: The 2026 extension spelling, plus the ``params.task`` the spec requires.
_WIRE = {"extensions": {TASKS_EXTENSION: {}}}
_TASK = {"ttl": 60000}


@mcp_server("/mcp")
class _Server:
    @mcp_tool(task=True)
    async def slow(self, n: int = 1) -> int:
        """A slow tool that runs as a task when negotiated."""
        return n * 2

    @mcp_tool()
    async def fast(self, n: int = 1) -> int:
        """An ordinary synchronous tool."""
        return n + 1


def _client() -> TestClient:
    @module(
        imports=[McpServerModule.for_root(_Server, transport="streamable", stateless_http=True)]
    )
    class _App:
        pass

    app = LaurenFactory.create(_App)
    TestClient(app)
    return TestClient(app)


def _rpc(
    client: TestClient,
    method: str,
    params: dict[str, Any],
    *,
    modern: bool = True,
    caps: dict[str, Any] | None = None,
) -> dict[str, Any]:
    body_params: dict[str, Any] = dict(params)
    if modern:
        body_params["_meta"] = {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientInfo": {"name": "t", "version": "0"},
            "io.modelcontextprotocol/clientCapabilities": caps or {},
        }
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": body_params}
    return client.post(
        "/mcp/", content=json.dumps(body).encode(), headers={"content-type": "application/json"}
    ).json()


def test_a_negotiated_task_tool_returns_a_handle() -> None:
    result = _rpc(
        _client(),
        "tools/call",
        {"name": "slow", "arguments": {"n": 3}, "task": _TASK},
        caps=_WIRE,
    )["result"]
    assert "task" in result
    assert result["task"]["status"] == "working"
    assert result["task"]["taskId"].startswith("task-")
    # ``Task.ttl`` is required and carries the requested retention.
    assert result["task"]["ttl"] == 60000


def test_polling_reaches_the_result() -> None:
    client = _client()
    handle = _rpc(
        client, "tools/call", {"name": "slow", "arguments": {"n": 3}, "task": _TASK}, caps=_WIRE
    )["result"]["task"]
    task_id = handle["taskId"]
    for _ in range(50):
        reply = _rpc(client, "tasks/get", {"taskId": task_id}, caps=_WIRE)
        assert "result" in reply, reply
        record = reply["result"]
        if record["status"] in ("completed", "failed"):
            break
        import time

        time.sleep(0.01)
    assert record["status"] == "completed"
    # The stored result is the tool-call result the synchronous path would return.
    assert record["result"]["content"][0]["text"] == "6"


def test_tasks_list_and_result() -> None:
    client = _client()
    task_id = _rpc(
        client, "tools/call", {"name": "slow", "arguments": {"n": 1}, "task": _TASK}, caps=_WIRE
    )["result"]["task"]["taskId"]
    import time

    time.sleep(0.05)
    listed = _rpc(client, "tasks/list", {}, caps=_WIRE)["result"]["tasks"]
    assert any(t["taskId"] == task_id for t in listed)
    # `GetTaskPayloadResult` is the original request's result type, unwrapped.
    result = _rpc(client, "tasks/result", {"taskId": task_id}, caps=_WIRE)["result"]
    assert result["content"][0]["text"] == "2"


def test_cancel_is_idempotent() -> None:
    client = _client()
    task_id = _rpc(
        client, "tools/call", {"name": "slow", "arguments": {"n": 1}, "task": _TASK}, caps=_WIRE
    )["result"]["task"]["taskId"]
    first = _rpc(client, "tasks/cancel", {"taskId": task_id}, caps=_WIRE)["result"]
    second = _rpc(client, "tasks/cancel", {"taskId": task_id}, caps=_WIRE)["result"]
    assert first["status"] in ("cancelled", "completed")
    assert second["status"] == first["status"]


def test_an_unnegotiated_client_blocks_normally() -> None:
    """No extension declared: today's synchronous result, no task envelope."""
    result = _rpc(
        _client(),
        "tools/call",
        {"name": "slow", "arguments": {"n": 2}, "task": _TASK},
        caps={},
    )["result"]
    assert "task" not in result
    assert result["content"][0]["text"] == "4"


def test_a_declared_peer_without_params_task_blocks() -> None:
    """The spec's trigger is ``params.task``: no field, no task, even if negotiated."""
    result = _rpc(_client(), "tools/call", {"name": "slow", "arguments": {"n": 2}}, caps=_WIRE)[
        "result"
    ]
    assert "task" not in result
    assert result["content"][0]["text"] == "4"


def test_an_unnegotiated_client_cannot_call_tasks_get() -> None:
    out = _rpc(_client(), "tasks/get", {"taskId": "x"}, caps={})
    assert out["error"]["code"] == -32601
    assert out["error"]["data"]["notSupported"] is True
    assert out["error"]["data"]["extension"] == TASKS_EXTENSION


def test_negotiation_does_not_leak_between_peers() -> None:
    """A peer that declared tasks must not make the methods routable for the next.

    The registry is a dispatcher singleton; the declaration rides on the request, so
    observing an empty declaration has to clear the previous one.
    """
    client = _client()
    # 1. a peer that declares the extension can use the methods
    declared = _rpc(client, "tasks/list", {}, caps=_WIRE)["result"]
    assert "tasks" in declared
    # 2. a peer that declares nothing gets "not supported", not the handler's error
    undeclared = _rpc(client, "tasks/list", {}, caps={})["error"]
    assert undeclared["code"] == -32601
    assert undeclared["data"]["notSupported"] is True
    # 3. and the declaring peer still works afterwards
    assert "tasks" in _rpc(client, "tasks/list", {}, caps=_WIRE)["result"]


def test_a_plain_tool_is_never_a_task() -> None:
    result = _rpc(
        _client(),
        "tools/call",
        {"name": "fast", "arguments": {"n": 1}, "task": _TASK},
        caps=_WIRE,
    )["result"]
    assert "task" not in result
    assert result["content"][0]["text"] == "2"
