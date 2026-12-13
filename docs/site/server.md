# Server guide

A server is one class decorated with `@mcp_server(path)`. Its methods become tools,
resources and prompts via method decorators.

## Registering it

```python
from lauren import LaurenFactory, module
from lauren_mcp import McpServerModule, mcp_server, mcp_tool


@mcp_server("/mcp")
class ShopServer:
    @mcp_tool()
    async def price(self, sku: str) -> float:
        """Return the price of an item."""
        return 9.99


@module(imports=[McpServerModule.for_root(ShopServer)])
class App:
    pass


app = LaurenFactory.create(App)
```

`for_root()` accepts:

| Argument | Meaning |
|---|---|
| `transport` | `"ws"`, `"sse"`, `"streamable"`, `"both"` (ws+sse) or `"all"` |
| `providers` | Extra Lauren providers visible to the server class |
| `imports` | Extra modules whose exports the server can inject |
| `server_info` | Override the advertised name and version |
| `capabilities` | Override the auto-detected capability set |

## Tools

```python
from lauren_mcp import McpToolContext, ToolAnnotations, mcp_tool


@mcp_tool(
    annotations=ToolAnnotations(readOnlyHint=True, title="Search items"),
    timeout=30.0,
)
async def search(self, query: str, limit: int = 10, ctx: McpToolContext = ...) -> list:
    """Search items.

    Args:
        query: Search terms.
        limit: Maximum results to return.
    """
    await ctx.report_progress(0, total=100, message="Searching")
    results = await self.db.search(query, limit)
    await ctx.report_progress(100, total=100)
    return results
```

The `inputSchema` comes from the type hints, the `description` from the docstring, and
the `outputSchema` from the return annotation. A parameter annotated `McpToolContext` is
injected and excluded from the schema.

### Per-tool decorators and ordering

`@use_guards`, `@use_interceptors`, `@use_exception_handlers` and `@set_metadata` apply
to one tool. **`@mcp_tool()` must be the outermost decorator** — Python applies
decorators inside-out, and `@mcp_tool()` reads the attributes the inner ones set:

```python
from lauren import set_metadata, use_guards


@set_metadata("required_role", "admin")   # innermost — applied first
@use_guards(AdminGuard)
@mcp_tool()                               # outermost — reads the attributes above
async def delete_all(self, ctx: McpToolContext) -> dict: ...
```

A guard's `can_activate()` returning `False` rejects the call, serialised as
`INTERNAL_ERROR` with `data.type = "FORBIDDEN"`. Guards are resolved from the Lauren DI
container, so they can take constructor dependencies.

## Resources

A resource is a readable URI. Templates let one method serve many URIs:

```python
from lauren_mcp import mcp_resource


@mcp_resource("/files/{+path}", mime_type="text/markdown")
async def file_resource(self, path: str) -> str:
    """Read a file at any depth.

    Args:
        path: Full relative path, e.g. 'docs/api/index.md'.
    """
    return (self.root / path).read_text()
```

Supported RFC 6570 operators: `{name}` (single segment), `{+name}` (reserved
expansion — matches slashes), `{name*}` and `{?a,b}` (query form). Templates appear in
`resources/templates/list`; concrete URIs returned by the method appear in
`resources/list`.

## Prompts

```python
from lauren_mcp import mcp_prompt


@mcp_prompt(name="summarise", description="Summarise a document")
async def summarise(self, text: str) -> list[dict]:
    """Build a summarisation prompt."""
    return [{"role": "user", "content": f"Summarise this:\n\n{text}"}]
```

## Lifespan

`@mcp_lifespan` opens shared state once and closes it at shutdown. What it yields is
available to every tool as `ctx.lifespan_context`.

```python
from lauren_mcp.server import mcp_lifespan


@mcp_lifespan
async def lifespan(self):
    db = await connect_db()
    try:
        yield {"db": db}
    finally:
        await db.close()
```

## Protocol versions

The server negotiates the best overlap with the client from the set it supports:

- `2025-11-25` (latest)
- `2025-06-18`
- `2025-03-26`
- `2024-11-05`

An unsupported version is answered with `-32022 UnsupportedProtocolVersion` and the
list of versions the server does speak.
