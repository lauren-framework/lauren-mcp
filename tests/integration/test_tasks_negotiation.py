"""Tasks are negotiated via ``capabilities.tasks`` and triggered by ``params.task``.

The two defects this pins:

* task mode was gated on the ``2026-07-28`` extension map, so a conforming
  ``2025-11-25`` client declaring ``capabilities.tasks`` got a plain result;
* nothing read ``params.task``, so a ``task=True`` tool handed a handle to a client
  that never asked for one.
"""

from __future__ import annotations

import json
import time
from typing import Any

from lauren import LaurenFactory, module
from lauren.testing import TestClient

from lauren_mcp import TASKS_EXTENSION, McpServerModule, mcp_server, mcp_tool

#: The ``2025-11-25`` spelling: the peer may task-augment ``tools/call``.
_TASKS_CAPS = {"tasks": {"list": {}, "cancel": {}, "requests": {"tools": {"call": {}}}}}
#: The ``2026-07-28`` extension spelling.
_EXTENSION_CAPS = {"extensions": {TASKS_EXTENSION: {}}}


@mcp_server("/mcp")
class _Server:
    @mcp_tool(task=True)
    async def slow(self, n: int = 1) -> int:
        """A tool that MAY run as a task."""
        return n * 2

    @mcp_tool()
    async def fast(self, n: int = 1) -> int:
        """A tool that may never run as a task."""
        return n + 1

    @mcp_tool(task_required=True)
    async def only_task(self, n: int = 1) -> int:
        """A tool that must run as a task; a non-task peer is refused."""
        return n * 3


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
    caps: dict[str, Any] | None = None,
    version: str = "2026-07-28",
) -> dict[str, Any]:
    body_params: dict[str, Any] = dict(params)
    body_params["_meta"] = {
        "io.modelcontextprotocol/protocolVersion": version,
        "io.modelcontextprotocol/clientInfo": {"name": "t", "version": "0"},
        "io.modelcontextprotocol/clientCapabilities": caps or {},
    }
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": body_params}
    return client.post(
        "/mcp/", content=json.dumps(body).encode(), headers={"content-type": "application/json"}
    ).json()


def _wait_terminal(client: TestClient, task_id: str, caps: dict[str, Any]) -> dict[str, Any]:
    for _ in range(100):
        record = _rpc(client, "tasks/get", {"taskId": task_id}, caps=caps)["result"]
        if record["status"] in ("completed", "failed", "cancelled"):
            return record
        time.sleep(0.01)
    raise AssertionError("task never reached a terminal state")


def test_capabilities_tasks_plus_params_task_returns_a_handle() -> None:
    result = _rpc(
        _client(),
        "tools/call",
        {"name": "slow", "arguments": {"n": 3}, "task": {"ttl": 60000}},
        caps=_TASKS_CAPS,
        version="2025-11-25",
    )["result"]
    assert result["task"]["status"] == "working"
    assert result["task"]["taskId"].startswith("task-")


def test_capabilities_tasks_without_params_task_blocks() -> None:
    result = _rpc(
        _client(),
        "tools/call",
        {"name": "slow", "arguments": {"n": 4}},
        caps=_TASKS_CAPS,
        version="2025-11-25",
    )["result"]
    assert "task" not in result
    assert result["content"][0]["text"] == "8"


def test_the_extension_path_still_works_with_params_task() -> None:
    result = _rpc(
        _client(),
        "tools/call",
        {"name": "slow", "arguments": {"n": 2}, "task": {}},
        caps=_EXTENSION_CAPS,
    )["result"]
    assert result["task"]["status"] == "working"


def test_params_task_on_a_non_task_tool_is_ignored() -> None:
    result = _rpc(
        _client(),
        "tools/call",
        {"name": "fast", "arguments": {"n": 1}, "task": {"ttl": 1000}},
        caps=_TASKS_CAPS,
        version="2025-11-25",
    )["result"]
    assert "task" not in result
    assert result["content"][0]["text"] == "2"


def test_a_request_type_the_peer_did_not_list_is_declined() -> None:
    """`tasks.requests` names what is augmentable; ``tools`` absent means no tools."""
    caps = {"tasks": {"requests": {"sampling": {"createMessage": {}}}}}
    result = _rpc(
        _client(),
        "tools/call",
        {"name": "slow", "arguments": {"n": 5}, "task": {}},
        caps=caps,
        version="2025-11-25",
    )["result"]
    assert "task" not in result
    assert result["content"][0]["text"] == "10"


def test_ttl_reaches_the_record_and_tasks_get() -> None:
    client = _client()
    task_id = _rpc(
        client,
        "tools/call",
        {"name": "slow", "arguments": {"n": 1}, "task": {"ttl": 45000}},
        caps=_TASKS_CAPS,
        version="2025-11-25",
    )["result"]["task"]["taskId"]
    record = _wait_terminal(client, task_id, _TASKS_CAPS)
    assert record["ttl"] == 45000


def test_initialize_advertises_capabilities_tasks() -> None:
    client = _client()
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "t", "version": "0"},
        },
    }
    reply = client.post(
        "/mcp/", content=json.dumps(body).encode(), headers={"content-type": "application/json"}
    ).json()
    tasks = reply["result"]["capabilities"]["tasks"]
    assert tasks["requests"] == {"tools": {"call": {}}}
    assert "list" in tasks and "cancel" in tasks


def test_discover_advertises_capabilities_tasks() -> None:
    result = _rpc(_client(), "server/discover", {})["result"]
    assert result["capabilities"]["tasks"]["requests"] == {"tools": {"call": {}}}


def test_tasks_methods_are_routable_for_a_capabilities_tasks_peer() -> None:
    client = _client()
    task_id = _rpc(
        client,
        "tools/call",
        {"name": "slow", "arguments": {"n": 1}, "task": {}},
        caps=_TASKS_CAPS,
        version="2025-11-25",
    )["result"]["task"]["taskId"]
    listed = _rpc(client, "tasks/list", {}, caps=_TASKS_CAPS, version="2025-11-25")["result"]
    assert any(t["taskId"] == task_id for t in listed["tasks"])


def test_task_required_tool_refuses_a_non_task_peer_with_32021() -> None:
    reply = _rpc(
        _client(),
        "tools/call",
        {"name": "only_task", "arguments": {"n": 2}},
        caps={},
        version="2025-11-25",
    )
    assert "error" in reply, reply
    assert reply["error"]["code"] == -32021
    assert reply["error"]["data"]["requiredCapabilities"] == {
        "tasks": {"requests": {"tools": {"call": {}}}}
    }


def test_task_required_tool_runs_as_a_task_when_asked() -> None:
    result = _rpc(
        _client(),
        "tools/call",
        {"name": "only_task", "arguments": {"n": 2}, "task": {}},
        caps=_TASKS_CAPS,
        version="2025-11-25",
    )["result"]
    assert result["task"]["status"] == "working"
