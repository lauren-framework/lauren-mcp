---
skill: mcp-testing
version: 4.0.0
tags: [mcp, testing, pytest, subprocess, mock, WsTestClient, AsyncTestClient, streamable-http, subscriptions, tasks, context, progress, cancellation, lauren-mcp]
summary: Test MCP servers with subprocess e2e tests, Lauren's TestClient/WsTestClient/AsyncTestClient, subscriptions/listen and the tasks extension against a real server, and mock clients.
---

# Skill: MCP Testing

## When to use this skill

Use this skill when you need to:
- Write E2E tests for an MCP server using a real subprocess
- Write integration tests using Lauren's `TestClient` (Streamable HTTP),
  `WsTestClient` (WebSocket) or `AsyncTestClient` (async, streaming)
- Exercise `subscriptions/listen` and the tasks extension against a real server,
  not a mock
- Test `McpToolContext` injection, progress notifications, or resource subscriptions
- Test `@mcp_lifespan()` startup/shutdown behavior
- Write unit tests with mock `McpClientProtocol`

## Two ground rules

1. `asyncio_mode = "auto"` is configured in `pyproject.toml`, so an
   `async def test_*` is awaited with no marker or plugin setup.
2. `McpServerModule.for_root()` validates `Host` by default (loopback only), while
   Lauren's `TestClient`/`AsyncTestClient` default to `base_url="http://testserver"`
   and would get `403`. Pass `base_url="http://localhost"` — the repo's
   `tests/conftest.py` patches that default onto `TestClient` for the whole suite,
   but not onto `AsyncTestClient`, so pass it explicitly there. Alternatively use a
   `TransportSecuritySettings` that allows your host.

## Pattern 1: Subprocess E2E (no Lauren app)

```python
# tests/end_to_end/test_my_server.py
from __future__ import annotations
import asyncio, os, sys, tempfile, textwrap
import pytest
from lauren_mcp import McpServer

_SERVER_SCRIPT = textwrap.dedent('''\
    import sys, json, asyncio
    from lauren_mcp import ExtensionRegistry
    from lauren_mcp.server._decorators import mcp_server, mcp_tool
    from lauren_mcp.server._meta import MCP_TOOL_META
    from lauren_mcp.server._handlers import make_tools_list_handler, make_tools_call_handler
    from lauren_mcp._server._dispatcher import McpDispatcher
    from lauren_mcp._types import JsonRpcRequest

    @mcp_server('/mcp')
    class EchoServer:
        @mcp_tool()
        async def echo(self, message: str) -> str:
            'Echo the message back. Args: message: Any string.'
            return message

    async def main():
        dispatcher = McpDispatcher()
        dispatcher._register_builtins()
        # A hand-built dispatcher starts with a null extension registry and no
        # registrar to replace it; dispatch() consults the registry, so give it one.
        dispatcher.extensions = ExtensionRegistry()
        server = EchoServer()
        tools = [getattr(getattr(EchoServer, n), MCP_TOOL_META)
                 for n in dir(EchoServer)
                 if hasattr(getattr(EchoServer, n, None), MCP_TOOL_META)]
        async def _init(p):
            return {'protocolVersion': '2025-03-26',
                    'capabilities': {'tools': {}},
                    'serverInfo': {'name': 'echo', 'version': '1.0.0'}}
        dispatcher.register('initialize', _init)
        tl = make_tools_list_handler(tools)
        tc = make_tools_call_handler(server, tools)
        async def _tl(p): return await tl(JsonRpcRequest(method='tools/list', params=p))
        async def _tc(p): return await tc(JsonRpcRequest(method='tools/call', params=p))
        dispatcher.register('tools/list', _tl)
        dispatcher.register('tools/call', _tc)
        loop = asyncio.get_event_loop()
        reader = asyncio.StreamReader()
        protocol = asyncio.StreamReaderProtocol(reader)
        await loop.connect_read_pipe(lambda: protocol, sys.stdin)
        while True:
            try: line = await asyncio.wait_for(reader.readline(), timeout=30.0)
            except asyncio.TimeoutError: break
            if not line: break
            raw = line.decode().strip()
            if not raw: continue
            try: msg = json.loads(raw)
            except json.JSONDecodeError: continue
            id_ = msg.get('id')
            if id_ is None: continue
            req = JsonRpcRequest(method=msg.get('method', ''), id=id_, params=msg.get('params'))
            resp = await dispatcher.dispatch(req)
            print(resp.to_json(), flush=True)
    asyncio.run(main())
''')

@pytest.fixture
def echo_cmd():
    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as f:
        f.write(_SERVER_SCRIPT)
        fname = f.name
    yield [sys.executable, fname]
    os.unlink(fname)

@pytest.fixture
async def echo_client(echo_cmd):
    c = McpServer.stdio(echo_cmd, max_retries=0, startup_timeout=10.0)
    await asyncio.wait_for(c.connect(), timeout=10.0)
    yield c
    await c.close()

async def test_echo_tool(echo_client):
    result = await asyncio.wait_for(
        echo_client.call_tool("echo", {"message": "hello world"}), timeout=5.0
    )
    assert result["content"][0]["text"] == "hello world"
    assert result["isError"] is False

async def test_list_tools(echo_client):
    tools = await asyncio.wait_for(echo_client.list_tools(), timeout=5.0)
    assert any(t.name == "echo" for t in tools)
```

## Pattern 2: Lauren integration test with WsTestClient

```python
import asyncio, json, pytest
from lauren import LaurenFactory, module
from lauren.testing import TestClient, WsTestClient
from lauren_mcp import McpServerModule, mcp_server, mcp_tool

@mcp_server("/mcp")
class TestServer:
    @mcp_tool()
    async def greet(self, name: str) -> str:
        "Greet someone. Args: name: Name."
        return f"Hello, {name}!"

@pytest.fixture(scope="module")
def app():
    @module(imports=[McpServerModule.for_root(TestServer)])
    class App: pass
    a = LaurenFactory.create(App)
    TestClient(a)       # REQUIRED: triggers @post_construct (registers handlers)
    return a

async def test_greet_via_ws(app):
    async with WsTestClient(app).connect("/mcp/ws") as ws:
        await ws.send_json({"jsonrpc":"2.0","id":1,"method":"initialize",
                            "params":{"protocolVersion":"2025-11-25","capabilities":{},
                                      "clientInfo":{"name":"t","version":"1"}}})
        await asyncio.wait_for(ws.receive_json(), timeout=3.0)
        await ws.send_json({"jsonrpc":"2.0","method":"notifications/initialized"})
        await ws.send_json({"jsonrpc":"2.0","id":2,"method":"tools/call",
                            "params":{"name":"greet","arguments":{"name":"World"}}})
        resp = await asyncio.wait_for(ws.receive_json(), timeout=3.0)
        assert resp["result"]["content"][0]["text"] == "Hello, World!"
```

## Pattern 3: Streamable HTTP integration test

```python
import json, pytest
from lauren import LaurenFactory, module
from lauren.testing import TestClient
from lauren_mcp import McpServerModule, mcp_server, mcp_tool

@mcp_server("/mcp")
class HttpServer:
    @mcp_tool()
    async def ping(self) -> str:
        return "pong"

@pytest.fixture(scope="module")
def app():
    @module(imports=[McpServerModule.for_root(HttpServer, transport="streamable")])
    class App: pass
    a = LaurenFactory.create(App)
    TestClient(a)   # triggers @post_construct
    return a

def _rpc(client, body, **headers):
    return client.post(
        "/mcp/",
        content=json.dumps(body).encode(),
        headers={"content-type": "application/json", **headers},
    )

def test_initialize_streamable(app):
    # base_url must be loopback: McpServerModule rejects Host: testserver by default.
    client = TestClient(app, base_url="http://localhost")
    resp = _rpc(client, {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                   "clientInfo": {"name": "test", "version": "1"}},
    })
    assert resp.status_code == 200
    assert resp.headers["mcp-session-id"]
    assert resp.json()["result"]["protocolVersion"] == "2025-11-25"
    return resp.headers["mcp-session-id"]

def test_call_tool_streamable(app):
    client = TestClient(app, base_url="http://localhost")
    session_id = test_initialize_streamable(app)
    _rpc(client, {"jsonrpc": "2.0", "method": "notifications/initialized"},
         **{"mcp-session-id": session_id})
    resp = _rpc(client, {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                         "params": {"name": "ping", "arguments": {}}},
                **{"mcp-session-id": session_id})
    assert resp.status_code == 200
    assert resp.json()["result"]["content"][0]["text"] == "pong"
```

## Pattern 4: `subscriptions/listen` against a real server

`subscriptions/listen` is a `2026-07-28` (modern) request that answers with a
`text/event-stream` which outlives the request. Use `AsyncTestClient` and its
`client.stream(...)`; drive a change by resolving the server's own
`SubscriptionHub` and publishing a `ChangeEvent`. This tests the real
controller, the real hub, and the real framing — no mocks.

```python
import asyncio, json
import pytest
from lauren import LaurenFactory, module
from lauren.testing import AsyncTestClient
from lauren_mcp import ListenConfig, McpServerModule, mcp_resource, mcp_server, mcp_tool
from lauren_mcp._era import META_REVISION_KEY
from lauren_mcp._mcp_version import MODERN
from lauren_mcp._server._listen import ChangeEvent, SubscriptionHub

MODERN_META = {"_meta": {
    META_REVISION_KEY: MODERN,
    "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1"},
}}
ACCEPT = {"content-type": "application/json", "accept": "text/event-stream"}

@mcp_server("/mcp")
class NewsServer:
    @mcp_tool()
    async def add(self, a: int, b: int) -> int:
        """Add."""
        return a + b

    @mcp_resource("mem://news/1")
    async def story(self) -> str:
        """One story."""
        return "headline"

@pytest.fixture()
def app():
    @module(imports=[McpServerModule.for_root(
        NewsServer, transport="streamable", listen=ListenConfig(queue_frames=16),
    )])
    class App: pass
    return LaurenFactory.create(App)

async def _sse_events(resp, count, timeout=3.0):
    """Read *count* SSE events that carry JSON data (heartbeat comments skipped)."""
    buffer, out, iterator = "", [], resp.aiter_bytes()

    async def _read():
        nonlocal buffer
        while len(out) < count:
            buffer += (await iterator.__anext__()).decode()
            while "\n\n" in buffer and len(out) < count:
                block, buffer = buffer.split("\n\n", 1)
                data = "\n".join(
                    line[5:].lstrip()
                    for line in block.splitlines() if line.startswith("data:")
                )
                if data:
                    out.append(json.loads(data))

    await asyncio.wait_for(_read(), timeout)
    return out

async def test_listen_streams_a_resource_change(app):
    # AsyncTestClient's lifespan starts the app, so @post_construct has run.
    async with AsyncTestClient(app, base_url="http://localhost") as client:
        body = {
            "jsonrpc": "2.0", "id": 7, "method": "subscriptions/listen",
            "params": {**MODERN_META,
                       "notifications": {"resourceSubscriptions": ["mem://news/1"]},
                       "snapshot": False},
        }
        async with client.stream(
            "POST", "/mcp/", content=json.dumps(body).encode(), headers=ACCEPT
        ) as resp:
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("text/event-stream")

            ack, = await _sse_events(resp, 1)
            assert ack["method"] == "notifications/subscriptions/acknowledged"
            assert ack["params"]["notifications"] == {
                "resourceSubscriptions": ["mem://news/1"]
            }

            hub = await app.container.resolve(SubscriptionHub)
            await hub.publish(ChangeEvent("resource", "mem://news/1", {"uri": "mem://news/1"}))

            changed, = await _sse_events(resp, 1)
            assert changed["method"] == "notifications/resources/updated"
            assert changed["params"]["uri"] == "mem://news/1"
            assert changed["params"]["_meta"][
                "io.modelcontextprotocol/subscriptionId"
            ] == 7
```

What this pins down, and why each assertion matters:

- the **acknowledgment frame** names only the subset the server honours (a type
  it does not support is omitted, not errored);
- `_meta["io.modelcontextprotocol/subscriptionId"]` equals the listen request id;
- a change published after the ack arrives on the same stream, in order;
- there is no SSE `id:` field (no resumption), so assert `ack.id is None`.

`ListenConfig` bounds the stream: `queue_frames`, `max_streams` (`503` +
`retry-after` when exceeded), `idle_timeout_s`, `drop_policy` and `keep_alive_s`.
Use small values (`ListenConfig(queue_frames=8)`) to test the slow-consumer
path: read only the ack, publish many changes, then assert the stream's
`queued_frames` never grows and `dropped > 0`.

Also worth asserting (inside the `async with client.stream(...)` block above,
with `client` in scope):

```python
# Malformed filter -> a JSON-RPC error, not an SSE stream.
r = await client.post("/mcp/", content=json.dumps({
    "jsonrpc": "2.0", "id": 1, "method": "subscriptions/listen",
    "params": {**MODERN_META, "notifications": {"toolsListChanged": "yes"}},
}).encode(), headers=ACCEPT)
assert r.headers["content-type"].startswith("application/json")
assert r.json()["error"]["code"] == -32602

# Accept: application/json is refused with 406.
r = await client.post("/mcp/", content=json.dumps({
    "jsonrpc": "2.0", "id": 1, "method": "subscriptions/listen",
    "params": {**MODERN_META, "notifications": {"toolsListChanged": True}},
}).encode(), headers={"content-type": "application/json", "accept": "application/json"})
assert r.status_code == 406
```

`subscriptions/listen` is served on Streamable HTTP only. The server must be
built with `transport="streamable"` (or `"all"`); a legacy peer gets `-32601`.

## Pattern 5: the tasks extension against a real server

A `@mcp_tool(task=True)` tool returns a task handle **only** to a peer that
negotiated task support (the `2025-11-25` `capabilities.tasks`, or the 2026
`io.modelcontextprotocol/tasks` extension) **and** sent `params.task` on the
call. Test it over the real controller by sending both, then poll `tasks/get` —
exactly what a task-capable client does:

```python
import asyncio, json, pytest
from lauren import LaurenFactory, module
from lauren.testing import AsyncTestClient
from lauren_mcp import TASKS_EXTENSION, McpServerModule, mcp_server, mcp_tool
from lauren_mcp._era import META_REVISION_KEY
from lauren_mcp._mcp_version import MODERN

@mcp_server("/mcp")
class TaskServer:
    @mcp_tool(task=True)
    async def slow_add(self, a: int, b: int) -> int:
        """Add, as a task when the peer negotiated the tasks extension."""
        return a + b

def _params(**extra):
    """Modern envelope plus request fields at the params top level."""
    return {**extra, "_meta": {
        META_REVISION_KEY: MODERN,
        "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1"},
        "io.modelcontextprotocol/clientCapabilities": {
            "extensions": {TASKS_EXTENSION: {}},
        },
    }}

@pytest.fixture()
def app():
    @module(imports=[McpServerModule.for_root(
        TaskServer, transport="streamable", stateless_http=True,
    )])
    class App: pass
    return LaurenFactory.create(App)

async def test_task_tool_returns_a_handle_and_completes(app):
    async with AsyncTestClient(app, base_url="http://localhost") as client:
        async def rpc(ident, method, params):
            r = await client.post(
                "/mcp/",
                content=json.dumps(
                    {"jsonrpc": "2.0", "id": ident, "method": method, "params": params}
                ).encode(),
                headers={"content-type": "application/json"},
            )
            return r.json()

        first = await rpc(1, "tools/call", _params(
            name="slow_add", arguments={"a": 2, "b": 3}, task={"ttl": 60000},
        ))
        handle = first["result"]["task"]
        assert handle["status"] == "working"
        assert handle["ttl"] == 60000
        assert handle["taskId"].startswith("task-")

        task_id = handle["taskId"]
        record = {}
        for _ in range(50):
            record = (await rpc(2, "tasks/get", _params(taskId=task_id)))["result"]
            if record["status"] in ("completed", "failed"):
                break
            await asyncio.sleep(0.01)

        assert record["status"] == "completed"
        assert record["result"]["content"][0]["text"] == "5"
```

The companion assertions catch regressions (declarations are per-request, so a
later undeclared request must not inherit an earlier one's negotiation — keep
these on the same `app`/`client`):

```python
denied = (await client.post("/mcp/", content=json.dumps({
    "jsonrpc": "2.0", "id": 4, "method": "tasks/get",
    "params": {"_meta": {META_REVISION_KEY: MODERN}, "taskId": "x"},
}).encode(), headers={"content-type": "application/json"})).json()
assert denied["error"]["code"] == -32601
assert denied["error"]["data"]["extension"] == TASKS_EXTENSION
assert denied["error"]["data"]["notSupported"] is True

# the extension is declared, but no params.task: the spec's trigger is absent
plain = (await client.post("/mcp/", content=json.dumps({
    "jsonrpc": "2.0", "id": 3, "method": "tools/call",
    "params": _params(name="slow_add", arguments={"a": 1, "b": 1}),
}).encode(), headers={"content-type": "application/json"})).json()
assert "task" not in plain["result"]
```

It is the `clientCapabilities.extensions` map in `_params()` that makes the tool
return a handle; a request without it blocks and returns the ordinary result,
even on the same server right after one that declared it. `tasks/cancel` is
idempotent: cancelling a terminal record returns it unchanged.

`TaskState` values are `working`, `input_required`, `completed`, `failed`,
`cancelled`, `expired`; `TaskManager` records an exception as `failed`, so a
poller never hangs on a dead `working`. `InMemoryTaskStore` survives a transport
drop and a client restart within the process, **not** a process restart — say so
in any test that claims durability.

## Pattern 6: Testing `McpToolContext` injection with `CURRENT_BINDING`

A handler built without a `context_factory` passes no `McpToolContext`, so
`ctx` is `None` and `ctx.info(...)` never fires. Build the factory and set the
binding:

```python
import pytest
from lauren_mcp import McpToolContext, mcp_server, mcp_tool
from lauren_mcp._server._binding import CURRENT_BINDING, TransportBinding
from lauren_mcp._types import JsonRpcRequest
from lauren_mcp.server._handlers import make_context_factory, make_tools_call_handler
from lauren_mcp.server._meta import MCP_TOOL_META

def _tool_metas(cls):
    return [getattr(getattr(cls, n), MCP_TOOL_META)
            for n in dir(cls)
            if hasattr(getattr(cls, n, None), MCP_TOOL_META)]

@mcp_server("/mcp")
class MyServer:
    @mcp_tool()
    async def greet(self, name: str, ctx: McpToolContext) -> str:
        """Greet. Args: name: Who to greet."""
        await ctx.info(f"Greeting {name}")
        return f"Hello, {name}!"

async def test_tool_with_context():
    server = MyServer()
    notifications = []

    async def send_notification(payload):
        notifications.append(payload)

    token = CURRENT_BINDING.set(
        TransportBinding(session_id="test-sess", send_notification=send_notification)
    )
    try:
        handler = make_tools_call_handler(
            server,
            _tool_metas(MyServer),
            context_factory=make_context_factory(
                {}, lifespan_getter=lambda: {}, log_level_state=None
            ),
        )
        req = JsonRpcRequest(
            method="tools/call", id=1,
            params={"name": "greet", "arguments": {"name": "World"}},
        )
        result = await handler(req)
        assert result["content"][0]["text"] == "Hello, World!"
        assert any(n.get("method") == "notifications/message" for n in notifications)
    finally:
        CURRENT_BINDING.reset(token)
```

`make_context_factory(metadata=None, *, lifespan_getter=None, log_level_state=None)`.
`CURRENT_BINDING` is a `contextvars.ContextVar`; always `reset(token)` in a
`finally` block to avoid polluting unrelated tests.

## Pattern 7: Testing `@mcp_lifespan()`

The lifespan hook fires during `_McpHandlerRegistrar._register_handlers()`
(the `@post_construct`). To test it, trigger `@post_construct` via
`TestClient(app)`:

```python
from lauren import LaurenFactory, module
from lauren.testing import TestClient
from lauren_mcp import McpServerModule, McpToolContext, mcp_lifespan, mcp_server, mcp_tool

started, stopped = [], []

@mcp_server("/mcp")
class LifespanServer:
    @mcp_lifespan()
    async def lifespan(self):
        started.append(True)
        try:
            yield {"key": "value"}
        finally:
            stopped.append(True)

    @mcp_tool()
    async def check(self, ctx: McpToolContext) -> str:
        """Check."""
        return ctx.lifespan_context.get("key", "missing")

def test_lifespan_runs():
    @module(imports=[McpServerModule.for_root(LifespanServer)])
    class App: pass
    app = LaurenFactory.create(App)
    TestClient(app)   # triggers @post_construct → runs lifespan startup
    assert len(started) == 1
    # Shutdown (pre_destruct) runs when the module tears down.
```

## Pattern 8: Testing progress notifications

`report_progress()` only sends when the request carried a `progressToken` in
`params._meta`:

```python
import pytest
from lauren_mcp import McpToolContext, mcp_server, mcp_tool
from lauren_mcp._server._binding import CURRENT_BINDING, TransportBinding
from lauren_mcp._types import JsonRpcRequest
from lauren_mcp.server._handlers import make_context_factory, make_tools_call_handler
from lauren_mcp.server._meta import MCP_TOOL_META

@mcp_server("/mcp")
class ProgressServer:
    @mcp_tool()
    async def work(self, steps: int, ctx: McpToolContext) -> str:
        """Work. Args: steps: Number of steps."""
        for i in range(1, steps + 1):
            await ctx.report_progress(i, steps, f"step {i}")
        return "done"

async def test_progress():
    notifications = []

    async def send_notification(payload):
        notifications.append(payload)

    token = CURRENT_BINDING.set(
        TransportBinding(session_id="sess", send_notification=send_notification)
    )
    try:
        handler = make_tools_call_handler(
            ProgressServer(),
            [getattr(getattr(ProgressServer, n), MCP_TOOL_META)
             for n in dir(ProgressServer)
             if hasattr(getattr(ProgressServer, n, None), MCP_TOOL_META)],
            context_factory=make_context_factory(
                {}, lifespan_getter=lambda: {}, log_level_state=None
            ),
        )
        await handler(JsonRpcRequest(
            method="tools/call", id=1,
            params={"name": "work", "arguments": {"steps": 2},
                    "_meta": {"progressToken": "p-1"}},
        ))
        assert [n["method"] for n in notifications] == [
            "notifications/progress", "notifications/progress"
        ]
        assert [n["params"]["progress"] for n in notifications] == [1, 2]
        assert notifications[0]["params"]["progressToken"] == "p-1"
    finally:
        CURRENT_BINDING.reset(token)
```

## Pattern 9: Testing cancellation

Send `notifications/cancelled` with `params.requestId` while a long-running
tool is executing. The server sets `ctx.cancel_requested` *before* cancelling
the task, and writes **no** response frame for a peer-cancelled request:

```python
import asyncio, pytest
from lauren import LaurenFactory, module
from lauren.testing import TestClient, WsTestClient
from lauren_mcp import McpServerModule, McpToolContext, mcp_server, mcp_tool

STATE = {}

@mcp_server("/mcp")
class CancelServer:
    @mcp_tool()
    async def slow(self, ctx: McpToolContext) -> str:
        """Sleep until cancelled."""
        STATE["started"].set()
        try:
            await asyncio.sleep(5)
            return "finished"
        finally:
            STATE["flag"] = ctx.cancel_requested.is_set()
            STATE["stopped"].set()

@pytest.fixture()
def app():
    @module(imports=[McpServerModule.for_root(CancelServer)])
    class App: pass
    a = LaurenFactory.create(App)
    TestClient(a)
    STATE.update(started=asyncio.Event(), stopped=asyncio.Event(), flag=None)
    return a

async def test_cancel(app):
    async with WsTestClient(app).connect("/mcp/ws") as ws:
        await ws.send_json({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                            "params": {"protocolVersion": "2025-11-25",
                                       "capabilities": {},
                                       "clientInfo": {"name": "t", "version": "1"}}})
        await asyncio.wait_for(ws.receive_json(), timeout=3.0)
        await ws.send_json({"jsonrpc": "2.0", "method": "notifications/initialized"})

        await ws.send_json({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                            "params": {"name": "slow", "arguments": {}}})
        await asyncio.wait_for(STATE["started"].wait(), timeout=2.0)

        await ws.send_json({"jsonrpc": "2.0", "method": "notifications/cancelled",
                            "params": {"requestId": 7, "reason": "user aborted"}})
        await asyncio.wait_for(STATE["stopped"].wait(), timeout=1.0)
        assert STATE["flag"] is True

        # No -32800 for id 7: the next frame is the ping reply.
        await ws.send_json({"jsonrpc": "2.0", "id": 8, "method": "ping"})
        frame = await asyncio.wait_for(ws.receive_json(), timeout=2.0)
        assert frame["id"] == 8
```

The legacy alias `$/cancelRequest` with `params.id` is still accepted for one
minor release (and logs a warning), but new tests should send
`notifications/cancelled`. Synchronous code inside a tool cannot be preempted —
poll `ctx.cancel_requested` at checkpoints.

## Pattern 10: Mock McpClientProtocol (unit tests)

```python
from unittest.mock import AsyncMock, MagicMock
from lauren_mcp._types import ToolSchema

def make_mock_client(*tool_names: str):
    client = MagicMock()
    client.connect = AsyncMock()
    client.close = AsyncMock()
    client.list_tools = AsyncMock(return_value=[
        ToolSchema(name=n, description=f"Tool {n}.",
                   inputSchema={"type":"object","properties":{},"required":[]})
        for n in tool_names
    ])
    async def call_tool(name, args, *, request_state=None, input_responses=None):
        return {"content": [{"type":"text","text":f"{name}:{args}"}], "isError": False}
    client.call_tool = call_tool
    return client

async def test_something_with_mock():
    client = make_mock_client("search", "get_item")
    await client.connect()
    tools = await client.list_tools()
    assert {t.name for t in tools} == {"search", "get_item"}
    await client.close()
```

`call_tool` on the real protocol accepts the keyword-only retry fields
`request_state=` and `input_responses=`, so a mock that may be used by
`call_tool_with_mrtr()` must accept them too. Use mocks for the client-side
unit under test; use Patterns 4–5 when the *protocol* is the thing under test.

## Pattern 11: `pytest.mark.eval` for live external servers

```python
import pytest
from lauren_mcp import McpServer

@pytest.mark.eval
async def test_filesystem_server_live():
    """Requires: npx and @modelcontextprotocol/server-filesystem installed."""
    client = McpServer.stdio(
        ["npx", "-y", "@modelcontextprotocol/server-filesystem", "/tmp"],
        max_retries=0,
    )
    await client.connect()
    tools = await client.list_tools()
    assert any(t.name == "list_directory" for t in tools)
    await client.close()
```

`addopts` excludes `eval` (and `network`) by default. Run live tests
explicitly:

```bash
pytest -m eval tests/integration/
```

## Important notes

- Always set `max_retries=0` in test fixtures to prevent 30-second retry hangs
  when the subprocess crashes.
- `call_tool()` returns a **raw dict** `{"content": [...], "isError": bool}` —
  not `list[TextContent]`.
- Use `asyncio.wait_for(..., timeout=5.0)` on every client call in tests.
- `McpCallError` (from `lauren_mcp`) is raised on server JSON-RPC errors.
- `CURRENT_BINDING` is a `contextvars.ContextVar`; always `reset(token)` in
  a `finally` block to avoid polluting unrelated tests.
- For Streamable HTTP tests, `TestClient(app)` issues synchronous HTTP
  requests directly against the ASGI app — no real network needed. Use
  `AsyncTestClient` when you need to read a streaming response
  (`client.stream(...)` + `aiter_bytes()`).
- Call `TestClient(app)`/`AsyncTestClient(app)` after `LaurenFactory.create()`
  so `@post_construct` runs before you connect, or you get
  `Method not found: 'initialize'`.
