---
skill: mcp-composition
version: 2.0.0
tags: [mcp, composition, mount, proxy, openapi, input_required, mrtr, McpToolNameCollision, lauren-mcp]
summary: Combine multiple MCP servers via in-process mounting, remote proxying and OpenAPI import, including unchanged forwarding of a proxied tool's input_required envelope.
---

# Skill: MCP Server Composition

## When to use this skill

Use this skill when you need to:
- Expose another `@mcp_server` class's tools/resources/prompts through a primary server
- Forward calls to a remote MCP server with local name prefixing
- Convert an OpenAPI 3.x spec into a set of `@mcp_tool` methods
- Understand `McpToolNameCollision` and how to avoid it
- Forward a remote multi round-trip (`input_required`) request without corrupting it

## Overview

`McpServerModule.for_root()` accepts two composition parameters:

- `mounts=[(OtherServerCls, "prefix_"), ...]` — in-process: expose another
  `@mcp_server` class's catalog entries with a name prefix applied
- `proxies=[(client, "prefix_"), ...]` — remote: connect a
  `McpClientProtocol`, fetch its tool catalog, and re-expose the tools locally

Both can be combined in a single `for_root()` call.

---

## `mounts=` — in-process server mounting

The mounted class's tools, resources, and prompts are registered in the
primary server's catalog with the given prefix prepended to every name.
Calls are dispatched to the DI-resolved instance of the mounted class.

```python
from __future__ import annotations
from lauren import LaurenFactory, module
from lauren_mcp import McpServerModule, mcp_server, mcp_tool

@mcp_server("/inventory")
class InventoryServer:
    @mcp_tool()
    async def check_stock(self, sku: str) -> int:
        """Check stock level for a SKU.

        Args:
            sku: Product SKU code.
        """
        return 42

    @mcp_tool()
    async def reserve(self, sku: str, qty: int) -> bool:
        """Reserve stock."""
        return True


@mcp_server("/mcp", transport="streamable")
class GatewayServer:
    @mcp_tool()
    async def ping(self) -> str:
        return "pong"


@module(imports=[
    McpServerModule.for_root(
        GatewayServer,
        transport="streamable",
        mounts=[
            (InventoryServer, "inv_"),   # exposes inv_check_stock, inv_reserve
        ],
    )
])
class AppModule:
    pass

app = LaurenFactory.create(AppModule)
```

Clients connecting to the gateway see: `ping`, `inv_check_stock`, `inv_reserve`.

**How it works internally:**
`make_mount_binder(mounted_cls, prefix)` returns an `@injectable(Singleton)`
that, at startup, clones each tool/resource/prompt meta with the prefix
applied, binds the meta to the DI-resolved instance of `mounted_cls`, and
calls `catalog.register_tool(meta, on_conflict="error")`.

---

## `proxies=` — remote server proxying

Connect a `McpClientProtocol` at startup, fetch its tool catalog, and
register each tool locally under `{prefix}{name}`. Calls are forwarded over
the client. The connection is closed at shutdown.

```python
from lauren_mcp import McpServer, McpServerModule, mcp_server, mcp_tool

@mcp_server("/mcp", transport="streamable")
class AggregatorServer:
    @mcp_tool()
    async def local_ping(self) -> str:
        return "local pong"


@module(imports=[
    McpServerModule.for_root(
        AggregatorServer,
        transport="streamable",
        proxies=[
            (McpServer.streamable_http("https://search.internal/mcp"), "search_"),
            (McpServer.streamable_http("https://analytics.internal/mcp"), "stats_"),
        ],
    )
])
class AppModule:
    pass
```

Clients see: `local_ping`, `search_<tool>`, `stats_<tool>`.

**How it works internally:**
`make_proxy_binder(client, prefix)` returns an `@injectable(Singleton)` that,
at startup, calls `client.connect()`, fetches `list_tools()`, and creates a
`McpToolMeta` for each remote tool bound to a `_RemoteToolTarget` adapter
that forwards `call_tool()` over the client.

**`input_required` is forwarded unchanged.** A remote server may answer a
proxied `tools/call` with a multi round-trip result:

```json
{"resultType": "input_required",
 "inputRequests": {"who": {"method": "elicitation/create", "params": {...}}},
 "requestState": "<signed opaque token>"}
```

`_RemoteToolTarget.call()` detects `resultType == "input_required"` and returns
the dict **untouched** — it is not reshaped into a `ToolOutput`, which would
silently drop `resultType` and `requestState`. `_coerce_tool_result()` in
`_handlers.py` has the matching short-circuit, so the envelope reaches the
proxy's caller intact instead of being reported as a tool error.

The proxy cannot answer the questions on the caller's behalf, so the tool's
method must simply return the envelope. Note the round trip does **not** resume
transparently through the proxy: `_RemoteToolTarget.call()` calls
`client.call_tool(self._remote_name, kwargs)` with only the JSON arguments, so
the outer `requestState` / `inputResponses` are not forwarded and the remote
asks again (with a fresh token). A client-side loop such as
`call_tool_with_mrtr(client, "search_x", args, on_input=...)` is what echoes
`requestState` and sends `inputResponses` verbatim — that is the client's
protocol behaviour, not something the proxy adds.

---

## Combining mounts and proxies

```python
McpServerModule.for_root(
    GatewayServer,
    mounts=[
        (InventoryServer, "inv_"),
        (BillingServer, "bill_"),
    ],
    proxies=[
        (McpServer.streamable_http("https://search.internal/mcp"), "search_"),
        (McpServer.ws("ws://legacy.internal/mcp/ws"), "legacy_"),
    ],
)
```

All sources are merged into the same `McpCatalogManager`. Name collisions
across any combination of sources raise `McpToolNameCollision` at startup.

---

## `McpToolNameCollision`

Raised at **startup**, when the DI container runs the binder's
`@post_construct` — not by `for_root()` itself, which only assembles the
module. Two composition sources that produce the same prefixed tool name
collide. Fix it by choosing non-overlapping prefixes.

```python
from lauren import LaurenFactory, module
from lauren_mcp import McpServerModule, McpToolNameCollision

try:
    @module(imports=[McpServerModule.for_root(
        GatewayServer,
        mounts=[(InventoryServer, "svc_"), (BillingServer, "svc_")],
    )])
    class AppModule:
        pass

    app = LaurenFactory.create(AppModule)   # ← the collision surfaces here
except McpToolNameCollision as exc:
    print(f"Name conflict: {exc}")
    # "Tool 'status' is already registered; use a different mount prefix ..."
    # Fix: use distinct prefixes like "inv_" and "bill_"
```

The binder registers with `catalog.register_tool(meta, on_conflict="error")`,
which raises this exception. A duplicate that reaches the catalogue any other
way can only replace, so keep composition sources disjoint by prefix.

---

## `make_mount_binder` / `make_proxy_binder` — DI-native setup

`for_root(mounts=..., proxies=...)` is the normal path; it builds these binders
for you. Call them directly only when you need fine-grained control over the DI
graph — and register the mounted class **and** its binder in the *same* module
that sees `McpCatalogManager` (i.e. pass them through `for_root(providers=...)`,
not a separate `@module`):

```python
from lauren_mcp import McpServerModule
from lauren_mcp.server._composition import make_mount_binder, make_proxy_binder

mount_binder = make_mount_binder(InventoryServer, "inv_")
proxy_binder = make_proxy_binder(
    McpServer.streamable_http("https://search.internal/mcp"),
    "search_",
)

McpServerModule.for_root(
    GatewayServer,
    transport="streamable",
    providers=[InventoryServer, mount_binder, proxy_binder],
)
```

A separate `@module(providers=[...])` does **not** work: the binder injects
`McpCatalogManager`, and a module that neither declares nor imports it raises
`MissingProviderError` at startup.

`make_mount_binder(cls, prefix)` requires `cls` to be decorated with
`@mcp_server`, or raises `TypeError`. The proxied client is connected and its
catalogue fetched at `@post_construct`; the connection is closed (and the
proxied names unregistered) at `@pre_destruct`.

---

## `build_openapi_server_class` — OpenAPI import

Convert an OpenAPI 3.x spec into an `@mcp_server` class whose tools call the
backing REST API. Intended for prototyping; hand-written tool descriptions
perform better with LLMs.

```python
import httpx
from lauren_mcp import build_openapi_server_class, McpServerModule, RouteEntry

http_client = httpx.AsyncClient(base_url="https://api.example.com")

ServerCls = build_openapi_server_class(
    "openapi.json",             # path, or a parsed dict
    http_client=http_client,
    base_url="",                # base_url already in client
    server_path="/mcp",
    route_map=[
        # Exclude health-check endpoint
        RouteEntry(pattern=r"/health", expose_as="exclude"),
        # Override name for a specific operation
        RouteEntry(pattern=r"/v2/search", method="GET",
                   name_override="search_v2",
                   description_override="Search with v2 syntax"),
    ],
    class_name="ExampleApiServer",
)

@module(imports=[McpServerModule.for_root(ServerCls)])
class AppModule:
    pass
```

**`RouteEntry` fields:**

```python
@dataclass
class RouteEntry:
    pattern: str               # regex matched against the path
    method: str | None = None  # "GET", "POST", ... or None for all methods
    expose_as: Literal["tool", "exclude"] = "tool"
    name_override: str | None = None
    description_override: str | None = None
```

The first matching rule wins. Operations with no matching entry default to
being exposed as tools.

**Tool names:** derived from `operationId` if present; otherwise
`{method}_{path}` with non-alphanumeric characters replaced by `_`.

**`from_lauren()` pattern** — import from a running Lauren app's own OpenAPI spec:

```python
import httpx
from lauren_mcp import build_openapi_server_class

# The Lauren app exposes /openapi.json automatically
async def build_from_lauren(app_url: str) -> type:
    async with httpx.AsyncClient(base_url=app_url) as hc:
        resp = await hc.get("/openapi.json")
        spec = resp.json()
    return build_openapi_server_class(spec, http_client=httpx.AsyncClient(base_url=app_url))
```

---

## Quick reference

| Approach | Latency | Shared DI | Use when |
|---|---|---|---|
| `mounts=` | ~0 (in-process) | Yes | Both servers in the same Lauren app |
| `proxies=` | network round-trip | No | Remote server; stable tool catalog |
| `build_openapi_server_class` | network round-trip | No | Wrapping a REST API |

## Interactions with 2.0 features

- **Tasks.** A **mounted** tool keeps its full meta (only the name is
  replaced), so `task=True` on the mounted class still makes it task-capable.
  A **proxied** tool is synthesised from the remote `ToolSchema`, which carries
  no task flag, so a proxy never returns a task handle; if the remote itself
  returns an `input_required` envelope it is passed through as above (it is not
  turned into a task). In both cases a task handle appears only when the
  *local* peer declared `capabilities.tasks` (or the 2026 extension) **and**
  sent `params.task` on the call.
- **Presentation.** The prefix is applied to the registered name; a proxied
  tool has no local `summarise=` / `max_tokens=` hint, so it uses the server's
  `PresentationPolicy` defaults. Mounted tools keep the hint they were declared
  with (`_prefixed_metas` clones the meta with `dataclasses.replace`, changing
  only the name).
- **Host profiles.** `for_root(host_profile=...)` only subtracts *server*
  capabilities; it does not filter individual mounted or proxied tools.
- **Collisions are checked at startup**, in the binder's `@post_construct`, so a
  name clash fails `LaurenFactory.create(app)` / the first `TestClient(app)`.
