# Getting started

Install the library, run a two-line MCP server, and call it from a client.

## Install

```sh
uv add lauren-mcp
```

Or with pip:

```sh
pip install lauren-mcp
```

`lauren-mcp` needs Python 3.11+ and `lauren` 1.6.0 or newer. The core install includes
the WebSocket and HTTP server transports. Optional extras:

| Extra | Adds |
|---|---|
| `lauren-mcp[ws]` | WebSocket **client** |
| `lauren-mcp[http]` | HTTP/SSE **client** |
| `lauren-mcp[cli]` | the `lmcp` command (Typer, Uvicorn, clients) |
| `lauren-mcp[otel]` | OpenTelemetry tracing spans |

## Your first server

Save this as `server.py`:

```python
from lauren import LaurenFactory, module
from lauren_mcp import McpServerModule, mcp_server, mcp_tool


@mcp_server("/mcp")
class CalculatorServer:
    @mcp_tool()
    async def add(self, a: int, b: int) -> int:
        """Add two integers.

        Args:
            a: First addend.
            b: Second addend.
        """
        return a + b


@module(imports=[McpServerModule.for_root(CalculatorServer, transport="all")])
class App:
    pass


app = LaurenFactory.create(App)
```

Run it with the CLI, which serves the Lauren app and mounts every transport:

```sh
uv run --extra cli lmcp run server.py --host 127.0.0.1 --port 8000
```

`transport="all"` mounts three endpoints on the same app:

| Transport | URL |
|---|---|
| WebSocket | `ws://127.0.0.1:8000/mcp/ws` |
| HTTP+SSE | `http://127.0.0.1:8000/mcp/sse` |
| Streamable HTTP | `http://127.0.0.1:8000/mcp/` |

## Talk to it

In another terminal, use the bundled client:

```python
import asyncio

from lauren_mcp import McpServer


async def main() -> None:
    client = McpServer.streamable_http("http://127.0.0.1:8000/mcp")
    await client.connect()
    tools = await client.list_tools()
    print([t.name for t in tools])                       # ['add']
    result = await client.call_tool("add", {"a": 2, "b": 3})
    print(result["content"][0]["text"])                  # 5
    await client.close()


asyncio.run(main())
```

Or drive it from any MCP-capable host by pointing it at the Streamable HTTP URL.

## Next

- Add columns of real behaviour with the [server guide](server.md).
- Inject a database into the server — see [Tool context](tool-context.md).
- Expose it as a resource or prompt: [Server guide](server.md#resources).
