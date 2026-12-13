# Overview

`lauren-mcp` is a **Model Context Protocol** (MCP) server and client for the
[Lauren](https://github.com/lauren-framework/lauren) Python web framework.

It does two things:

- **Server** — turn any Lauren service into an MCP endpoint. Decorate a class with
  `@mcp_server("/mcp")` and its methods with `@mcp_tool()`, and the framework generates
  JSON Schemas from your type hints, routes `tools/call`, and serves it over WebSocket,
  HTTP+SSE or Streamable HTTP.
- **Client** — connect to *any* MCP server with `McpServer.stdio/ws/http/streamable`,
  and bind its tools into a Lauren AI agent with `McpToolBridge`.

## Why it exists

Lauren already has dependency injection, guards, interceptors and a lifespan system.
`lauren-mcp` exposes all of that over MCP instead of asking you to write a second
application:

```python
from lauren import LaurenFactory, module
from lauren_mcp import McpServerModule, mcp_server, mcp_tool


@mcp_server("/mcp")
class CalculatorServer:
    @mcp_tool()
    async def add(self, a: int, b: int) -> int:
        """Add two integers."""
        return a + b


@module(imports=[McpServerModule.for_root(CalculatorServer, transport="streamable")])
class App:
    pass


app = LaurenFactory.create(App)
```

That is a complete MCP server. `tools/list` reports `add` with an `inputSchema` derived
from the signature and a `description` taken from the docstring; `tools/call` runs it.

## What you get for free

| Lauren feature | How it surfaces over MCP |
|---|---|
| Dependency injection | `__init__` dependencies are injected into the `@mcp_server` class |
| `@use_guards` | A guard returning `False` rejects the call as `FORBIDDEN` |
| `@use_interceptors` | Wrap the tool invocation, in order |
| `@mcp_lifespan` | An async generator that yields a context dict; closed on shutdown |
| Type hints | JSON Schema for parameters **and** result |
| Docstrings | Tool descriptions (Google, Sphinx and NumPy styles all parse) |

## Where to go next

- [Getting started](getting-started.md) — install and run the smallest server.
- [Server guide](server.md) — decorators, resources, prompts, transports.
- [Client guide](client.md) — connect, call tools, handle progress and sampling.
- [Tool context](tool-context.md) — progress, logging, sampling and elicitation.
- [API reference](api-reference.md) — the full decorator surface.
