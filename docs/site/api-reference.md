# API reference

Everything below is importable from `lauren_mcp` directly.

## Decorators

| Decorator | Purpose |
|---|---|
| `@mcp_server(path, *, transport=None, ...)` | Mark a class as an MCP server |
| `@mcp_tool(*, name=None, timeout=None, annotations=None, task=False, task_required=False)` | Expose a method as a tool |
| `@mcp_resource(template, *, mime_type=None, size=None)` | Expose a method as a resource |
| `@mcp_prompt(*, name=None, description=None)` | Expose a method as a prompt |
| `@mcp_completion()` | Serve argument completions |
| `@mcp_lifespan` | Async-generator lifespan for shared state |

## Wiring

**`McpServerModule.for_root(server_cls, *, transport="ws", providers=None, imports=None,
server_info=None, capabilities=None)`** — build the Lauren `@module` that mounts the
handlers and transport controllers.

## Server-side types

| Type | Meaning |
|---|---|
| `McpToolContext` | Per-call context: progress, logging, sampling, elicitation, cancellation |
| `McpExecutionContext` | Frozen record passed to guards and interceptors |
| `McpForbiddenError` | Raised when a guard denies; serialised as `FORBIDDEN` |
| `McpCallHandler` | Passed to interceptors; `await call_handler.handle()` continues the chain |
| `ToolAnnotations` | Behavioural hints: `title`, `readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint` |
| `ToolExecution` | `taskSupport`: `"forbidden"`, `"optional"` or `"required"` |

## Client

| Symbol | Purpose |
|---|---|
| `McpServer.stdio` / `.ws` / `.http` / `.streamable_http` | Client factories |
| `McpClientProtocol` | The client interface all four return |
| `McpCallError` | Raised on a JSON-RPC error response; carries `code`, `message`, `data` |
| `McpServerConfig` | `alias` + `client`, used by the bridge |
| `McpToolBridge` | Connect several servers and expose their tools to an agent |

## Content blocks

`TextContent`, `ImageContent`, `AudioContent`, `EmbeddedResource`, `ResourceLink`,
`ToolUseContent`, `ToolResultContent`. Each serialises to the schema's camelCase wire
form and accepts an optional `annotations`.

## Version constants

`LATEST` is `"2026-07-28"` (the modern era, and the default). A legacy peer negotiates `"2025-11-25"`, exposed as `LEGACY_LATEST`. `SUPPORTED` holds every version the library speaks:
`2024-11-05`, `2025-03-26`, `2025-06-18`, `2025-11-25`.

## Errors

`McpSamplingNotAvailable`, `McpSamplingPolicyError`, `McpElicitationNotAvailable`,
`McpUrlElicitationNotAvailable`, `McpElicitationPolicyError`, `McpRootsNotAvailable`,
`McpParseError`, `McpToolNameCollision`, `McpForbiddenError`, `McpCallError`.
