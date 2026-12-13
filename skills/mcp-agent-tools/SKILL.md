---
skill: mcp-agent-tools
version: 4.0.0
tags: [mcp, agent, tools, AgentModule, McpServerConfig, McpToolBridge, lauren-ai, streamable-http, cancellation, era, toolset-pinning, tasks, mrtr, lauren-mcp]
summary: Wire MCP server tools into a lauren_ai AgentModule with tool namespacing, progress monitoring, sampling, toolset pinning, cancellation and era selection.
---

# Skill: MCP Agent Tools

## When to use this skill

Use this skill when you need to:
- Make a `lauren_ai` AI agent able to call tools from remote MCP servers
- Understand how tool names are namespaced to avoid collisions
- Mix native agent tools with remote MCP tools
- Monitor progress, log, and catalog-change notifications from MCP servers
- Handle server-initiated sampling or elicitation requests in an agent
- Notice when a remote server changes its tool set (toolset pinning)
- Cancel a long tool call an agent started
- Use `proxies=` composition as an alternative to the bridge for tighter integration

## Complete example

```python
# app.py
from __future__ import annotations

from lauren import LaurenFactory, module
from lauren_ai import AgentModule, agent, use_tools
from lauren_mcp import McpServer, McpServerConfig

# Native tools are defined via @use_tools on the agent class
@agent(model="claude-opus-4-8", system="You are a helpful shop assistant.")
@use_tools(GetCartTool, CheckoutTool)
class ShopAgent:
    pass

# MCP server configurations
mcp_servers = [
    # stdio: local subprocess
    McpServerConfig(
        alias="fs",
        client=McpServer.stdio(
            ["npx", "-y", "@modelcontextprotocol/server-filesystem", "/tmp"]
        ),
    ),
    # Streamable HTTP: recommended for remote services
    McpServerConfig(
        alias="search",
        client=McpServer.streamable_http(
            "https://search-service.internal/mcp",
            era="auto",                    # probe modern, fall back to legacy
            request_timeout=20.0,
            max_response_bytes=4 * 1024 * 1024,
        ),
    ),
    # WebSocket: still supported
    McpServerConfig(
        alias="analytics",
        client=McpServer.ws("ws://analytics:8080/mcp/ws"),
    ),
]

@module(
    imports=[
        AgentModule.for_root(
            agents=[ShopAgent],
            mcp_servers=mcp_servers,
        )
    ]
)
class AppModule:
    pass

app = LaurenFactory.create(AppModule)
```

## Tool namespace reference

After startup the agent sees these tools (example):

| Source | Original name | Namespaced name |
|---|---|---|
| Native | `get_cart` | `get_cart` |
| Native | `checkout` | `checkout` |
| `fs` (MCP) | `read_file` | `fs__read_file` |
| `fs` (MCP) | `list_directory` | `fs__list_directory` |
| `search` (MCP) | `search` | `search__search` |
| `search` (MCP) | `get_item` | `search__get_item` |

Double underscore (`__`) separates alias from tool name.

## `McpServerConfig` fields

```python
from lauren_mcp import McpServerConfig, McpServer

McpServerConfig(
    alias="my_server",      # prefix for namespaced tool names
    client=McpServer.streamable_http("https://api.example.com/mcp"),
)
```

Only two fields: `alias` and `client`. There is **no** `description` or
`tool_filter` field. Every client keyword the factory accepts
(`era=`, `pin_toolset_digest=`, `on_toolset_change=`, `request_timeout=`,
`cancel_on_cancel=`, handlers, …) is passed on the client, not on the config.

## Choosing an era per server

Each `McpServerConfig` carries its own client, so each server gets its own era.
The default is `"legacy"` (never probes, 2025 frames unchanged). Use `"auto"` for
a fleet you do not fully control, and `"modern"` when you want a misconfigured
server to fail loudly at startup:

```python
McpServerConfig(
    alias="modern_tools",
    client=McpServer.streamable_http(url, era="modern"),
)
# connect() raises McpEraMismatch if that server is not a 2026-07-28 server,
# which McpToolBridge catches and logs at ERROR (see Connection errors).
```

A server that negotiates the modern era gives the agent `resultType: "complete"`
results and per-request `_meta`; a legacy server's traffic is unchanged. The
era is settled during `connect()`, before the bridge fetches `list_tools()`.

## Toolset pinning — notice a server whose tools changed

An agent's behaviour depends on the tool set it was given, so pin it. The bridge
calls `list_tools()` once at startup; pinning turns a changed catalogue into a
detectable event instead of silent drift:

```python
def on_toolset_change(expected: str | None, actual: str) -> None:
    # Raise a metric, page an operator, or mark the agent's config as stale.
    print(f"toolset changed: {expected} -> {actual}")

McpServerConfig(
    alias="billing",
    client=McpServer.streamable_http(
        "https://billing.internal/mcp",
        pin_toolset_digest="tofu",       # trust on first use
        on_toolset_change=on_toolset_change,
    ),
)
```

With a fixed `sha256:...` digest, a mismatch raises
`McpToolsetDigestMismatch` from `list_tools()`, which the bridge logs at ERROR
and skips, so the agent starts without those tools (rather than with a set
nobody approved). Usually you want `"tofu"`: it records the first digest and
calls `on_toolset_change` on later changes without silently re-pinning — your
application decides whether to approve.

## Monitoring with notification handlers

Pass notification callbacks to the client factory when configuring
`McpServerConfig`. These are fired for each incoming notification:

```python
def on_progress(params: dict) -> None:
    pct = params.get("progress", 0) / (params.get("total") or 1) * 100
    print(f"Progress: {pct:.0f}% — {params.get('message', '')}")

def on_log(params: dict) -> None:
    print(f"[{params.get('level', 'info').upper()}] {params['data']['message']}")

def on_catalog_changed(kind: str) -> None:
    print(f"Server catalog changed: {kind}")

mcp_servers = [
    McpServerConfig(
        alias="search",
        client=McpServer.streamable_http(
            "https://search.internal/mcp",
            progress_handler=on_progress,
            log_handler=on_log,
            list_changed_handler=on_catalog_changed,
        ),
    ),
]
```

A `list_changed` handler only tells you the server's catalogue moved. The
bridge does not re-fetch tools automatically: reconnect, or call
`list_tools(force_refresh=True)` on the client and re-register, when you need
the new set.

## Live resource updates

Subscribe to resource changes after the client is connected:

```python
client = McpServer.streamable_http(
    "https://api.internal/mcp",
    resource_updated_handler=lambda uri: reload_cache(uri),
)
cfg = McpServerConfig(alias="data", client=client)
```

The `resource_updated_handler` fires whenever the server pushes
`notifications/resources/updated` for a URI that the client has subscribed
to via `client.subscribe_resource(uri)`. This is the legacy mechanism; on a
modern (`2026-07-28`) server, `resources/subscribe` is replaced by
`subscriptions/listen`, which the bundled client does not open automatically
(see [Modern change streams](#modern-change-streams-subscriptionslisten)).

## Cancelling a tool call the agent started

`McpClientProtocol.cancel(request_id, *, reason=None)` sends
`notifications/cancelled` for an id the client is tracking. The bundled clients
allocate request ids internally and `call_tool()` does not return them, so from
the bridge side the practical cancellation is:

- cancel the `asyncio` task that awaits the call — the client then sends
  `notifications/cancelled` with reason `"caller cancelled"` for you;
- or, if your agent framework hands you the JSON-RPC id, call
  `client.cancel(the_id, reason="agent stopped")` directly.

```python
task = asyncio.create_task(client.call_tool("reindex", {"path": "/repo"}))

# ... the agent changes its mind ...
task.cancel()            # sends notifications/cancelled, re-raises CancelledError
```

Pass `cancel_on_cancel=False` to the factory when you do **not** want task
cancellation to notify the server (for example when several agents share one
client and a cancel is only local).

## Sampling handler — server asks the agent's LLM

When a tool on the remote MCP server calls `ctx.sample()`, the server sends
a `sampling/createMessage` request to the client. Provide a `sampling_handler`
so the agent's LLM can respond:

```python
async def handle_sampling(params: dict) -> dict:
    # params: {messages, maxTokens, systemPrompt, ...}
    # Use your LLM client here
    response = await my_llm_client.chat(
        messages=params.get("messages", []),
        max_tokens=params.get("maxTokens", 1024),
        system=params.get("systemPrompt"),
    )
    return {
        "role": "assistant",
        "content": {"type": "text", "text": response.text},
        "model": response.model,
        "stopReason": response.stop_reason,
    }

cfg = McpServerConfig(
    alias="tools",
    client=McpServer.streamable_http(
        url,
        sampling_handler=handle_sampling,
        sampling_tools=True,   # also advertise tool-enabled sampling support
    ),
)
```

Advertising a handler matters on the modern era too: a server will only *ask*
for sampling or elicitation from a client that declared the capability in its
per-request `_meta` envelope. Passing `sampling_handler=` / `elicitation_handler=`
is what puts it there.

## Elicitation handler — server asks for user input

```python
async def handle_elicitation(params: dict) -> dict:
    print(f"Server requests input: {params.get('message')}")
    # Show params["requestedSchema"] as a form to the user
    user_answer = input("> ")
    return {"action": "accept", "content": {"value": user_answer}}

cfg = McpServerConfig(
    alias="tools",
    client=McpServer.streamable_http(url, elicitation_handler=handle_elicitation),
)
```

## Multi round-trip tools in an agent loop

A modern server may answer a tool call with `resultType: "input_required"`
instead of a result. `call_tool_with_mrtr()` drives the retry loop; use it
instead of a bare `client.call_tool()` for any tool that can ask for input:

```python
from lauren_mcp import call_tool_with_mrtr, McpMrtrRoundLimit

async def run_tool(client, name: str, args: dict) -> dict:
    async def on_input(key: str, request: dict) -> dict:
        # request["method"] is "elicitation/create" or "sampling/createMessage";
        # route it to the agent's own elicitation/sampling machinery.
        return await agent_answer(key, request)

    try:
        return await call_tool_with_mrtr(client, name, args, on_input=on_input)
    except McpMrtrRoundLimit:
        return {"content": [{"type": "text", "text": "gave up asking for input"}],
                "isError": True}
```

`max_rounds` (default 4) is a hard stop, so a server that always asks again
cannot spin your agent forever.

## `McpToolBridge` — standalone usage without AgentModule

`McpToolBridge` can be used standalone when `lauren-ai` is not available, or
when you need programmatic control:

```python
from lauren_mcp import McpServerConfig, McpToolBridge, McpServer

bridge = McpToolBridge([
    McpServerConfig(alias="fs", client=McpServer.stdio(["npx", "...", "/tmp"])),
    McpServerConfig(alias="search", client=McpServer.streamable_http(url)),
])
# Optionally attach a tool registry (any object with register_mcp_server)
bridge.set_registry(my_registry)

await bridge.connect_all()
# ... use tools from the registry ...
await bridge.disconnect_all()
```

`connect_all()` iterates each config, calls `client.connect()`, fetches
`list_tools()`, and registers via `registry.register_mcp_server(alias, tools,
client)`. Individual connection failures are logged at ERROR and skipped. A
server rejected by a fixed toolset pin lands in that same path.

## Server composition alternative — `proxies=` in `McpServerModule`

For tighter in-process integration, use `proxies=` on `McpServerModule.for_root()`
instead of the bridge. This registers remote tools in the local MCP catalog
under a prefix, making them directly accessible to clients of your server:

```python
from lauren import module
from lauren_mcp import McpServer, McpServerModule, mcp_server, mcp_tool

@mcp_server("/mcp")
class GatewayServer:
    @mcp_tool()
    async def local_tool(self) -> str:
        return "from gateway"

@module(imports=[
    McpServerModule.for_root(
        GatewayServer,
        transport="streamable",
        proxies=[
            (McpServer.streamable_http("https://backend/mcp"), "backend_"),
        ],
    )
])
class AppModule: pass
```

Clients connecting to `GatewayServer` see both `local_tool` and
`backend_<tool>` for every tool on the remote server. A proxied tool that
returns a remote `input_required` envelope is forwarded to the caller unchanged,
so a downstream modern client can drive the MRTR loop.

## Modern change streams (`subscriptions/listen`)

On a `2026-07-28` server, the GET push channel and `resources/subscribe` are
replaced by one long-lived stream. The bundled client opens it only when you
ask, via `McpStreamableHttpClient.listen()`:

```python
from lauren_mcp._client._streamable import McpStreamableHttpClient

client = McpStreamableHttpClient(url, era="modern")
await client.connect()
try:
    async for frame in client.listen(
        notifications={"toolsListChanged": True, "resourceSubscriptions": ["mem://kb/1"]},
        snapshot=False,
    ):
        if "result" in frame:
            continue                       # the acknowledgment frame
        if frame["method"] == "notifications/tools/list_changed":
            # Re-read the catalogue and hand it to whatever registry your agent
            # uses; McpToolBridge's registry API is:
            #   registry.register_mcp_server(alias, tools, client)
            tools = await client.list_tools(force_refresh=True)
            my_registry.register_mcp_server("kb", tools, client)
finally:
    await client.close()
```

`listen()` lives on the concrete `McpStreamableHttpClient`, not on
`McpClientProtocol`, and it is Streamable HTTP only. It is not opened by
`AgentModule`/`McpToolBridge` — run it yourself when an agent must follow a
catalog that changes at runtime.

## Task-capable tools (`@mcp_tool(task=True)`)

A server can expose a tool that MAY return a task handle. A task is created
only when the client asks for one: it sends `params.task` (`{"ttl": 60000}`) and
declares task support in `capabilities.tasks`. The bundled clients do both by
default (`tasks=True`), so use `call_tool_with_task()` against a `task=True`
tool:

negotiated task support for `tools/call` in `capabilities.tasks`. The
`tools/list` entry says which tools those are: a `task=True` tool carries
`"execution": {"taskSupport": "optional"}` and a plain tool omits `execution`
(the spec default is `"forbidden"`), so you can check before calling rather than
guessing from the result. **The bundled clients declare neither today**, so
`call_tool()` against a `task=True` tool blocks and returns the ordinary
result — the agent does not need to poll `tasks/get`:

```python
# Server side (see the using-mcp-server skill):
@mcp_tool(task=True)
async def reindex(self, path: str) -> str: ...

# Client side with a bundled client: a Task handle, or the ordinary result.
import asyncio

from lauren_mcp import Task

handle = await client.call_tool_with_task("reindex", {"path": "/repo"}, ttl=60000)
if isinstance(handle, Task):
    while not (task := await client.get_task(handle.task_id)).terminal:
        await asyncio.sleep(0.1)
    payload = await client.get_task_result(handle.task_id)  # the CallToolResult
else:
    payload = handle  # no task was created; the blocking result
```

`call_tool()` (no `params.task`) always blocks and returns the ordinary result:
the agent does not need to poll if it never asks for a task. A `task=True` tool
does not force one.

When a handle comes back, poll `tasks/get` (`client.get_task`), enumerate with
`tasks/list` (`client.list_tasks`), and stop with `tasks/cancel`
(`client.cancel_task`) — a cancelled or failed task is recorded as
`cancelled`/`failed`, never left dangling as `working`. `get_task_result`
returns the original request's payload unwrapped (the `CallToolResult` for a
`tools/call` task). The declaration is opt-out with `tasks=False` on any
factory.

## Startup log output

The bridge lives in `lauren_mcp._bridge` and its logger is
`getLogger("lauren_mcp._bridge")`, so in this package the lines are:

```
INFO lauren_mcp._bridge: MCP bridge: loaded 3 tools from 'fs'
INFO lauren_mcp._bridge:   fs__read_file
INFO lauren_mcp._bridge:   fs__write_file
INFO lauren_mcp._bridge:   fs__list_directory
INFO lauren_mcp._bridge: MCP bridge: loaded 2 tools from 'search'
INFO lauren_mcp._bridge:   search__search
INFO lauren_mcp._bridge:   search__get_item
```

## Connection errors

If a server fails to connect at startup, the error is logged at ERROR level and
the remaining servers continue loading:

```
ERROR lauren_mcp._bridge: MCP bridge: failed to connect 'broken': ConnectionRefusedError
INFO  lauren_mcp._bridge: MCP bridge: loaded 2 tools from 'search'
```

`era="modern"` against a legacy server (`McpEraMismatch`) and a fixed toolset
pin that does not match (`McpToolsetDigestMismatch`) are both reported through
this same path.

## Important: separate Lauren apps per server

Lauren's module system does not allow the same `McpDispatcher` provider to be
declared in two modules inside the same app. If you want multiple MCP servers,
pass them all to a single `AgentModule.for_root(mcp_servers=[...])` call.
