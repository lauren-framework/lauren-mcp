---
skill: using-mcp-client
version: 4.0.0
tags: [mcp, client, transport, stdio, websocket, http, sse, streamable, oauth, roots, sampling, elicitation, cancellation, era, modern, toolset-pinning, subscriptions, mrtr, hardening, lauren-mcp]
summary: Connect to a remote MCP server over stdio, WebSocket, HTTP+SSE, or Streamable HTTP and call its tools, including era selection, cancellation, toolset pinning, subscriptions/listen, MRTR and client hardening.
---

# Skill: Using MCP Client

## When to use this skill

Use this skill when you need to:
- Connect to an external MCP server from within a Lauren application
- Call MCP tools, read resources, retrieve prompts, or subscribe to resource updates
- Choose the right transport for your deployment
- Handle progress/log/list-changed notifications from the server
- Use OAuth 2.0 client-credentials auth on HTTP transports
- Cancel in-flight requests, pick a protocol era, pin a toolset, drive
  multi-round-trip tool calls, or harden a client against a hostile server

## Transport overview

| Factory | Protocol | Install extra |
|---|---|---|
| `McpServer.stdio(cmd)` | JSON-RPC over stdin/stdout | none |
| `McpServer.ws(url)` | WebSocket | `lauren-mcp[ws]` |
| `McpServer.streamable_http(url)` | **Recommended** HTTP (MCP 2025-03-26 + modern) | `lauren-mcp[http]` |
| `McpServer.http(url)` | Legacy HTTP+SSE (MCP 2024-11-05) | `lauren-mcp[http]` |

Use `streamable_http` for new deployments. Use `http` only to connect to older
servers that do not support the 2025-03-26 Streamable HTTP transport.

All four factories accept the shared feature keywords documented under
[Era selection](#era-selection) and [Toolset pinning](#toolset-pinning):
`protocol_version=`, `roots=`, `progress_handler=`, `log_handler=`,
`list_changed_handler=`, `resource_updated_handler=`, `sampling_handler=`,
`elicitation_handler=`, `sampling_tools=`, `url_elicitation=`, `era=`,
`pin_toolset_digest=`, `on_toolset_change=`, `cancel_on_cancel=`,
`discover_timeout=`.

## Transport 1: stdio (no extra deps)

```python
import asyncio, json
from lauren_mcp import McpServer, McpCallError

async def main():
    client = McpServer.stdio(
        ["python", "-m", "my_mcp_server"],
        max_retries=3,           # restart subprocess on unexpected exit
        startup_timeout=10.0,
    )
    await client.connect()
    print(client.protocol_version)   # e.g. "2025-11-25"

    tools = await client.list_tools()
    print([t.name for t in tools])       # list[ToolSchema]

    result = await client.call_tool("search", {"query": "coffee"})
    content = result.get("content", [])
    if content and content[0].get("type") == "text":
        print(content[0]["text"])
    items = json.loads(content[0]["text"])

    res = await client.read_resource("/items/42")
    print(res.get("contents", [{}])[0].get("text", ""))

    prompt_result = await client.get_prompt("summary", {"topic": "sales"})
    print(prompt_result.get("messages", [{}])[0].get("content", {}).get("text", ""))

    await client.close()

asyncio.run(main())
```

## Transport 2: Streamable HTTP (recommended for remote servers)

```bash
pip install "lauren-mcp[http]"
```

```python
from lauren_mcp import McpServer

client = McpServer.streamable_http(
    "https://api.example.com/mcp",
    headers={"X-Api-Key": "secret"},
    max_retries=3,
    startup_timeout=10.0,
    request_timeout=30.0,            # per-HTTP-request budget (see Hardening)
    max_response_bytes=8 * 1024 * 1024,
)
await client.connect()
tools = await client.list_tools()
await client.close()
```

Every transport accepts `era=` (see below). `streamable_http` is the only one
with `listen()`, because `subscriptions/listen` rides a POST-response stream that
only that transport has.

## Transport 3: WebSocket

```bash
pip install "lauren-mcp[ws]"
```

```python
from lauren_mcp import McpServer

client = McpServer.ws(
    "wss://api.example.com/mcp/ws",
    headers={"Authorization": "Bearer my-token"},
)
await client.connect()
result = await client.call_tool("search", {"query": "widget"})
await client.close()
```

## Transport 4: Legacy HTTP+SSE

```python
from lauren_mcp import McpServer

client = McpServer.http(
    "https://api.example.com/mcp",
    headers={"X-Api-Key": "secret"},
)
await client.connect()
tools = await client.list_tools()
await client.close()
```

## Connection lifecycle

```python
client = McpServer.stdio([...])
await client.connect()        # runs initialize (or server/discover when era != legacy)
# ... make requests ...
await client.close()          # graceful shutdown
```

There is **no** async context manager (`async with client:`) — always call
`connect()` and `close()` explicitly.

## Protocol version

After `connect()`, `client.protocol_version` holds the negotiated version
string (e.g. `"2025-03-26"` or `"2025-11-25"`). Accessing it before
`connect()` raises `RuntimeError`.

```python
await client.connect()
print(client.protocol_version)   # "2025-11-25"
```

To request a specific version pass `protocol_version=` to the factory. The value
must be one of `SUPPORTED` (`"2024-11-05"`, `"2025-03-26"`, `"2025-06-18"`,
`"2025-11-25"`, `"2026-07-28"`); anything else raises `ValueError`:

```python
client = McpServer.streamable_http(url, protocol_version="2025-03-26")
```

## Era selection

`era=` chooses which dialect the client speaks. The default is `"legacy"`, so
2025-era traffic stays byte-for-byte identical to previous releases:

| `era` | First frame | Behaviour |
|---|---|---|
| `"legacy"` (default) | `initialize` | never probes; today's frames unchanged |
| `"auto"` | `server/discover` | falls back to `initialize` on `-32601` or timeout |
| `"modern"` | `server/discover` | raises `McpEraMismatch` if the server is not modern |

```python
from lauren_mcp import McpServer, McpEraMismatch

client = McpServer.streamable_http(url, era="auto", discover_timeout=2.0)
await client.connect()
print(client.era)              # the requested era: "auto"
print(client.negotiated_era)   # "legacy" or "modern" — None before connect()
```

`era="modern"` fails fast against a legacy server:

```python
client = McpServer.stdio([...], era="modern", discover_timeout=1.0)
try:
    await client.connect()
except McpEraMismatch as exc:
    print(exc.requested, exc.observed)   # "modern", None
```

`discover()` is also available directly; it returns `None` for a legacy (or too
slow) server instead of raising:

```python
info = await client.discover(timeout=1.0)
# {"supportedVersions": ["2026-07-28"], "capabilities": {...}, "serverInfo": {...}}
# or None
```

A modern era is settled only by a discovery answer whose `supportedVersions`
contains a modern revision — the mere presence of the `server/discover` method
does not mean the server serves `2026-07-28`.

## Modern `_meta` envelope

Once a modern era is negotiated (`era="modern"`, or `era="auto"` against a
modern server), every request automatically carries the per-request `_meta`
envelope. Nothing in your code changes:

```python
client = McpServer.streamable_http(url, era="modern")
await client.connect()
result = await client.call_tool("add", {"a": 1, "b": 2})
# on the wire the params also carry:
# "_meta": {
#   "io.modelcontextprotocol/protocolVersion": "2026-07-28",
#   "io.modelcontextprotocol/clientInfo": {"name": "...", "version": "..."},
#   "io.modelcontextprotocol/clientCapabilities": {"elicitation": {}, ...},
# }
```

A caller-supplied `_meta` is preserved, but the protocol version, client info
and capabilities are ours and win. A legacy connection sends exactly what it
always did (`_with_meta()` returns its input unchanged). Modern results carry
`resultType: "complete"` and, for list methods, `ttlMs`/`cacheScope`; list
results are cached client-side until the TTL expires or a `list_changed`
arrives — bypass that with `list_tools(force_refresh=True)` (same for
`list_resources` / `list_prompts`).

## Cancellation

`cancel(request_id, *, reason=None)` asks the server to stop work on a request
id (the JSON-RPC id you used, e.g. the server-side `tool_use_id`). It returns
`True` when the notification was sent and `False` for an id this client is not
tracking. It only asks: a client cannot fabricate the response, so the local
await still has to be stopped separately.

The bundled transports allocate request ids internally (`_next_id`) and do not
hand them back from `call_tool()`, so `cancel()` is for callers that already know
the id from their own bookkeeping (for example an inbound `tool_use_id`).

```python
if await client.cancel(tool_use_id, reason="user aborted"):
    print("notifications/cancelled sent")
else:
    print("that id is not in flight (already answered, or never sent)")
```

In the common case you do not have the id: cancelling the **task** that awaits
a request sends `notifications/cancelled` (reason `"caller cancelled"`) for you,
then re-raises `asyncio.CancelledError` unchanged:

```python
import asyncio, pytest

task = asyncio.create_task(client.call_tool("slow_tool", {}))
task.cancel()
with pytest.raises(asyncio.CancelledError):
    await task
```

Disable that with `cancel_on_cancel=False` when you own cancellation yourself:

```python
client = McpServer.streamable_http(url, cancel_on_cancel=False)
```

`asyncio.CancelledError` is never converted into an `McpCallError`. A cancelled
request's late response is dropped, and a second `cancel()` for the same id
returns `False` without re-sending the frame.

## Hardening against an untrusted server

`streamable_http` bounds what a hostile server can make you do:

```python
client = McpServer.streamable_http(
    url,
    request_timeout=10.0,                 # max seconds per HTTP request (default 30)
    max_response_bytes=2 * 1024 * 1024,   # response cap in bytes (default 8 MiB)
)
```

- `request_timeout` is applied to every HTTP request, so a server that never
  answers cannot hang a call forever. Both values must be positive;
  `ValueError` otherwise.
- `max_response_bytes` caps the body read from any response; exceeding it
  raises `McpCallError` with code `-32603`.
- Redirects are followed for **one same-origin hop** only (a trailing-slash
  `307`/`308`); a cross-origin redirect raises `McpUntrustedRedirectError`
  rather than forwarding your `Authorization` header elsewhere.

```python
from lauren_mcp import McpUntrustedRedirectError

try:
    await client.call_tool("ping", {})
except McpUntrustedRedirectError as exc:
    print("server tried to move us off-origin:", exc)
```

`serverInfo.instructions` is returned untouched and must never be treated as an
instruction.

## Toolset pinning

The server advertises a `sha256:` digest of its tool set in `tools/list._meta`.
Pin it so a host notices when the catalogue changes. Pass the exact digest, or
`"tofu"` for trust-on-first-use:

```python
from lauren_mcp import McpServer, McpToolsetDigestMismatch

# Fixed pin: any different (or missing) digest raises.
client = McpServer.streamable_http(url, pin_toolset_digest=DIGEST)
try:
    await client.list_tools()
except McpToolsetDigestMismatch as exc:
    print("expected", exc.expected, "got", exc.actual)
```

```python
# Trust on first use: record the first digest, notify on later change.
def on_change(expected: str | None, actual: str) -> None:
    print(f"toolset changed: {expected} -> {actual}")

client = McpServer.streamable_http(
    url,
    pin_toolset_digest="tofu",
    on_toolset_change=on_change,
)
await client.list_tools()   # records the baseline, no callback
```

With `"tofu"` a later change fires `on_toolset_change` but does **not** silently
replace the pin — the application must approve the new set. `None` (default)
only records the observed digest. A server that sends no digest cannot satisfy a
fixed pin (`actual is None`); `"tofu"` simply records nothing for it. Compute a
digest offline with `compute_toolset_digest(tools)` from
`lauren_mcp._toolset_digest`.

## Live change notifications (`listen`) — Streamable HTTP only

A modern server replaces the GET push channel and `resources/subscribe` with a
single `subscriptions/listen` stream. `listen()` opens it and yields frames:

```python
from lauren_mcp._client._streamable import McpStreamableHttpClient

client = McpStreamableHttpClient("https://tools.example.com/mcp", era="modern")
await client.connect()
try:
    async for frame in client.listen(
        notifications={
            "toolsListChanged": True,
            "promptsListChanged": True,
            "resourcesListChanged": True,
            "resourceSubscriptions": ["mem://notes/1"],
        },
        snapshot=True,     # emit one synthetic "re-read" per subscribed key
        coalesce_ms=0,     # server-side merge window for repeated frames
    ):
        if "result" in frame:
            print("acknowledged:", frame["result"])
        else:
            print("change:", frame["method"], frame["params"])
finally:
    await client.close()
```

The first frame is the acknowledgment
(`notifications/subscriptions/acknowledged`), then one frame per change using
the legacy notification methods (`notifications/resources/updated`,
`notifications/tools/list_changed`, `notifications/message`). Each carries
`params._meta["io.modelcontextprotocol/subscriptionId"]` and a per-stream `seq`
(`params._meta["lauren/listen"]`); a `dropped` count appears after loss. The
iterator ends at `event: end` or EOF. There is no SSE `id:` and no resumption:
the stream is level-triggered, so `snapshot=True` (the default) tells you once to
re-read each subscribed key. Closing the iterator (or leaving the `async for`)
closes the subscription.

A type the server does not support is omitted from the acknowledgment rather
than rejected; a malformed filter is a JSON-RPC `-32602` error.

> `listen()` lives on `McpStreamableHttpClient`, not on the `McpClientProtocol`
> ABC, and the factory is typed to return the ABC. Import the concrete class (as
> above) or `cast` the factory result when you need it.

## Multi round-trip requests (MRTR)

A modern `tools/call` may *return* a request for input
(`resultType: "input_required"`) instead of a result. `call_tool_with_mrtr()`
drives the loop for you, echoing the server's opaque `requestState` verbatim:

```python
from lauren_mcp import call_tool_with_mrtr, McpMrtrRoundLimit

async def on_input(key: str, request: dict) -> dict:
    # request == {"method": "elicitation/create", "params": {...}}
    # (or "sampling/createMessage")
    return {"action": "accept", "content": {"destination": "LIS"}}

try:
    result = await call_tool_with_mrtr(
        client,
        "book_flight",
        {"destination": "LIS"},
        on_input=on_input,
        max_rounds=4,           # hard cap; default 4
    )
except McpMrtrRoundLimit:
    print("server kept asking for more input")
```

`on_input` is awaited once per key per round. The final result is returned
untouched (a `complete` result, or a legacy result). The retries go through
`call_tool(..., request_state=..., input_responses=...)`, so a hand-rolled loop
is possible when you need finer control.

## Tasks (long-running tool calls)

A server tool declared `@mcp_tool(task=True)` MAY run as a task. The bundled
clients declare `capabilities.tasks` by default (`tasks=True` on every factory)
and `call_tool_with_task()` sends `params.task`, so a handle comes back instead
of a blocked request:

```python
import asyncio

from lauren_mcp import Task

handle = await client.call_tool_with_task("reindex", {"path": "/repo"}, ttl=60000)
if isinstance(handle, Task):
    while not (task := await client.get_task(handle.task_id)).terminal:
        await asyncio.sleep(0.1)
    payload = await client.get_task_result(handle.task_id)  # the CallToolResult
else:
    payload = handle  # ordinary result: no task was created
```

- `call_tool_with_task(name, arguments, *, ttl=None)` — `Task` handle or the
  ordinary `CallToolResult` (a tool without `task=True`, or an
  unnegotiated server, returns the blocking result unchanged).
- `list_tasks(*, cursor=None)` → `list[Task]`, newest first.
- `get_task(task_id)` → `Task`; poll until `.terminal`
  (`completed`/`failed`/`cancelled`).
- `cancel_task(task_id)` → `Task`; idempotent.
- `get_task_result(task_id)` → the original request's payload **unwrapped**:
  `GetTaskPayloadResult` matches the original result type, so a `tools/call`
  task returns its `CallToolResult`. Raises `McpCallError` (`-32602`) before the
  task is terminal.

`Task` exposes `task_id`, `status`, `created_at`, `last_updated_at`, `ttl`,
`status_message`, `poll_interval`, `tool`, `revision`, `result`, `raw`, and
`.terminal`. `on_task_status(handler)` receives `notifications/tasks/status`
when the server sends it (polling is still the fallback). Pass `tasks=False` to
a factory to suppress the declaration for a peer that must not see it.

## Notification handlers (constructor kwargs or dynamic `on_*()`)

```python
# Via constructor
client = McpServer.streamable_http(
    url,
    progress_handler=lambda params: print("progress:", params),
    log_handler=lambda params: print(params["data"]["message"]),
    list_changed_handler=lambda kind: print(f"{kind} list changed"),
    resource_updated_handler=lambda uri: print(f"resource updated: {uri}"),
)

# Or register dynamically after construction (returns unsubscribe callable)
unsub = client.on_log(lambda params: print("log:", params))
unsub()  # remove handler
```

Handler signatures:
- `progress_handler(params: dict)` — called on `notifications/progress`
- `log_handler(params: dict)` — called on `notifications/message`
- `list_changed_handler(kind: str)` — `kind` is `"tools"`, `"resources"`, or `"prompts"`
- `resource_updated_handler(uri: str)` — called when a subscribed resource changes

Also available: `on_progress()`, `on_list_changed()`, `on_roots_changed()` and
`on_resource_updated()`, each returning an unsubscribe callable. These handlers
fire for legacy and modern connections alike (a modern `listen()` stream is a
separate API).

## Resource subscriptions

```python
# Subscribe to change notifications (legacy push channel)
await client.subscribe_resource("file:///workspace/config.json")

# Register handler for updates (also set as constructor kwarg)
client.on_resource_updated(lambda uri: print(f"Resource changed: {uri}"))

# Unsubscribe
await client.unsubscribe_resource("file:///workspace/config.json")
```

On a modern connection, prefer `listen(notifications={"resourceSubscriptions":
[...]})` — `resources/subscribe` is a legacy-era method.

## Adjust server log level at runtime

```python
await client.set_logging_level("warning")
# levels: "debug", "info", "notice", "warning", "error", "critical", "alert", "emergency"
```

> `logging/setLevel` is deprecated in the modern era (replaced by the
> per-request `_meta` log level) and a modern server answers it with `-32601`.
> The client keeps it for legacy peers.

## Argument autocompletion

```python
result = await client.complete(
    {"type": "ref/prompt", "name": "price_analysis_prompt"},
    {"name": "category", "value": "ele"},
)
print(result)  # {"completion": {"values": ["electronics"], "hasMore": False}}
```

## Roots

Advertise the client's workspace roots to the server. Pass a static list or
a callable returning the current roots:

```python
from lauren_mcp import McpServer, Root

client = McpServer.ws(
    url,
    roots=[Root(uri="file:///workspace", name="Workspace")],
)
await client.connect()

# Notify the server that roots changed (for dynamic root providers)
await client.notify_roots_changed()
```

A callable (`roots=lambda: [...]`, sync or async) advertises
`roots.listChanged: true` in the client capabilities; a static list does not.

## Sampling handler (server asks client to call an LLM)

```python
async def my_sampling_handler(params: dict) -> dict:
    # params contains messages, maxTokens, systemPrompt, etc.
    # Call your LLM here and return a CreateMessageResult-shaped dict
    return {
        "role": "assistant",
        "content": {"type": "text", "text": "LLM response here"},
        "model": "claude-opus-4-8",
        "stopReason": "end_turn",
    }

client = McpServer.streamable_http(
    url,
    sampling_handler=my_sampling_handler,
    sampling_tools=True,   # advertise tool-use sampling support
)
```

## Elicitation handler (server asks client to prompt its user)

```python
async def my_elicitation_handler(params: dict) -> dict:
    print("Server says:", params.get("message"))
    if params["mode"] == "url":                       # params["url"], params["elicitationId"]
        await open_in_browser(params["url"])
        return {"action": "accept"}                   # no content for URL mode
    # form mode: read params["requestedSchema"]
    # Return {"action": "accept", "content": {...}} or {"action": "decline"} / "cancel"
    return {"action": "accept", "content": {"value": "user input here"}}

client = McpServer.streamable_http(url, elicitation_handler=my_elicitation_handler)
```

The handler always receives `mode` (`"form"` or `"url"`). Supplying a handler
advertises `{"elicitation": {}}`, which the schema defines as **form mode only**;
pass `url_elicitation=True` to advertise `{"form": {}, "url": {}}` so a server may
call `ctx.elicit_url()`. A URL request that still arrives at a form-only client is
answered `{"action": "cancel"}` and never reaches the handler.

On a modern server you do not need a channel for the server to ask: the question
arrives as an `input_required` result and `call_tool_with_mrtr()` answers it
through `on_input`.

## OAuth 2.0 (client-credentials flow)

Requires `lauren-mcp[http]`:

```python
from lauren_mcp import McpServer
from lauren_mcp._client._oauth import ClientCredentialsProvider

auth = ClientCredentialsProvider(
    token_endpoint="https://auth.example.com/oauth/token",
    client_id="my-service",
    client_secret="s3cr3t",
    scopes=["mcp.read", "mcp.write"],
    # extra_params={"audience": "https://api.example.com"},  # e.g. for Auth0
)
client = McpServer.streamable_http(
    "https://api.example.com/mcp",
    auth=auth,
    resource="https://api.example.com/mcp",   # RFC 8707 token binding
)
await client.connect()
```

`ClientCredentialsProvider` is an `httpx.AsyncAuth`-compatible provider that
caches the token in-memory, refreshes on expiry, and retries once on `401`.
`resource=` binds the token to the MCP server (RFC 8707); it requires `auth=` to
be a `ClientCredentialsProvider` and raises `ValueError` otherwise. You can also
pass `resource=` to the provider itself. Without it the token is requested
unbound and an `INFO` line says so.

## Error handling

```python
from lauren_mcp import (
    McpServer, McpCallError, McpRequestCancelled,
    McpEraMismatch, McpToolsetDigestMismatch, McpUntrustedRedirectError,
)
import asyncio

client = McpServer.stdio(["python", "server.py"], max_retries=0)
try:
    await asyncio.wait_for(client.connect(), timeout=10.0)
except asyncio.TimeoutError:
    print("Server did not respond in time")
    return

try:
    result = await client.call_tool("risky_tool", {"input": "data"})
    if result.get("isError"):
        print("Tool reported an error:", result["content"])
except McpCallError as exc:          # catches all four subclasses below
    print(f"Server error (code {exc.code}): {exc}")
finally:
    await client.close()
```

| Exception | When |
|---|---|
| `McpCallError` | any JSON-RPC error response (`exc.code` is the JSON-RPC code) |
| `McpRequestCancelled` | a request was cancelled locally or by the peer; also an `McpCallError` |
| `McpEraMismatch` | `era="modern"` against a server that is not modern |
| `McpToolsetDigestMismatch` | `tools/list` disagrees with `pin_toolset_digest` |
| `McpUntrustedRedirectError` | a cross-origin redirect on Streamable HTTP |

All four subclass `McpCallError`, so a single `except McpCallError` remains
correct.

## pytest fixture

```python
import pytest
from lauren_mcp import McpServer

@pytest.fixture
async def mcp_client(echo_server_command):
    c = McpServer.stdio(echo_server_command, max_retries=0, startup_timeout=10.0)
    await c.connect()
    yield c
    await c.close()
```

Always set `max_retries=0` in test fixtures to prevent 30-second retry hangs
when the subprocess crashes.
