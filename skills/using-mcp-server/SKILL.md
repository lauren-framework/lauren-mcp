---
skill: using-mcp-server
version: 4.0.0
tags: [mcp, server, decorator, lauren, lifespan, structured-output, composition, guards, interceptors, exception-handlers, set-metadata, tasks, presentation, host-profiles, protocol-eras, subscriptions, lauren-mcp]
summary: Expose a Lauren service as an MCP server using @mcp_server, @mcp_tool, @mcp_resource, @mcp_prompt, and @mcp_lifespan(), including the 2.0 modern-era, tasks, presentation, and host-profile features.
---

# Skill: Using MCP Server

## When to use this skill

Use this skill when you need to:
- Expose a Lauren service so that AI clients can discover and call its tools
- Add resource, prompt, or completion endpoints to a Lauren application
- Use lifecycle hooks, context injection, structured output, or server composition
- Wire an `@mcp_server` class into a Lauren app with `McpServerModule.for_root()`
- Serve modern (`2026-07-28`) peers, run long tools as tasks, budget the tool
  catalogue, or emit a host-specific config

## Core decorator signatures

```python
@mcp_server(path, *, transport="ws", cache=None, schema_validation=None)
# transport: "ws" | "sse" | "streamable" | "both" | "all"
# cache: CachePolicy for 2026-07-28 list results (ttlMs / cacheScope)
# schema_validation: "off" | "warn" | "strict" (default: env, else "warn")

@mcp_tool(
    *,
    name=None,           # override method name
    description=None,    # override docstring
    title=None,          # human-readable display name for UIs
    annotations=None,    # ToolAnnotations(readOnlyHint=True, destructiveHint=False, ...)
    timeout=None,        # per-call deadline in seconds (float)
    tags=None,           # frozenset[str] | set[str] — categorical tags
    meta=None,           # dict[str, Any] — opaque metadata forwarded under _meta
    summarise=None,      # short summary a deferring host sees instead of description
    max_tokens=None,     # cap this tool's description prose (full mode)
    verbatim=False,      # absolute: no summary, no cap, no output clamp
    always_load=False,   # mark for hosts that defer tool definitions
    output_schema=None,  # Pydantic model / dataclass / TypedDict / JSON Schema dict
    structured_output=None,  # None=auto, True=force, False=disable
    task=False,          # MAY run as a task: only when the peer sends params.task
                         # and negotiated capabilities.tasks for tools/call
)

@mcp_resource(uri_template, *, name=None, description=None, title=None,
              mime_type=None, annotations=None)
# uri_template supports {param}, {+path} multi-segment, {?page,size} query params

@mcp_prompt(name=None, *, description=None, title=None)

@mcp_lifespan()   # method decorator — async generator; yields dict → lifespan_context

@mcp_completion(target, argument, *, ref_type="ref/prompt")
# target: prompt name or resource URI template
# argument: argument name within that target
```

## Complete realistic example

```python
# app.py
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Annotated

from pydantic import BaseModel, Field

from lauren import LaurenFactory, module
from lauren_mcp import (
    McpServerModule,
    McpToolContext,
    ResourceAnnotations,
    ToolAnnotations,
    ToolOutput,
    mcp_completion,
    mcp_lifespan,
    mcp_prompt,
    mcp_resource,
    mcp_server,
    mcp_tool,
)


# --- Pydantic model for structured output ---
class SearchResult(BaseModel):
    id: int
    name: str
    price: float
    score: float


ITEMS = [
    {"id": 1, "name": "Widget A", "price": 9.99},
    {"id": 2, "name": "Widget B", "price": 19.99},
    {"id": 3, "name": "Gadget C", "price": 49.99},
]


@mcp_server("/mcp", transport="all")   # WebSocket + Streamable HTTP
class ShopServer:

    # ------------------------------------------------------------------
    # Lifespan: runs at startup; dict yielded → ctx.lifespan_context
    # ------------------------------------------------------------------

    @mcp_lifespan()
    async def lifespan(self):
        db = {"connection": "open"}       # stand-in for a real DB connection
        try:
            yield {"db": db, "boot_ts": asyncio.get_event_loop().time()}
        finally:
            db["connection"] = "closed"   # cleanup on shutdown

    # ------------------------------------------------------------------
    # Tools
    # ------------------------------------------------------------------

    @mcp_tool(
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
        timeout=30.0,
        tags={"read", "search"},
        output_schema=SearchResult,       # structured output advertised to clients
    )
    async def search(
        self,
        query: str,
        limit: Annotated[int, Field(description="Max results", ge=1, le=100)] = 10,
        ctx: McpToolContext | None = None,
    ) -> list[dict]:
        """Search shop items by name.

        Args:
            query: Search terms to match against item names.
            limit: Maximum number of results (default 10).
        """
        if ctx:
            await ctx.info(f"Searching for {query!r}", {"db": str(ctx.lifespan_context.get("db"))})
        q = query.lower()
        results = [i for i in ITEMS if q in i["name"].lower()][:limit]
        # Report progress while working
        if ctx:
            for i, item in enumerate(results, 1):
                await ctx.report_progress(i, len(results), f"Processing {item['name']}")
        return results

    @mcp_tool(
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True),
        meta={"version": "2", "category": "write"},
    )
    async def add_item(self, name: str, price: float) -> dict:
        """Add a new item to the shop.

        Args:
            name: Display name for the new item.
            price: Price in USD.
        """
        item = {"id": len(ITEMS) + 1, "name": name, "price": price}
        ITEMS.append(item)
        return item

    @mcp_tool(structured_output=True)    # auto-wraps primitives in {"result": ...}
    async def item_count(self) -> int:
        """Return total item count."""
        return len(ITEMS)

    # ------------------------------------------------------------------
    # Resources
    # ------------------------------------------------------------------

    @mcp_resource(
        "/items/{item_id}",
        mime_type="application/json",
        title="Shop Item",
        annotations=ResourceAnnotations(audience=["user", "assistant"]),
    )
    async def get_item_resource(self, item_id: str) -> str:
        """Return an item as a JSON resource.

        Args:
            item_id: The item identifier (always a string from the URI).
        """
        import json
        item = next((i for i in ITEMS if i["id"] == int(item_id)), None)
        if item is None:
            return json.dumps({"error": f"Item {item_id} not found"})
        return json.dumps(item)

    # RFC 6570 multi-segment and query-parameter templates
    @mcp_resource("/files/{+path}", mime_type="text/plain")
    async def get_file(self, path: str) -> str:
        """Read a file by path (multi-segment).

        Args:
            path: Full relative path e.g. docs/readme.txt
        """
        return f"Content of {path}"

    @mcp_resource("/products{?page,size}", mime_type="application/json")
    async def list_products(self, page: int = 1, size: int = 20) -> str:
        """List products with pagination (query params auto-coerced to int).

        Args:
            page: Page number (default 1).
            size: Items per page (default 20).
        """
        import json
        start = (page - 1) * size
        return json.dumps(ITEMS[start:start + size])

    # ------------------------------------------------------------------
    # Prompts
    # ------------------------------------------------------------------

    @mcp_prompt(title="Price Analysis")
    async def price_analysis_prompt(self, category: str = "all") -> str:
        """Generate a price analysis prompt.

        Args:
            category: Product category to focus on (default "all").
        """
        avg = sum(i["price"] for i in ITEMS) / len(ITEMS) if ITEMS else 0
        return (
            f"Analyse the pricing of our {category} products. "
            f"We have {len(ITEMS)} items with an average price of ${avg:.2f}. "
            "Suggest pricing adjustments to maximise revenue."
        )

    # ------------------------------------------------------------------
    # Completion — argument autocompletion for clients that support it
    # ------------------------------------------------------------------

    @mcp_completion("price_analysis_prompt", "category")
    async def complete_category(self, partial: str) -> list[str]:
        categories = ["all", "electronics", "furniture", "clothing"]
        return [c for c in categories if c.startswith(partial.lower())]


# Wire into a Lauren @module and create the ASGI app
@module(imports=[McpServerModule.for_root(ShopServer, log_level="info")])
class AppModule:
    pass

app = LaurenFactory.create(AppModule)
```

Run with uvicorn:

```bash
pip install "lauren-mcp[ws,http]" uvicorn
uvicorn app:app --port 8000
```

## Transport endpoints

For `@mcp_server("/mcp")` with the listed `transport=` values:

| `transport=` | Endpoints |
|---|---|
| `"ws"` (default) | `ws://host/mcp/ws` |
| `"sse"` | `POST http://host/mcp/` + `GET http://host/mcp/sse` |
| `"streamable"` | `POST http://host/mcp/` (+ `GET`/`DELETE` for legacy sessions) |
| `"both"` | WebSocket + legacy HTTP+SSE |
| `"all"` | WebSocket + Streamable HTTP |

Note: legacy SSE and Streamable HTTP share `POST /`, so `"both"` (WS + SSE)
and `"all"` (WS + Streamable) are the valid combinations; you cannot mount
both SSE and Streamable on the same path.

On Streamable HTTP, a `2026-07-28` peer is served **sessionlessly**: no
`Mcp-Session-Id` is minted or required, and `GET`/`DELETE` answer `405`
(`Allow: POST`) because the GET push channel was replaced by
`subscriptions/listen`. Legacy revisions keep the sessioned behaviour.

## `McpServerModule.for_root()` parameters

```python
McpServerModule.for_root(
    server_cls,
    *,
    transport="ws",
    server_info=None,        # Implementation(name=..., version="1.0.0")
    capabilities=None,       # auto-inferred when None
    providers=None,          # extra Lauren DI providers
    imports=None,            # extra Lauren @module imports
    exports=None,
    log_level="debug",       # min level for ctx.log() → client
    mounts=None,             # [(OtherServerCls, "prefix_"), ...]
    proxies=None,            # [(McpClientProtocol, "prefix_"), ...]
    instrument_otel=None,    # auto-detect OpenTelemetry if installed
    otel_semconv=None,       # "legacy" | "dual" | "stable"
    transport_security="auto",   # "auto" | "warn" | TransportSecuritySettings | False
    protocol_eras=None,      # frozenset of revisions to serve; None = all SUPPORTED
    instructions=None,       # usage hints in initialize + server/discover
    mrtr_codec=None,         # MrtrStateCodec signing requestState
    oauth_settings=None,     # OAuthSettings for Streamable HTTP
    stateless_http=False,    # serve legacy Streamable HTTP peers without sessions
    event_store=None,        # EventStore for legacy GET Last-Event-ID replay
    listen=None,             # ListenConfig for subscriptions/listen
    toolset_digest_path=None,    # extra GET route serving the toolset digest
    host_profile=None,       # "zed", "vscode", ... (subtracts capabilities)
    presentation_policy=None,    # PresentationPolicy (also read from the class)
)
```

`presentation_policy=` may also be declared as a class attribute on the server
(``presentation_policy = PresentationPolicy(...)``); the explicit kwarg wins.

## `@mcp_lifespan()`

Decorate one async generator method. The dict it yields becomes
`McpToolContext.lifespan_context` for every tool call. Code after
the `yield` (typically in a `finally`) runs at server shutdown.

```python
@mcp_lifespan()
async def lifespan(self):
    session = await make_db_session()
    try:
        yield {"db": session}
    finally:
        await session.close()
```

## Rich schema types in tool signatures

All of the following work as `@mcp_tool` parameter types — `SchemaBuilder`
handles them automatically:

```python
from __future__ import annotations
from dataclasses import dataclass
from typing import Annotated, Literal, TypedDict
from pydantic import BaseModel, Field

class Address(BaseModel):
    street: str
    city: str

@dataclass
class Point:
    x: float
    y: float

class Config(TypedDict):
    debug: bool
    retries: int

@mcp_tool()
async def complex_types(
    self,
    address: Address,          # Pydantic model → nested object schema
    point: Point,              # dataclass → object schema
    config: Config,            # TypedDict → object schema
    mode: Literal["fast", "slow"],  # Literal → enum
    count: Annotated[int, Field(description="Must be positive", ge=1)] = 5,
) -> str: ...
```

## Structured output

Two ways to declare a structured output schema:

```python
# 1. Explicit output_schema= (wins over auto-detection)
@mcp_tool(output_schema=SearchResult)   # Pydantic, dataclass, TypedDict, or dict
async def search(self, query: str) -> list[dict]: ...

# 2. Auto-detection from return annotation (structured types only)
@mcp_tool()
async def get_item(self, item_id: int) -> SearchResult: ...  # auto-detected

# 3. Force-wrap primitives
@mcp_tool(structured_output=True)
async def count(self) -> int: ...   # → {"result": <integer>}

# Return ToolOutput explicitly for full control
from lauren_mcp import ToolOutput
@mcp_tool(output_schema=SearchResult)
async def search_v2(self, query: str) -> ToolOutput:
    results = [SearchResult(id=1, name="Widget", price=9.99, score=0.9)]
    return ToolOutput(
        content=[{"type": "text", "text": "Found 1 item"}],
        structured_content=results[0].model_dump(),
    )
```

## Binary / blob resources

```python
from lauren_mcp import BlobResource, ResourceResult

@mcp_resource("/images/{name}", mime_type="image/png")
async def get_image(self, name: str) -> bytes:
    """Return raw bytes → transmitted as a blob resource."""
    return Path(f"images/{name}").read_bytes()

# Or return a ResourceResult for multi-item responses
@mcp_resource("/archive/{name}")
async def get_archive(self, name: str) -> ResourceResult:
    return ResourceResult(contents=[
        BlobResource(uri=f"/archive/{name}", blob="<base64>", mimeType="application/zip"),
    ])
```

## Per-Tool Decorators

Apply Lauren cross-cutting decorators **inside** (below) `@mcp_tool()` to gate
or wrap individual tools.  `@mcp_tool()` must be the outermost decorator so it
can read the attributes set by Lauren:

```python
from lauren import injectable, set_metadata, use_guards
from lauren_mcp import McpExecutionContext, mcp_server, mcp_tool

@injectable()
class RoleGuard:
    async def can_activate(self, ctx: McpExecutionContext) -> bool:
        return ctx.get_metadata("required_role") == "admin"

@mcp_server("/mcp")
class MyServer:
    @set_metadata("required_role", "admin")
    @use_guards(RoleGuard)
    @mcp_tool()
    async def admin_tool(self) -> dict:
        # ctx.get_metadata("required_role") == "admin" inside the guard
        return {"secret": "data"}
```

> **Ordering rule**: `@mcp_tool()` outermost, Lauren decorators inside.
> Python applies decorators bottom-up; `@mcp_tool()` reads Lauren's attributes
> from the raw function, so Lauren must run first.

The four supported per-tool decorators and their behaviour:

| Decorator | Runs | Effect on rejection |
|---|---|---|
| `@use_guards(GuardCls)` | before method call | `INTERNAL_ERROR` with `data.type="FORBIDDEN"` |
| `@use_interceptors(InterceptorCls)` | wraps method call | can modify result dict |
| `@use_exception_handlers(HandlerCls)` | catches method exceptions | returns `isError: True` result |
| `@set_metadata(key, value)` | at decoration time | merges into `ctx.metadata`; method wins |

Guard/interceptor/handler classes are auto-registered as DI providers — no
`providers=[]` needed.  See the `mcp-per-tool-decorators` skill for the full
reference.

---

## Server composition — `mounts=` and `proxies=`

Expose another `@mcp_server`'s catalog (tools/resources/prompts) through
the primary server with a name prefix:

```python
@mcp_server("/mcp")
class InventoryServer:
    @mcp_tool()
    async def check_stock(self, sku: str) -> int: ...

@module(imports=[
    McpServerModule.for_root(
        ShopServer,
        mounts=[(InventoryServer, "inv_")],            # in-process
        proxies=[(McpServer.streamable_http("http://analytics:8080/mcp"), "stats_")],  # remote
    )
])
class AppModule: pass
```

Colliding names after prefixing raise `McpToolNameCollision` at startup (not at
`for_root()` time). A proxied tool that returns a remote `input_required`
envelope has it forwarded unchanged — see the `mcp-composition` skill.

---

## Protocol eras — serving modern (`2026-07-28`) peers

2.0.0 classifies each request into an era: **legacy** (`2024-11-05` ..
`2025-11-25`, `initialize` handshake, sessions) or **modern** (`2026-07-28`,
per-request `_meta` envelope, no `initialize`, no session). By default the
server serves every revision in `SUPPORTED`, i.e. both eras. Narrow it with
`protocol_eras=`; an empty set or a revision outside `SUPPORTED` raises
`ValueError` at `for_root()` time:

```python
from lauren_mcp import McpServerModule

# Serve only the legacy era: modern peers get no modern methods.
McpServerModule.for_root(Server, transport="streamable",
                         protocol_eras=frozenset({"2025-11-25"}))

# Serve both explicitly.
McpServerModule.for_root(Server, transport="streamable",
                         protocol_eras=frozenset({"2025-11-25", "2026-07-28"}))
```

What changes for a modern peer, automatically:
- `initialize`, `ping` and `logging/setLevel` are **removed** (`-32601`); the
  peer learns the server through `server/discover`.
- Every successful result carries `resultType: "complete"`; the four list
  results also carry `ttlMs` / `cacheScope` from `@mcp_server(cache=...)`.
- A modern Streamable HTTP request is sessionless and `GET`/`DELETE` answer `405`.
- `subscriptions/listen` becomes available (see below) on Streamable HTTP, and
  `server/discover` advertises it as
  `capabilities.subscriptions = {"listen": true}`.

A legacy peer's bytes are unchanged.

## `@mcp_tool(task=True)` — the tasks extension

A tool that takes minutes need not hold one request open. `task=True` declares
that the tool **may** run as a task; one is created only when the caller asks:
it sends `params.task` (`TaskMetadata`, `{"ttl": 60000}`) and negotiated task
support for `tools/call` in `capabilities.tasks`. The `tools/call` then returns
a handle immediately and the work runs off the request path:

```python
from lauren_mcp import mcp_tool

@mcp_tool(task=True)
async def reindex(self, path: str) -> str:
    """Re-index a repository; returns a task handle to a task-capable peer."""
    ...
```

The response is `{"task": {"taskId": "task-…", "status": "working", "ttl": 60000}}`.
A `2025-11-25` peer declares `capabilities.tasks` at `initialize`:

```json
{"protocolVersion": "2025-11-25",
 "capabilities": {"tasks": {"list": {}, "cancel": {},
                            "requests": {"tools": {"call": {}}}}},
 "clientInfo": {"name": "my-client", "version": "1"}}
```

and puts `"task": {"ttl": 60000}` in the `tools/call` params. The server
advertises the same object in `initialize`/`server/discover` when a task-aware
tool exists. The 2026 spelling — `clientCapabilities.extensions:
{"io.modelcontextprotocol/tasks": {}}` in the per-request `_meta` — is still
honoured, but `params.task` is what creates the task either way.

A request without `params.task` blocks and returns its normal result, and so
does one whose `tasks.requests` omits `tools`. `tools/list` advertises the
declaration as `"execution": {"taskSupport": "optional"}`; a plain tool omits
`execution` (the spec default is `"forbidden"`). A tool that can only answer
through a task uses `@mcp_tool(task_required=True)` (implies `task=True`,
advertises `"required"`, and refuses a non-task peer with `-32021`). Two
caveats worth knowing:

- The **gate** is ordered: the current request's capabilities first, then the
  connection's (`initialize` at stdio/SSE/WS, the session on Streamable HTTP).
  Between the two task spellings it reads `capabilities.tasks.requests[type]`
  → `capabilities.tasks` → the extension map, so an undeclared request type is
  declined even when `tasks` itself is present.
- The four **methods** are routable when the same negotiated view declares the
  extension, so a purely legacy `capabilities.tasks` client can call them. A
  caller that declared neither gets `-32601` with
  `data.extension == "io.modelcontextprotocol/tasks"` and `data.notSupported`.

| Method | params | result |
|---|---|---|
| `tasks/get` | `{"taskId": ...}` | the record: `taskId`, `status`, `revision`, `tool`, `createdAt`, `lastUpdatedAt`, `ttl`, plus `result`/`statusMessage` |
| `tasks/list` | `{}` | `{"tasks": [...]}`, newest first |
| `tasks/cancel` | `{"taskId": ...}` | the record, now `cancelled` (idempotent on a terminal task) |
| `tasks/result` | `{"taskId": ...}` | the original request's result, unwrapped |

`status` is one of `working`, `input_required`, `completed`, `failed`,
`cancelled`, `expired`. A raised exception is recorded as `failed` with
`statusMessage`, so a poller never hangs.

Durability is honest: `InMemoryTaskStore` survives a transport drop and a client
restart **within this process's lifetime**, not a process restart. Inject a
different `TaskStore` for more. A peer that did **not** negotiate the extension
gets the normal blocking result, byte-identical to a tool without `task=True`.
`for_root()` advertises `capabilities.tasks` and the extension map in
`ServerCapabilities` only when some tool has `task=True`.

## Presentation budget — `summarise=`, `max_tokens=`, `verbatim=`

A host that defers tool definitions keeps names and short summaries in context
and searches the rest; a host that loads everything needs the full record. The
same server serves both from what the decorators already carry.

```python
from lauren_mcp import PresentationPolicy, mcp_server, mcp_tool

@mcp_server("/mcp", transport="streamable")
class Server:
    presentation_policy = PresentationPolicy(mode="compact")  # or pass to for_root

    @mcp_tool(summarise="Search documents by text.", max_tokens=120)
    async def search(self, q: str) -> str:
        """Full description. Shown in full mode; the summary replaces it in compact."""
        ...

    @mcp_tool(verbatim=True)
    async def render_widget(self) -> dict:
        """A payload that must arrive whole (no summary, cap, or output clamp)."""
        ...
```

- `mode="compact"` emits `name`, `title`, the summary (`summarise=` or the
  first sentence of the docstring), `tags`, `annotations` and the validation
  subset of `inputSchema`; it drops `outputSchema` and per-parameter
  descriptions. `mode="full"` (the default) caps each description at
  `description_max_tokens` (800 default); `max_tokens=` overrides per tool.
- `verbatim=True` is absolute.
- Mode selection: a `tools/list` request `_meta["lauren-mcp/presentation"]` hint,
  then the policy, then `LAUREN_MCP_PRESENTATION`.
- **Full mode with default hints is byte-identical to the pre-policy record** —
  no added key a strict host could reject.
- `tools/list` also reports `_meta["lauren-mcp/toolset"]` (`digest`, `count`,
  `bytes`, `estTokens`, `mode`, `policy`). When a `PresentationPolicy` is
  configured, a `tools/call` result over `output_max_tokens` (20 000 default)
  is cut at a text boundary with a visible marker and reported in
  `_meta["lauren-mcp/truncated"]`; binary blocks are never cut. Raise the budget
  with `PresentationPolicy(output_max_tokens=...)`. Note that `max_tokens=` on a
  tool caps its *description* in full mode only; it does not affect the output
  clamp. Without a policy, no output clamp is applied at all.

## Host profiles — `host_profile=` and `lmcp hosts`

`for_root(host_profile="zed")` subtracts capabilities the host does not
implement before they are advertised. A profile can only *subtract*; with no
profile the capabilities are exactly what they always were.

```python
from lauren_mcp import McpServerModule

McpServerModule.for_root(
    Server,
    transport="streamable",
    host_profile="zed",   # Zed has no per-resource subscriptions
)
```

Known ids: `chatgpt`, `claude-code`, `claude-desktop`, `cline`, `continue`,
`cursor`, `devin`, `gemini-cli`, `vscode`, `zed`. An unknown id raises `KeyError`
at `for_root()` time (the profile is consulted when `capabilities=` is `None`,
which is the default). `devin` and `chatgpt` are recorded as unsupported
upstream, so resources/prompts/subscribe are not advertised for them.

Inspect the registry (requires the `[cli]` extra):

```bash
lmcp hosts           # one row per host: config path, key, transports, capabilities
lmcp hosts --json    # the full HostProfile records
```

```python
from lauren_mcp._hosts import capabilities_for
capabilities_for("zed")   # (resources=True, prompts=True, subscribe=False)
capabilities_for(None)    # (True, True, True)
```

## `subscriptions/listen` — modern live change notifications

`2026-07-28` replaced both legacy push channels (the Streamable HTTP `GET`
stream and `resources/subscribe`) with one streamed request. It is **modern-era
only** and **Streamable HTTP only** (`transport="streamable"` or `"all"`); a
legacy peer gets `-32601`, and so does any transport with no streaming response
(stdio, WebSocket, legacy HTTP+SSE).

The client POSTs to the MCP endpoint with `Accept: text/event-stream`:

```http
POST /mcp/ HTTP/1.1
Content-Type: application/json
Accept: text/event-stream
Mcp-Protocol-Version: 2026-07-28

{"jsonrpc":"2.0","id":7,"method":"subscriptions/listen",
 "params":{"notifications":{"toolsListChanged":true,
                            "resourceSubscriptions":["mem://notes/1"]},
           "snapshot":false,
           "coalesceMs":0}}
```

`params.notifications` fields are all optional: `toolsListChanged`,
`promptsListChanged`, `resourcesListChanged`, `resourceSubscriptions` (list of
URIs). The response is a `text/event-stream` that stays open:

1. first frame — `notifications/subscriptions/acknowledged`, whose
   `params.notifications` is the subset the server honours (nothing is sent
   before it). For `2026-07-28` the request must name the revision in `_meta` or
   in `Mcp-Protocol-Version`; the header alone is enough. A request without
   `Accept: text/event-stream` gets `406`; more open streams than
   `ListenConfig.max_streams` gets `503` + `Retry-After`.
2. then one `message` event per change, e.g.
   `notifications/resources/updated`, `notifications/tools/list_changed`. Each
   carries `params._meta["io.modelcontextprotocol/subscriptionId"]` (the
   listen request id) and a per-stream `seq` (and `dropped` after a gap).
3. optionally `snapshot` (default `true`) — after the ack, one synthetic change
   per honoured key so a reconnect can re-read everything.
4. `event: end` with `{"reason": ...}` when the server ends the stream
   (`server_shutdown`, `idle_timeout`, `overflow`, `token_expired`); a
   server-initiated graceful end also sends a `resultType: "complete"` result.

There is deliberately no SSE `id:` and no `Last-Event-ID` replay. Frames are
hints ("re-read this key"), not deltas; per-stream delivery is in publish order.
Bounds come from `ListenConfig`, passed as `listen=`:

```python
from lauren_mcp import ListenConfig, McpServerModule

McpServerModule.for_root(
    Server,
    transport="streamable",
    listen=ListenConfig(
        queue_frames=256,       # buffered frames per stream
        queue_bytes=1_048_576,  # hard byte ceiling per stream
        drop_policy="drop_oldest",  # or "close" (ends the stream on overflow)
        max_subscriptions=64,   # resource URIs per stream
        max_streams=1024,       # open streams per process (further POSTs get 503)
        coalesce_ms=0,          # merge window for repeated frames of one key
        idle_timeout_s=300.0,   # end a silent stream (0 disables)
        snapshot=True,          # default for the request parameter
        keep_alive_s=15.0,      # SSE comment heartbeat (None disables)
    ),
)
```

`for_root()` wires one `SubscriptionHub`: `notify_updated()` on a resource
reaches legacy `resources/subscribe` subscribers *and* every listen stream that
asked for that URI, so the two notification paths cannot diverge. State is per
process, like the other server singletons.

## Key points

- `@mcp_tool()` — every async method becomes a callable tool. Type annotations
  generate the JSON Schema. Use Google-style `Args:` docstrings for per-parameter
  descriptions. Parameters without defaults are **required**.
- `McpToolContext` is excluded from the tool's JSON Schema. Declare it as
  `ctx: McpToolContext` (any name) in any position.
- `@mcp_resource(uri_template)` — URI template variables are extracted and
  passed as **strings** unless the method has an explicit type annotation, in
  which case they are coerced (e.g. `item_id: int` receives an `int`). A URI with a
  `{placeholder}` is advertised by `resources/templates/list` (as `uriTemplate`,
  unrendered), not by `resources/list`; `resources/read` still accepts a rendered URI
  such as `/items/7`.
- `@mcp_prompt()` — returns `str` (single user message) or `list[dict]`
  (multi-turn messages).
- Call `TestClient(app)` after `LaurenFactory.create(app)` to trigger
  `@post_construct` hooks that register handlers before tests run.
- `Protocol versions`: `SUPPORTED = {"2024-11-05", "2025-03-26", "2025-06-18",
  "2025-11-25", "2026-07-28"}`. `LATEST = "2025-11-25"` is still the client's
  default, because the modern era is served but not the default; `2026-07-28`
  is the one modern revision and is fully classifiable/served server-side.
- Modern-only surfaces (`server/discover`, `subscriptions/listen`, task
  methods) answer `-32601` to a legacy peer, by design.

## Testing

```python
import asyncio, json
from lauren import LaurenFactory, module
from lauren.testing import TestClient, WsTestClient
from lauren_mcp import McpServerModule

@module(imports=[McpServerModule.for_root(ShopServer)])
class AppModule: pass

app = LaurenFactory.create(AppModule)
TestClient(app)   # REQUIRED: triggers @post_construct

async def test_search():
    async with WsTestClient(app).connect("/mcp/ws") as ws:
        await ws.send_json({"jsonrpc":"2.0","id":1,"method":"initialize",
                            "params":{"protocolVersion":"2025-03-26","capabilities":{},
                                      "clientInfo":{"name":"t","version":"1"}}})
        await asyncio.wait_for(ws.receive_json(), timeout=3.0)
        await ws.send_json({"jsonrpc":"2.0","method":"notifications/initialized"})
        await ws.send_json({"jsonrpc":"2.0","id":2,"method":"tools/call",
                            "params":{"name":"search","arguments":{"query":"widget"}}})
        resp = await asyncio.wait_for(ws.receive_json(), timeout=3.0)
        items = json.loads(resp["result"]["content"][0]["text"])
        assert len(items) > 0
```
