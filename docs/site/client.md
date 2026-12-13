# Client guide

`McpServer` has four factories. All return an `McpClientProtocol`, and all speak the
same protocol — the choice is only about transport.

```python
from lauren_mcp import McpServer

client = McpServer.stdio(["python", "-m", "myserver"])
client = McpServer.ws("ws://localhost:8000/mcp/ws", headers={"Authorization": "Bearer x"})
client = McpServer.http("http://localhost:8000/mcp")            # legacy HTTP+SSE
client = McpServer.streamable_http("http://localhost:8000/mcp") # recommended
```

Call `await client.connect()` first and `await client.close()` when done. After
`connect()`, `client.protocol_version` is the negotiated version (for example
`"2025-11-25"`).

## Calling tools

```python
tools = await client.list_tools()
result = await client.call_tool("add", {"a": 2, "b": 3})
text = result["content"][0]["text"]
```

`call_tool` returns the raw `CallToolResult` dict, so both `content` and
`structuredContent` are available.

## Reading resources and prompts

```python
content = await client.read_resource("file:///tmp/notes.md")
templates = await client.list_resource_templates()
prompts = await client.list_prompts()
prompt = await client.get_prompt("summarise", {"text": "..."})
```

## Progress and logs

Pass handlers instead of polling:

```python
def on_progress(p: dict) -> None:
    print(f"{p['progress']}/{p.get('total', '?')} {p.get('message', '')}")


def on_log(p: dict) -> None:
    print(f"[{p['level']}] {p['data']['message']}")


client = McpServer.streamable_http(
    "http://localhost:8000/mcp",
    progress_handler=on_progress,
    log_handler=on_log,
)
```

## Tasks (long-running calls)

MCP 2025-11-25 lets a client ask the server to run a call as a task instead of
blocking. The server must negotiate `capabilities.tasks`; then:

```python
handle = await client.call_tool_with_task("reindex", {"path": "."}, ttl=60_000)
task = await client.get_task(handle.taskId)
if task.is_terminal:
    payload = await client.get_task_result(handle.taskId)
```

`call_tool_with_task` returns a task handle when the server creates a task, and the
ordinary result when it does not (for example when the tool does not declare
`task=True`). The four `tasks/*` methods are `list_tasks`, `get_task`, `cancel_task`
and `get_task_result`. Pass `tasks=False` to a factory if you do not want the client to
advertise the capability.

## Bridging a remote server into an agent

`McpToolBridge` connects to a server and exposes its tools as callables your Lauren AI
agent can invoke:

```python
from lauren_mcp import McpServer, McpServerConfig, McpToolBridge

bridge = McpToolBridge(
    servers=[
        McpServerConfig(
            alias="fs",
            client=McpServer.stdio(
                ["npx", "-y", "@modelcontextprotocol/server-filesystem", "/tmp"],
                max_retries=0,
            ),
        ),
    ]
)
await bridge.connect_all()
# Tools are addressable as fs__read_file, fs__list_directory, ...
await bridge.disconnect_all()
```

Each tool is named `<alias>__<tool>` so two servers can expose a tool with the same
name without colliding.

## Errors

When the server returns a JSON-RPC error, client methods raise `McpCallError`, which
carries `code`, `message` and `data`:

```python
from lauren_mcp import McpCallError

try:
    await client.call_tool("missing", {})
except McpCallError as exc:
    print(exc.code, exc.message)
```
