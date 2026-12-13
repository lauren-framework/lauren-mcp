# Server API Reference

---

## `mcp_server`

```python
def mcp_server(
    path: str,
    *,
    transport: str = "ws",
    cache: CachePolicy | Mapping[str, CachePolicy] | None = None,
) -> Callable[[type], type]:
```

Class decorator that registers a class as an MCP server endpoint.  Applies
`@injectable(scope=Scope.SINGLETON)` from Lauren so the class participates in
constructor injection.

**Parameters**

| Name | Type | Default | Description |
|---|---|---|---|
| `path` | `str` | required | URL path prefix (e.g. `"/mcp"`) |
| `transport` | `str` | `"ws"` | `"ws"` \| `"sse"` \| `"streamable"` \| `"both"` \| `"all"` |
| `cache` | `CachePolicy` or `{method: CachePolicy}` | `None` | Freshness advertised on cacheable results (the four list methods and `resources/read`) to `2026-07-28` peers (see [Result envelope](#modern-era-result-envelope-and-list-caching)) |

**Transport values**

| Value | Mounts |
|---|---|
| `"ws"` | WebSocket at `{path}/ws` |
| `"sse"` | Legacy HTTP+SSE at `{path}` (MCP 2024-11-05) |
| `"streamable"` | Streamable HTTP at `{path}` (MCP 2025-03-26) |
| `"both"` | WebSocket + legacy HTTP+SSE |
| `"all"` | WebSocket + Streamable HTTP |

The transport value on `@mcp_server` is the default; `McpServerModule.for_root(transport=...)` overrides it.

**Example**

```python
from lauren_mcp import mcp_server, mcp_tool

@mcp_server("/mcp")
class MyService:
    @mcp_tool()
    async def ping(self) -> str:
        """Return pong."""
        return "pong"
```

---

## `McpToolContext` capability methods

`ElicitParams` and `ElicitResult` are the typed request and result models for
elicitation. `ElicitParams.to_dict()` serializes the MCP wire field names.

`ctx.list_roots() -> list[Root]` requests the current roots from a peer that
advertised the `roots` capability. It raises `McpRootsNotAvailable` when the
peer or transport does not support the request. Returned roots are untrusted
context and never grant filesystem authorization.

`ctx.log(level: LogLevel, message: str, data: dict[str, Any] | None = None)`
emits an MCP `notifications/message` notification and a Python log record.
`LogLevel` is the eight-value MCP severity literal: `debug`, `info`,
`notice`, `warning`, `error`, `critical`, `alert`, or `emergency`.

`ctx.elicit(message, response_type=None, *, policy=None, validator=None,
timeout=None)` supports application policy checks, JSON Schema response
validation, custom value validation and an optional RPC timeout.

`ctx.sample(messages, *, policy=None, response_policy=None, observer=None,
timeout=None, ...)` supports an application policy over typed
`CreateMessageParams`, response validation over `CreateMessageResult`,
content-redacted `SamplingEvent` lifecycle callbacks and an RPC timeout.
`ElicitParams` and `ElicitResult` are the typed elicitation request/result models.
Sampling remains a request to the connected MCP client, not a direct provider call.

---

## `mcp_tool`

```python
def mcp_tool(
    *,
    name: str | None = None,
    description: str | None = None,
    annotations: ToolAnnotations | None = None,
    timeout: float | None = None,
    tags: frozenset[str] | set[str] | None = None,
    meta: dict[str, Any] | None = None,
    output_schema: Any = None,
) -> Callable[[Callable], Callable]:
```

Method decorator that marks an `async def` method as an MCP tool.

JSON Schema is derived automatically from Python type annotations. Docstring
`Args:` sections (Google / Sphinx / NumPy format) supply per-parameter
descriptions. Any parameter annotated with `McpToolContext` (or
`McpToolContext | None`) is injected by the framework and excluded from the
schema.

**Parameters**

| Name | Type | Default | Description |
|---|---|---|---|
| `name` | `str \| None` | `None` | Override tool name; defaults to method name |
| `description` | `str \| None` | `None` | Override description; defaults to docstring |
| `annotations` | `ToolAnnotations \| None` | `None` | Behavioural hints transmitted to clients; not an authorization boundary |
| `timeout` | `float \| None` | `None` | Per-call deadline in seconds; exceeded calls fail with internal error |
| `tags` | `frozenset[str] \| set[str] \| None` | `None` | Categorical tags in `tools/list` |
| `meta` | `dict[str, Any] \| None` | `None` | Opaque metadata forwarded under `_meta` in `tools/list` |
| `output_schema` | `Any` | `None` | JSON Schema dict, Pydantic model, `msgspec.Struct`, dataclass, or `TypedDict` describing structured output |

**Schema generation rules**

| Python annotation | JSON Schema type |
|---|---|
| `str` | `"string"` |
| `int` | `"integer"` |
| `float` | `"number"` |
| `bool` | `"boolean"` |
| `list` / `list[X]` | `"array"` |
| `dict` | `"object"` |
| Pydantic model / dataclass / `TypedDict` | `"object"` with properties |
| `X \| None` or param with default | optional (omitted from `required`) |
| No default, not `X \| None` | required |

**Return value conventions**

| Return type | Wire encoding |
|---|---|
| `str` | Single `TextContent` block |
| `bytes` | Single `TextContent` block (base-64) |
| `dict` / `list` | JSON-serialised `TextContent` |
| `TextContent` / `ImageContent` / `EmbeddedResource` | Used as-is |
| `list[TextContent \| ...]` | Multiple content blocks |
| `ToolOutput` | Full control — separate `content` and `structured_content` |

**Example**

```python
from lauren_mcp import mcp_tool, McpToolContext, ToolAnnotations

@mcp_tool(
    name="catalogue_search",
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False),
    timeout=5.0,
)
async def search(
    self,
    query: str,
    limit: int = 10,
    ctx: McpToolContext | None = None,
) -> list[dict]:
    """Search the product catalogue.

    Args:
        query: Full-text search query.
        limit: Maximum number of results.
    """
    if ctx:
        await ctx.info(f"Searching for {query!r}")
    ...
```

---

## `mcp_resource`

```python
def mcp_resource(
    uri_template: str,
    *,
    name: str | None = None,
    description: str | None = None,
    title: str | None = None,
    mime_type: str | None = None,
    annotations: ResourceAnnotations | None = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
```

Method decorator that exposes a URI-addressable resource.

A template without variables declares a static resource URI. URI template
variables (`{item_id}`) are extracted and passed as keyword arguments after
type coercion based on the method's annotations. Supports `{+param}` /
`{param*}` multi-segment placeholders and a `{?p1,p2}` optional query-parameter
suffix. `title` and `annotations` are included in `resources/list` for a concrete URI
and in `resources/templates/list` for a templated one.

A URI with a placeholder is advertised by `resources/templates/list` as
`{"uriTemplate": ..., "name": ...}`, unrendered; it does not appear in
`resources/list`, whose `Resource.uri` must be concrete. `resources/read` accepts a
rendered URI (`/items/7`) for either.

**Parameters**

| Name | Type | Default | Description |
|---|---|---|---|
| `uri_template` | `str` | required | URI template (e.g. `"/items/{item_id}"`) |
| `name` | `str \| None` | `None` | Resource name; defaults to method name |
| `description` | `str \| None` | `None` | Description; defaults to docstring |
| `title` | `str \| None` | `None` | Human-readable display title |
| `mime_type` | `str \| None` | `None` | MIME type hint (e.g. `"application/json"`) |
| `annotations` | `ResourceAnnotations \| None` | `None` | Resource audience and priority hints |

**Return value conventions**

| Return type | Wire encoding |
|---|---|
| `str` | `ResourceContent(text=...)` |
| `bytes` | `ResourceContent(blob=base64(data))` |
| `BlobResource` | `ResourceContent(blob=..., mimeType=mime_type)` |
| `ResourceResult` | Multiple `ResourceContent` items |

**Example**

```python
from lauren_mcp import mcp_resource, ResourceAnnotations

@mcp_resource(
    "catalogue://summary",
    name="catalogue_summary",
    title="Catalogue summary",
    description="A short overview of the catalogue.",
    mime_type="text/plain",
)
async def catalogue_summary(self) -> str:
    return "42 items are available."

@mcp_resource(
    "catalogue://orders/{order_id}",
    name="get_order",
    title="Order",
    description="Return an order as JSON.",
    mime_type="application/json",
)
async def get_order(self, order_id: str) -> str:
    """Return an order as a JSON string."""
    import json
    return json.dumps({"id": int(order_id), "status": "open"})
```

`catalogue_summary` is a concrete resource: it appears in `resources/list`.
`get_order` is a template: it appears in `resources/templates/list` as
`{"uriTemplate": "catalogue://orders/{order_id}", ...}` and not in `resources/list`.

An unknown URI returns the MCP `RESOURCE_NOT_FOUND` error (`-32002`).

---

## `mcp_prompt`

```python
def mcp_prompt(
    name: str | None = None,
    *,
    description: str | None = None,
) -> Callable[[Callable], Callable]:
```

Method decorator that exposes a parameterised prompt template.

The method returns a `str` (wrapped into a single `user` message) or a
`list[dict]` of `{"role": ..., "content": {"type": "text", "text": ...}}`
dicts for multi-turn prompts.

**Parameters**

| Name | Type | Default | Description |
|---|---|---|---|
| `name` | `str \| None` | `None` | Prompt name; defaults to method name |
| `description` | `str \| None` | `None` | Description; defaults to docstring |

**Example**

```python
from lauren_mcp import mcp_prompt

@mcp_prompt(name="product_analysis")
async def product_analysis_prompt(
    self,
    category: str,
    tone: str = "professional",
) -> str:
    """Generate a product analysis prompt.

    Args:
        category: Product category to focus on.
        tone: Writing tone (default "professional").
    """
    return (
        f"Analyse the {category} product range in a {tone} tone. "
        "Include: market position, top 3 strengths, top 3 weaknesses."
    )
```

---

## `mcp_lifespan`

```python
def mcp_lifespan() -> Callable[[AsyncGeneratorMethod], AsyncGeneratorMethod]:
```

Method decorator marking an async generator as the server's lifespan hook.
No arguments, but always called: `@mcp_lifespan()`. Bare `@mcp_lifespan` raises `TypeError`.

The generator runs **once at server startup**. The dict it yields becomes
`McpToolContext.lifespan_context` for every tool call during that session.
Code after the `yield` (typically in a `finally` block) runs at server
shutdown.

Raises `TypeError` if the decorated function is not an `async def` generator.

**Example**

```python
from lauren_mcp.server import mcp_lifespan

@mcp_server("/api")
class MyServer:
    @mcp_lifespan()
    async def lifespan(self):
        db = await create_db_pool()
        try:
            yield {"db": db}
        finally:
            await db.close()

    @mcp_tool()
    async def query(self, sql: str, ctx: McpToolContext) -> list:
        db = ctx.lifespan_context["db"]
        return await db.fetch(sql)
```

---

## `McpToolContext`

```python
@dataclass(frozen=True)
class McpToolContext:
```

Per-call context object injected into `@mcp_tool` methods when a parameter is
annotated with `McpToolContext` (or `McpToolContext | None`).  The object is
frozen; `state` and `extras` are mutable bags.

**Fields**

| Field | Type | Description |
|---|---|---|
| `tool_name` | `str` | Name of the tool being called |
| `tool_use_id` | `str \| int \| None` | JSON-RPC request `id` |
| `headers` | `Headers \| None` | HTTP headers from the transport (WebSocket / SSE) |
| `execution_context` | `ExecutionContext \| None` | Lauren execution context |
| `session_id` | `str \| None` | SSE/Streamable session identifier |
| `metadata` | `dict[str, Any]` | Server-level metadata (from `@set_metadata` on the server class) |
| `state` | `dict[str, Any]` | Mutable per-call scratch space |
| `extras` | `dict[str, Any]` | Extension bag (e.g. `extras["agent_context"]` from `lauren-ai`) |
| `lifespan_context` | `dict[str, Any]` | Dict yielded by `@mcp_lifespan()` |

**Methods**

```python
def get_metadata(self, key: str, default=None) -> Any
```
Convenience accessor for `self.metadata`.

```python
async def report_progress(
    self,
    progress: float | int,
    total: float | int | None = None,
) -> None
```
Send `notifications/progress` to the client. No-op when the client sent no
`progressToken` or the transport has no notification channel.

```python
async def log(
    self,
    level: Literal["debug", "info", "warning", "error"],
    message: str,
    data: dict | None = None,
) -> None
```
Send a structured `notifications/message` log entry to the client.  Dropped
when below the server's minimum level (`log_level` in `for_root`) or when the
transport has no notification channel.

```python
async def debug(self, message: str, data: dict | None = None) -> None
async def info(self, message: str, data: dict | None = None) -> None
async def warning(self, message: str, data: dict | None = None) -> None
async def error(self, message: str, data: dict | None = None) -> None
```
Convenience wrappers for `log()` at each level.

```python
async def sample(
    self,
    messages: str | list[SamplingMessage],
    *,
    max_tokens: int = 1024,
    system_prompt: str | None = None,
    temperature: float | None = None,
    stop_sequences: list[str] | None = None,
    model_preferences: dict | None = None,
    include_context: Literal["none", "thisServer", "allServers"] = "none",
    result_type: type | None = None,
) -> CreateMessageResult | Any
```
Ask the connected MCP client to run an LLM call.  Returns
`CreateMessageResult`, or an instance of `result_type` when that is a Pydantic
model class (parsed from the reply text).

Raises `McpSamplingNotAvailable` when the client lacks the `sampling`
capability or the transport cannot deliver server-to-client requests (legacy
SSE).

```python
async def elicit(
    self,
    message: str,
    response_type: Any = None,
) -> ElicitResult
```
Ask the connected MCP client to prompt its user for input.  `response_type`
may be `None` (approval only), a scalar type (`str`, `bool`, `int`, `float`),
a `Literal[...]`, an `Enum` subclass, or a flat Pydantic model / dataclass /
`TypedDict`.

Raises `McpElicitationNotAvailable` when the client lacks the `elicitation`
capability or the transport cannot deliver server-to-client requests.

---

## `McpExecutionContext`

```python
@dataclass(frozen=True)
class McpExecutionContext:
```

Context object passed to guards and interceptors registered with method-level
`@use_guards` and `@use_interceptors` on `@mcp_tool`, `@mcp_resource`, and
`@mcp_prompt` methods.  Guards run before the tool method; interceptors wrap it.

**Fields**

| Field | Type | Description |
|---|---|---|
| `headers` | `Headers \| None` | Transport headers — WS upgrade headers, HTTP request headers, or `None` for stdio |
| `execution_context` | `ExecutionContext \| None` | Lauren execution context for SSE/Streamable transports; `None` for WS and stdio |
| `session_id` | `str \| None` | SSE/Streamable session identifier; `None` for WS and stdio |
| `metadata` | `dict[str, Any]` | Merged class- and method-level metadata from all `@set_metadata` decorators |

**Methods**

```python
def get_metadata(self, key: str, default: Any = None) -> Any
```

Convenience accessor for `self.metadata`.

**Example (guard)**

```python
from lauren import injectable
from lauren_mcp import McpExecutionContext

@injectable()
class TokenGuard:
    async def can_activate(self, ctx: McpExecutionContext) -> bool:
        if ctx.headers is None:
            return False
        return ctx.headers.get("authorization", "").startswith("Bearer ")
```

---

## `McpForbiddenError`

```python
class McpForbiddenError(Exception):
    guard_name: str
```

Raised internally when a method-level guard returns `False`.  The server
converts it to an `INTERNAL_ERROR` JSON-RPC response with
`data = {"type": "FORBIDDEN", "guard": guard_name}`.

**Attribute**

| Name | Type | Description |
|---|---|---|
| `guard_name` | `str` | Class name of the guard that rejected the call |

You may catch `McpForbiddenError` in a `@use_exception_handlers` handler to
customise the error response:

```python
from lauren import exception_handler, use_exception_handlers
from lauren_mcp import McpForbiddenError

@exception_handler(McpForbiddenError)
class ForbiddenHandler:
    async def catch(self, exc: McpForbiddenError, ctx) -> dict:
        return {
            "content": [{"type": "text", "text": f"Access denied by {exc.guard_name}."}],
            "isError": True,
        }
```

---

## `McpCallHandler`

```python
class McpCallHandler:
    async def handle(self) -> dict: ...
```

Passed as the second argument to an interceptor's `intercept()` method.
Calling `await call_handler.handle()` invokes the next handler in the chain
(another interceptor or the tool method itself) and returns the raw
`tools/call` result dict.

Interceptors may return the result unmodified, return a modified copy, or
replace it entirely.

**Example**

```python
from lauren import interceptor
from lauren_mcp import McpCallHandler, McpExecutionContext

@interceptor()
class LoggingInterceptor:
    async def intercept(
        self, ctx: McpExecutionContext, call_handler: McpCallHandler
    ) -> dict:
        result = await call_handler.handle()
        if result.get("isError"):
            print("Tool call failed:", result)
        return result
```

---

## `ToolAnnotations`

```python
@dataclass(frozen=True)
class ToolAnnotations:
    readOnlyHint: bool = False
    destructiveHint: bool = True    # MCP spec conservative default
    idempotentHint: bool = False
    openWorldHint: bool = True      # MCP spec conservative default
```

Behavioural hints transmitted to clients in `tools/list`.  Defaults follow
the MCP specification's conservative assumptions: a tool is presumed
destructive and open-world unless declared otherwise.

Pass to `@mcp_tool(annotations=...)`:

```python
@mcp_tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False))
async def search(self, query: str) -> list: ...
```

---

## `ToolStream`

```python
@dataclass
class ToolStream(Generic[T]):
    generator: AsyncGenerator[T, None]
    total: int | None = None
    accumulate: Callable[[list[T]], Any] | None = None
```

Return type for `@mcp_tool` methods that produce incremental results.  Each
value yielded by `generator` is sent to the connected client as a
`notifications/progress` event (when the client supplied a `progressToken`).
When the generator is exhausted, the accumulated value becomes the
`tools/call` response.

**Parameters**

| Name | Type | Default | Description |
|---|---|---|---|
| `generator` | `AsyncGenerator[T, None]` | required | Async generator that yields chunk values |
| `total` | `int \| None` | `None` | Declared total count; forwarded as `total` in each progress notification |
| `accumulate` | `Callable[[list[T]], Any] \| None` | `None` | Reduces all chunks to the final response value; default: join `str` chunks, or return the last chunk |

**Accumulation defaults**

- `str` chunks — `"".join(chunks)`
- All other types — last chunk, or `None` for an empty generator
- Custom — `accumulate=lambda chunks: sum(chunks)` (or any callable)

**Example**

```python
from lauren_mcp import ToolStream, mcp_tool

@mcp_tool()
async def stream_tokens(self, prompt: str) -> ToolStream[str]:
    """Stream LLM tokens for a prompt.

    Args:
        prompt: The prompt to complete.
    """
    async def gen():
        async for token in llm.stream_complete(prompt):
            yield token

    return ToolStream(gen())
```

Progress notifications require the client to include `_meta.progressToken` in
the `tools/call` request.  Without it the stream still runs and the accumulated
result is returned, but no notifications are sent.

---

## Lauren parameter injection

The following Lauren-framework types can be declared as method parameters on
`@mcp_tool` and `@mcp_resource` methods.  They are **excluded from the tool's
JSON Schema** — the AI client never sees or provides them.

See the **[Lauren Parameter Injection guide](../guides/tool-lauren-params.md)**
for full examples.

### `QueryField` / `PathField`

```python
from lauren import QueryField, PathField
```

Declarative field descriptors that add JSON Schema constraints and enforce them
at call time.  Keywords:

| Keyword | JSON Schema keyword |
|---|---|
| `ge=N` | `"minimum": N` |
| `gt=N` | `"exclusiveMinimum": N` |
| `le=N` | `"maximum": N` |
| `lt=N` | `"exclusiveMaximum": N` |
| `min_length=N` | `"minLength": N` |
| `max_length=N` | `"maxLength": N` |
| `pattern=r"..."` | `"pattern": "..."` |
| `description="..."` | property description |

Constraint violations return `INVALID_PARAMS (-32602)` to the client.

### `@pipe()`

```python
from lauren import pipe
from lauren.extractors import PipeContext
```

Callable transform applied to a parameter value after type coercion.  Declare
with `Annotated[T, my_pipe]` or as a subscript `Query[T, my_pipe]`.  Pipes are
**not** reflected in the JSON Schema.  Raising `ExtractorFieldError` returns
`INVALID_PARAMS (-32602)`.

### `Depends[callable]`

```python
from lauren import Depends
```

Injects the return value of `callable` into the parameter.  The factory is
called once per tool invocation and memoised for that call — two parameters
with the same factory get the same instance.  Supports sync functions, async
functions, async generators (with cleanup), and async context managers.
Parameters are **excluded from the JSON Schema**.

### `Header[T]`

```python
from lauren import Header
```

Extracts a typed value from the transport headers.  The parameter name maps to
a header: `x_user_id` → `"x-user-id"` (underscores to hyphens).  The Python
default is used when the header is absent.  Parameters are **excluded from the
JSON Schema**.  On stdio the default is always used.

### `State[T]`

```python
from lauren import State          # also exported as StateExtractor
```

Provides a fresh `T()` instance scoped to the current call.  Multiple
parameters with the same `State[T]` within one call share the same instance.
Parameters are **excluded from the JSON Schema**.

### `BackgroundTasks`

```python
from lauren import BackgroundTasks
```

Provides a task queue.  Tasks added with `bg.add_task(fn, *args, **kwargs)`
run after the response is sent.  Both sync and async callables are accepted.
Task errors are logged but do not affect the tool result.  Parameters are
**excluded from the JSON Schema**.

---

## `McpServerModule`

```python
class McpServerModule:
    @staticmethod
    def for_root(
        server_cls: type,
        *,
        transport: str = "ws",
        server_info: Implementation | None = None,
        capabilities: ServerCapabilities | None = None,
        providers: list | None = None,
        imports: list | None = None,
        exports: list | None = None,
        log_level: str = "debug",
        mounts: list[tuple[type, str]] | None = None,
        proxies: list[tuple[McpClientProtocol, str]] | None = None,
        cache: CachePolicy | Mapping[str, CachePolicy] | None = None,
        stateless_http: bool = False,
        event_store: EventStore | None = None,
    ) -> type:
```

Builds a Lauren `@module` that wires `server_cls` into the DI graph and
registers all MCP handler coroutines.  Pass the result to a Lauren `@module`'s
`imports=[...]`.

**Parameters**

| Name | Type | Default | Description |
|---|---|---|---|
| `server_cls` | `type` | required | Class decorated with `@mcp_server` |
| `transport` | `str` | `"ws"` | `"ws"` \| `"sse"` \| `"streamable"` \| `"both"` \| `"all"` — overrides the transport on `@mcp_server` |
| `server_info` | `Implementation \| None` | `None` | Override the advertised identity — name, version and optional description/websiteUrl (defaults to `Implementation(name=cls.__name__, version="1.0.0")`) |
| `capabilities` | `ServerCapabilities \| None` | `None` | Override auto-detected capabilities |
| `providers` | `list \| None` | `None` | Extra Lauren providers visible to `server_cls` via constructor injection |
| `imports` | `list \| None` | `None` | Extra `@module` classes whose exports become visible to `server_cls` |
| `exports` | `list \| None` | `None` | Provider types to re-export to the importing module |
| `log_level` | `str` | `"debug"` | Minimum severity for `ctx.log()` client notifications |
| `mounts` | `list[tuple[type, str]] \| None` | `None` | `[(OtherCls, "prefix_"), ...]` — compose another `@mcp_server`'s tools into this server |
| `proxies` | `list[tuple[client, str]] \| None` | `None` | `[(client, "prefix_"), ...]` — forward a remote MCP server's tools through this server |
| `cache` | `CachePolicy \| {method: CachePolicy} \| None` | `None` | Overrides the `@mcp_server(cache=...)` declaration: one policy for every cacheable method (the four list methods and `resources/read`), or a mapping keyed by method. Defaults: `ttlMs` 0 / `"private"` on every method. See [Result envelope](#modern-era-result-envelope-and-list-caching) |
| `stateless_http` | `bool` | `False` | Serve legacy-era Streamable HTTP clients without sessions too (see [Sessionless Streamable HTTP](#sessionless-streamable-http)). Needs `transport="streamable"` or `"all"` |
| `event_store` | `EventStore \| None` | `None` | Replay missed events on the legacy GET push channel (`Last-Event-ID`). Legacy sessions only; needs a Streamable HTTP transport |
| `oauth_settings` | `OAuthSettings \| None` | `None` | RFC 8414 / RFC 9728 discovery documents and, with a `verifier` and `resource_policy`, bearer-token enforcement with audience binding (RFC 8707) on the Streamable HTTP endpoint. See [Authorization](../guides/authorization.md) |

**Raises**

- `TypeError` — `server_cls` not decorated with `@mcp_server`
- `ValueError` — unknown `transport` value; `stateless_http` / `event_store` on a transport
  with no Streamable HTTP endpoint; or token enforcement (`oauth_settings` with a verifier and policy) combined with a transport other than `"streamable"`

**Route mounting**

For a server declared at path `"/mcp"`:

| Transport | Path | Protocol |
|---|---|---|
| `"ws"` | `/mcp/ws` | WebSocket (JSON-RPC framing) |
| `"sse"` | `/mcp/sse` (GET) + `/mcp/` (POST) | Legacy HTTP+SSE, MCP 2024-11-05 |
| `"streamable"` | `/mcp/` (POST) | Streamable HTTP, MCP 2025-03-26 |

**Capabilities auto-detection**

When `capabilities=None`, capabilities are inferred from the decorated methods:

| Condition | Result |
|---|---|
| Has any `@mcp_tool` methods | `tools: {"listChanged": True}` |
| Has any `@mcp_resource` methods | `resources: {"listChanged": True}` |
| Has any `@mcp_prompt` methods | `prompts: {"listChanged": True}` |
| Always | `logging: {}` |

**Usage with Lauren**

```python
from lauren import LaurenFactory, module
from lauren_mcp import McpServerModule

@module(imports=[McpServerModule.for_root(CatalogueServer, transport="all")])
class AppModule:
    pass

app = LaurenFactory.create(AppModule)
```

**Composition example**

```python
McpServerModule.for_root(
    MainServer,
    mounts=[
        (SiblingServer, "sibling_"),   # expose SiblingServer's tools with prefix
    ],
    proxies=[
        (McpServer.ws("ws://remote/mcp/ws"), "remote_"),  # proxy remote tools
    ],
)
```

### Modern-era discovery (`server/discover`)

Peers speaking the `2026-07-28` revision send no `initialize`. They call `server/discover`
and then put what the handshake used to carry into the `_meta` of every request. Both
work on every transport (stdio, WebSocket, Streamable HTTP) with no configuration; legacy
peers are unaffected.

```json
{"jsonrpc": "2.0", "id": 1, "method": "server/discover",
 "params": {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}}}
```

The result carries `supportedVersions` (served revisions, modern first), `capabilities`
and `serverInfo` (the same values `initialize` returns) and `instructions` when set with
`McpServerModule.for_root(..., instructions="...")`. `supportedVersions` follows
`protocol_eras`. `server/discover` needs no session and is answered even when the request
names a revision the server does not serve, so a peer can always learn what is served.

The per-request envelope is parsed once, before any handler runs:

| `_meta` key | Meaning | Reaches a tool as |
|---|---|---|
| `io.modelcontextprotocol/protocolVersion` | revision the peer speaks | `ctx.protocol_version` |
| `io.modelcontextprotocol/clientInfo` | `{name, version}` | `ctx.client_info` |
| `io.modelcontextprotocol/clientCapabilities` | peer capabilities | `ctx.client_capabilities` |
| `io.modelcontextprotocol/logLevel` | parsed, not acted on | none |

`ctx.era` is `"modern"` or `"legacy"`. Errors, all `-32602` with a message that names the
field and never echoes the value: a malformed `io.modelcontextprotocol/*` field; an
envelope with other modern keys but no `protocolVersion` (and no
`Mcp-Protocol-Version` header); a `protocolVersion` this server does not serve
(`error.data.supported` lists what it does). Requests without any
`io.modelcontextprotocol/*` key, such as a legacy `progressToken`, are never rejected.
`initialize`, `logging/setLevel` and `ping` do not exist for modern peers (`-32601`): the
handshake is replaced by `_meta` and `server/discover`, so answering `initialize` would
recreate the session it removed. Legacy peers still get all three.

---

### Sessionless Streamable HTTP

A request is **sessionless** when no `Mcp-Session-Id` is read, minted or required, and no
process-local state carries it from one request to the next: any replica can answer any
request, so a deployment needs no sticky routing. Two cases:

| Who | When | Configuration |
|---|---|---|
| Modern (`2026-07-28`) peers | always | none |
| Legacy-era peers (`2024-11-05` .. `2025-11-25`) | only on request | `McpServerModule.for_root(..., transport="streamable", stateless_http=True)` |

Without `stateless_http` a legacy client still gets a session at `initialize`, exactly as
before. With it, the whole endpoint is sessionless:

| Request | Sessionless answer |
|---|---|
| `POST initialize` (legacy, `stateless_http`) | `200`, the negotiated version, no `Mcp-Session-Id` |
| `POST initialize` (modern) | `-32601`: the method does not exist in `2026-07-28` |
| any `POST` carrying a stale `Mcp-Session-Id` | served; the id is ignored (a modern request logs this once per process) |
| `GET` | `405`, `Allow: POST`. For a modern peer the body names `subscriptions/listen`, its replacement |
| `DELETE` | `405`, `Allow: POST`: there is no session to tear down |
| `Mcp-Protocol-Version` naming an unserved revision | `400`, `-32022` (`UNSUPPORTED_PROTOCOL_VERSION`), `error.data.supported` lists the served ones |
| `Mcp-Protocol-Version` disagreeing with `_meta` | `400`, `-32020` (`HEADER_MISMATCH`) |

`initialize` and `server/discover` are exempt from the header check, because they exist to
settle or reveal the revision. Requests on the legacy, sessioned path keep their existing
answers: `400` for a missing `Mcp-Session-Id`, `404` for an unknown one.

#### HTTP status of a JSON-RPC error

Every response this transport returns as a whole HTTP body (POST JSON on both the
sessionless and legacy sessioned paths, and a refused `subscriptions/listen`) maps its
error code through one table, `status_for()` in `_server/_streamable.py`:

| Error | Code | HTTP status |
|---|---|---|
| `HEADER_MISMATCH` | `-32020` | `400` |
| `MISSING_REQUIRED_CLIENT_CAPABILITY` | `-32021` | `400` |
| `UNSUPPORTED_PROTOCOL_VERSION` | `-32022` | `400` |
| `METHOD_NOT_FOUND` (method not implemented) | `-32601` | `404` |
| anything else, `INVALID_PARAMS` (`-32602`) included | — | `200` |

The first three and the `404` are what the published schema pins; the rest is left alone
because JSON-RPC is transport-agnostic about it. A `404` is raised only by this transport:
stdio and WebSocket have no status, so they keep answering the bare `-32601`. The mapping
covers whole responses, not a JSON-RPC error written as a frame *inside* an already-open
SSE stream — that stream returned `200` when it opened, so its status cannot change.

What a sessionless request cannot do, and the substitute:

* **Server-to-client requests** (`ctx.elicit()`, `ctx.sample()`, `ctx.list_roots()`) have no
  channel and raise their `...NotAvailable` error. Use `ctx.request_input()` /
  `ctx.request_sample()`: a modern peer answers by retrying the call (multi round-trip),
  with the signed `requestState` carrying the state.
* **`requestState` across replicas.** The token is signed, not stored, so any replica can
  resume a call, provided every replica signs with the same secret: set
  `LAUREN_MCP_MRTR_SECRET` to one value everywhere, or pass `mrtr_codec=`. With
  `stateless_http=True` and neither set, `for_root` logs a warning. A replica with a
  different secret rejects the token with `-32602` (`data.field == "requestState"`).
* **Resumable SSE** (`Last-Event-ID`) is gone from `2026-07-28`, and with it the `id:` field
  on sessionless SSE frames. After a dropped stream a client re-issues the request, so make
  tool calls idempotent or carry a client-chosen dedupe key. `event_store=` keeps working
  for legacy sessions only, in one process (the in-memory store is not shared); it is
  ignored with a warning when `stateless_http=True`.
* **Cancellation** (`notifications/cancelled`) is scoped to the connection that sent the
  request: a cancel reaches only a request in flight on the same connection, so two clients
  that both use `id: 1` cannot cancel each other. Over WebSocket and Streamable HTTP the key
  is the session (or connection); over stdio and sessionless HTTP requests share one
  synthetic key, which is enough because those carry no session to scope to. A cancel still
  only reaches the replica that is running the request: one that lands elsewhere is accepted
  (`202`) and has no effect.

---

### Modern-era result envelope and list caching

Every successful result sent to a `2026-07-28` peer carries `resultType: "complete"`.
The four list results (`tools/list`, `resources/list`, `resources/templates/list`,
`prompts/list`) **and `resources/read`** also carry `ttlMs` and `cacheScope`:
`ReadResourceResult extends CacheableResult`, whose `ttlMs` and `cacheScope` are
required, not optional. The shaping happens once, in `McpDispatcher.dispatch`, after
the handler returns and keyed on the request's era.
**Legacy peers receive the handler's result without the envelope**: no `resultType`,
`ttlMs` or `cacheScope`. JSON-RPC errors are never stamped.

One deliberate exception crosses eras: `tools/list` always carries
`_meta["lauren-mcp/toolsetDigest"]`, a canonical `sha256:` of the tool set (see
[transport security](../guides/transport-security.md#toolset-digest-noticing-a-changed-tool-set)).
`_meta` is base protocol, so no client should reject it.

Every modern result also carries `_meta["io.modelcontextprotocol/serverInfo"]` — the
same `Implementation` the `server/discover` result puts there (including `description`
and `websiteUrl` when set) — merged into whatever
`_meta` the handler already set (a handler's own value wins). The spec marks this a
SHOULD; disable it with `McpServerModule.for_root(..., advertise_server_info=False)`.
Legacy results are unchanged.

```json
{"jsonrpc": "2.0", "id": 7, "result": {
  "tools": [{"name": "search", "inputSchema": {}}],
  "resultType": "complete", "ttlMs": 60000, "cacheScope": "public",
  "_meta": {"io.modelcontextprotocol/serverInfo": {"name": "MyServer", "version": "1.0.0"}}}}
```

Declare the policy on the server; no handler changes:

```python
from lauren_mcp import CachePolicy, mcp_server

@mcp_server("/mcp", cache=CachePolicy(ttl_ms=60_000, scope="public"))
class Catalog: ...

# or per method (unnamed methods keep ttl 0 / "private"):
@mcp_server("/mcp", cache={"tools/list": CachePolicy(ttl_ms=60_000)})
class Mixed: ...

# a resource body is per-caller: "do not cache" and "private" unless you say otherwise
@mcp_server("/mcp", cache={"resources/read": CachePolicy(ttl_ms=5_000)})
class Reads: ...
```

`ttl_ms=0` (the default) means "do not cache". `scope="public"` says a shared
intermediary may reuse the result, `"private"` says it may not. With no policy
declared, every cacheable method advertises `ttlMs: 0` and `cacheScope: "private"`;
the fields are still present on the wire, which is what `CacheableResult` requires.
The server advertises the policy and keeps executing the handler; it does not
memoise or enforce the scope.

`for_root(cache=...)` accepts the same declaration and overrides the one on
`@mcp_server`, keyed the same way (`{"resources/read": CachePolicy(...)}`), so a
deployment can change freshness without touching the server class.
`resources/templates/list` is stamped when a server registers that method; the built-in
server does not register it yet.

intermediary may reuse the list, `"private"` says it may not. The server advertises the
policy and keeps recomputing the list; it does not memoise or enforce the scope.
`resources/templates/list` is registered by the built-in server and stamped like the
other three list results.

Our clients honour the hints: `list_tools()`, `list_resources()` and `list_prompts()`
serve a list from an in-memory cache while `ttlMs` has not elapsed. The entry is dropped
on `notifications/*/list_changed` and on every (re)connect; `force_refresh=True` bypasses
it. A server that sends no `ttlMs`, or `0`, is never cached.

---

## `make_mount_binder`

```python
def make_mount_binder(mounted_cls: type, prefix: str) -> type:
```

Build an `@injectable` provider that registers a sibling `@mcp_server` class's
tools, resources, and prompts through the host server, with all names prefixed.

Add the returned class **and `mounted_cls` itself** to `for_root`'s
`providers=[...]`. Colliding names (after prefixing) raise
`McpToolNameCollision` at startup.

**Parameters**

| Name | Type | Description |
|---|---|---|
| `mounted_cls` | `type` | An `@mcp_server`-decorated class |
| `prefix` | `str` | String prepended to every tool/resource/prompt name |

Raises `TypeError` if `mounted_cls` is not decorated with `@mcp_server`.

**Example**

```python
from lauren_mcp.server import make_mount_binder

McpServerModule.for_root(
    MainServer,
    providers=[SiblingServer, make_mount_binder(SiblingServer, "sib_")],
)
```

Prefer using the `mounts=` shorthand in `for_root` which does this
automatically.

---

## `make_proxy_binder`

```python
def make_proxy_binder(client: McpClientProtocol, prefix: str) -> type:
```

Build an `@injectable` provider that connects a remote MCP server at startup,
fetches its tool catalogue, and registers each tool locally under
`{prefix}{name}`. Calls are forwarded over the client; the connection closes at
shutdown.

Add the returned class to `for_root`'s `providers=[...]`.

**Parameters**

| Name | Type | Description |
|---|---|---|
| `client` | `McpClientProtocol` | Client instance (e.g. from `McpServer.ws(...)`) |
| `prefix` | `str` | String prepended to every proxied tool name |

Prefer using the `proxies=` shorthand in `for_root` which does this
automatically.

---

## `McpToolNameCollision`

```python
class McpToolNameCollision(Exception):
```

Raised at server startup when two composition sources (mounts or proxies)
expose the same tool name after prefix expansion.

```python
from lauren_mcp import McpToolNameCollision

try:
    app = LaurenFactory.create(AppModule)
except McpToolNameCollision as exc:
    print(f"Duplicate tool: {exc}")
```

---

## `build_openapi_server_class`

```python
def build_openapi_server_class(
    spec: dict[str, Any] | str | Path,
    *,
    http_client: Any,
    base_url: str = "",
    server_path: str = "/mcp",
    route_map: list[RouteEntry] | None = None,
    class_name: str = "OpenApiMcpServer",
) -> type:
```

Generate an `@mcp_server` class whose tools wrap an OpenAPI 3.x spec.  Pass
the result to `McpServerModule.for_root()`.

**Parameters**

| Name | Type | Default | Description |
|---|---|---|---|
| `spec` | `dict \| str \| Path` | required | Parsed spec dict or path to `.json` / `.yaml` file |
| `http_client` | `Any` | required | `httpx.AsyncClient` (or compatible) that executes the calls |
| `base_url` | `str` | `""` | Prefix for all request URLs; may be empty if `http_client` has its own `base_url` |
| `server_path` | `str` | `"/mcp"` | Mount path passed to `@mcp_server` |
| `route_map` | `list[RouteEntry] \| None` | `None` | Ordered rules; first match wins; operations with no match are exposed as tools |
| `class_name` | `str` | `"OpenApiMcpServer"` | Name of the generated class |

**Example**

```python
import httpx
from lauren_mcp.server import build_openapi_server_class

client = httpx.AsyncClient(base_url="https://api.example.com")
ServerCls = build_openapi_server_class("openapi.json", http_client=client)
module = McpServerModule.for_root(ServerCls)
```

---

## `RouteEntry`

```python
@dataclass
class RouteEntry:
    pattern: str                                  # regex matched against the path
    method: str | None = None                     # "GET", "POST", … or None for all methods
    expose_as: Literal["tool", "exclude"] = "tool"
    name_override: str | None = None
    description_override: str | None = None
```

One rule controlling how an OpenAPI operation maps to an MCP tool.  Used in
the `route_map` of `build_openapi_server_class`.

| Field | Description |
|---|---|
| `pattern` | Regex matched against the OpenAPI path string |
| `method` | HTTP method to match (`"GET"`, `"POST"`, etc.) or `None` for all |
| `expose_as` | `"tool"` (default) or `"exclude"` to omit the operation |
| `name_override` | Override the auto-generated tool name |
| `description_override` | Override the auto-generated tool description |
