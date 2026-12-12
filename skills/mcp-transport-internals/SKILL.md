---
skill: mcp-transport-internals
version: 4.0.0
tags: [mcp, internals, dispatcher, sse, session-store, streamable-http, binding, catalog, registry, subscriptions, listen, tasks, era, security, guards, interceptors, exec-context, lauren-mcp]
summary: Understand McpDispatcher routing, CURRENT_BINDING, Streamable HTTP and its sessionless modern path, subscriptions/listen, the tasks extension, protocol eras, McpCatalogManager, McpConnectionRegistry, per-tool guard pipeline, and related transport internals.
---

# Skill: MCP Transport Internals

## When to use this skill

Use this skill when you need to:
- Understand how incoming JSON-RPC messages are routed to handler methods
- Debug per-call context flow (headers, session id, notification channel)
- Understand the Streamable HTTP architecture, the sessionless modern path and SSE resumability
- Work on the WebSocket or SSE transports
- Understand the modern-era stream (`subscriptions/listen`) or the tasks extension
- Add a new transport
- Understand the dynamic catalog or connection fan-out architecture

---

## `McpDispatcher` — body-based routing

`McpDispatcher` (`src/lauren_mcp/_server/_dispatcher.py`) is a
`@injectable(Singleton)` — one instance per Lauren app, shared across all
connections.

```python
class McpDispatcher:
    _handlers: dict[str, AsyncHandler]
    _stream_handlers: dict[str, StreamHandler]   # subscriptions/listen
    _in_flight: dict[tuple[str | int, str | None], asyncio.Task[Any]]
    served_revisions: frozenset[str]             # for_root(protocol_eras=...)
    extensions: ExtensionRegistry                 # tasks negotiation

    def register(self, method: str, handler: AsyncHandler) -> None: ...
    def register_stream(self, method: str, handler: StreamHandler) -> None: ...
    def has_stream(self, method: str) -> bool: ...

    async def dispatch(self, request: JsonRpcRequest) -> JsonRpcResponse | JsonRpcErrorResponse:
        handler = self._handlers.get(request.method)
        if handler is None:
            return build_error_response(request.id, McpErrorCode.METHOD_NOT_FOUND, ...)
        task = asyncio.create_task(handler(params))
        self._in_flight[(request.id, connection)] = task
        result = await task
        return JsonRpcResponse(id=request.id, result=result)

    async def open_stream(self, request, *, era=None) -> ListenStream | JsonRpcErrorResponse: ...

    def cancel(self, request_id, *, reason=None, connection=None) -> bool: ...
```

Routing is body-based (`message.method`), not path-based. All transports
funnel messages through the same dispatcher instance.

Two things sit beside the method table:

- **Era and the `_meta` envelope.** `dispatch()` and `open_stream()` first
  resolve the request's era and parse the modern `_meta` envelope. A modern
  request naming an unserved revision is `-32602` with
  `error.data.supported`. `ping`, `logging/setLevel` and `initialize` are
  removed for modern peers. `current_era()` (a ContextVar) exposes the era
  inside a handler.
- **Extensions.** `tasks/get|list|cancel|result` are registered against the
  `io.modelcontextprotocol/tasks` extension. A call from a peer that did not
  declare it is `-32601` with `error.data.notSupported == true` and
  `error.data.extension`.

`register_stream` is separate from `register` on purpose: `dispatch()` returns
one response, while a stream method answers with a frame iterator the transport
writes for as long as the client stays. Only `open_stream()` serves them, so a
transport with no streaming response (stdio, WebSocket, legacy HTTP+SSE) gives
`-32601`.

---

## Protocol eras (`_era.py`)

Era is coarser than revision. `2026-07-28` replaces the handshake, session model
and result shape instead of extending them, so it is classified as the **modern**
era and every other served revision as **legacy**. Era is derived *per request*
(never process-global), so two peers on one process cannot see each other's
dialect:

```python
from lauren_mcp._era import resolve_era, era_from_meta, META_REVISION_KEY, MODERN_REMOVED_METHODS

resolve_era(params, header=None, served=SUPPORTED)   # _meta first, then header
META_REVISION_KEY                                    # "io.modelcontextprotocol/protocolVersion"
MODERN_REMOVED_METHODS                               # {"ping", "logging/setLevel", "initialize"}
```

`for_root(protocol_eras=...)` narrows `dispatcher.served_revisions`; a modern
revision that is not in the served set is classified legacy, so a server
narrowed to legacy revisions behaves exactly as before. `server/discover` is
exempt from the envelope-version check: it must answer even for a revision the
server does not serve, or a peer could never learn what is served.

---

## `CURRENT_BINDING` contextvar — per-call transport state

Because the dispatcher is a singleton shared by every connection, per-call
state (headers, session id, notification channel, client RPC channel) must
be threaded through without mutating the dispatcher.

`TransportBinding` (`src/lauren_mcp/_server/_binding.py`) is a plain
dataclass:

```python
@dataclass
class TransportBinding:
    headers: Any = None
    execution_context: Any = None   # lauren.ExecutionContext | None
    session_id: str | None = None
    subscription_key: str | None = None  # opaque identity for subscription/cancel scoping
    send_notification: SendNotification | None = None  # push notif to client
    client_rpc: ClientRpc | None = None                # server-initiated request
    client_capabilities: ClientCapabilities | None = None
    extras: dict[str, Any] = field(default_factory=dict)

CURRENT_BINDING: ContextVar[TransportBinding | None] = ContextVar(
    "mcp_transport_binding", default=None
)
```

Each transport sets `CURRENT_BINDING` with a `ContextVar.set()` token
**before** calling `dispatcher.dispatch()`. Because `contextvars` propagate
into tasks created from the calling coroutine, the handler task sees the
right binding without any locking:

```python
# inside a transport handler
binding = TransportBinding(
    headers=request.headers,
    session_id=session.session_id,
    subscription_key=session.session_id,   # cancel/subscription scoping
    send_notification=send_notif,
)
token = CURRENT_BINDING.set(binding)
try:
    response = await self._dispatcher.dispatch(msg)
finally:
    CURRENT_BINDING.reset(token)
```

`McpToolContext` is built from the current binding inside
`make_context_factory()` in `server/_handlers.py`.

In tests, inject a fake binding to simulate transport state without a real
connection (see `mcp-testing` skill Pattern 4).

---

## Streamable HTTP transport (MCP 2025-03-26; serves both eras)

`mcp_streamable_http_controller(base_path)` (`src/lauren_mcp/_server/_streamable.py`)
exposes a single MCP endpoint per the 2025-03-26 spec:

```
POST {base_path}/    — main MCP endpoint; Accept header decides response format
GET  {base_path}/    — optional server-push SSE channel
DELETE {base_path}/  — explicit session teardown
```

**POST semantics:**
- `initialize` — creates a session, returns `mcp-session-id` header (legacy peers only)
- Requests — dispatch and return either `application/json` (direct) or
  `text/event-stream` (SSE body; notifications stream before the final result)
- Notifications — return `202 Accepted`
- Client responses to server-initiated RPCs — resolve the pending future
- `subscriptions/listen` from a modern peer — an SSE stream that outlives the request

**Sessionless requests** — modern (`2026-07-28`) requests always, and every request when the
controller is `stateless=True` (`McpServerModule.for_root(..., stateless_http=True)`): no
session created, read or required (a stale `mcp-session-id` is ignored), `initialize` mints
nothing (and is `-32601` for a modern peer), `GET`/`DELETE` answer `405` with `Allow: POST`,
server-initiated RPCs are unavailable, and `Mcp-Protocol-Version` is validated (unserved or
contradicting `_meta` -> `400`). `route_request()` in `_streamable.py` is the pure function
that decides it. `event_store` serves legacy sessions only. Cross-replica MRTR needs the same
`LAUREN_MCP_MRTR_SECRET` on every replica.

`route_request(msg, headers, *, served, stateless)` returns a
`RequestRoute(era, sessionless, reason)` where `reason` is
`"stateless-server"`, `"modern-era"`, `"discover"`, `"modern-envelope"` or
`"session"`. A modern request that also carries `Mcp-Session-Id` is still
served sessionless (the id is ignored). Only `Mcp-Protocol-Version` can mark
`GET`/`DELETE` sessionless, since they have no body.

**SSE body mode** — when the client sends `Accept: text/event-stream` on a
POST, the server streams any notifications generated during the call as SSE
`message` events, then emits the final JSON-RPC response as the last event.

**`subscriptions/listen` on POST.** A modern request whose method is registered
with `dispatcher.register_stream()` becomes a response stream instead of one
result. `_streamable.py` requires `Accept: text/event-stream` (`406` otherwise),
caps concurrent streams (`503` + `Retry-After` at `ListenConfig.max_streams`),
calls `dispatcher.open_stream()`, and writes the frames with
`_listen_events()`:

```text
event: message
data: {"jsonrpc":"2.0","method":"notifications/subscriptions/acknowledged",
       "params":{"_meta":{"io.modelcontextprotocol/subscriptionId":7},
                 "notifications":{"toolsListChanged":true}}}

event: message
data: {"jsonrpc":"2.0","method":"notifications/tools/list_changed",
       "params":{"_meta":{..., "lauren/listen":{"seq":3}}}}

event: end
data: {"reason":"server_shutdown"}
```

No SSE `id:` is ever written (the revision removed resumability). A disconnect
watcher (`_watch_disconnect`) closes the stream on `http.disconnect`; a graceful
server end emits a `resultType: "complete"` result before `event: end`. Legacy
peers never reach this branch — they fall through to `dispatch`, which has no
such method (`-32601`).

---

## `subscriptions/listen` and `SubscriptionHub` — one registry, two sinks

`_server/_listen.py` owns the whole feature. `SubscriptionHub`
(`@injectable(SINGLETON)`) is the *one* registry of who is told about which
change; `ResourceSubscriptionManager` is now its legacy face, delegating the
four `resources/subscribe` methods to `subscribe_legacy` /
`unsubscribe_legacy` / `notify_updated`. `notify_updated(uri)` calls
`hub.publish(ChangeEvent("resource", uri, ...))`, reaching legacy subscribers
and every listen stream in one publish.

```python
from lauren_mcp._server._listen import (
    ChangeEvent, ListenConfig, ListenFilter, ListenStream, SubscriptionHub,
    LISTEN_METHOD, ACK_METHOD, SUBSCRIPTION_ID_KEY,
)

hub = SubscriptionHub()
hub.configure(ListenConfig(max_streams=512))
filt = ListenFilter(lists=frozenset({"tools/list"}), uris=("mem://n/1",))
stream = hub.open(7, filt, snapshot=False, coalesce_ms=0)   # registers when iterated
async for frame in stream.frames():                          # StreamFrame(data, event)
    ...                                                      # ack, changes, then event: end

# From another task / request, while the loop above is running:
hub.publish_nowait(ChangeEvent("list", "tools/list"))        # sync: preserves order
await hub.publish(ChangeEvent("resource", "mem://n/1", {"uri": "mem://n/1"}))
hub.close_all()                                              # -> number of open streams
```

Lifecycle and bounds:
- A stream registers on **first iteration**, not construction: a response that
  never starts writing holds nothing. Leaving iteration unregisters.
- Queues are bounded in frames *and* bytes; `drop_policy="close"` ends the
  stream on overflow; `drop_policy="drop_oldest"` keeps the newest.
- `coalesce_ms > 0` merges repeated frames of one key (the client re-reads once).
- `idle_timeout_s` and a token `expires_at` end a silent stream.
- Per-stream `seq` is strictly increasing; a jump means coalesced/dropped frames.
- State is per process: with several workers, a change in one never reaches a
  listener on another.

Parsing/validation lives in `parse_listen_params(params, config, supported)`,
which returns `(ListenFilter, snapshot, coalesce_ms)` and raises
`McpInvalidParamsError` for a malformed filter. `supported` is derived from
what the server advertises: a list is offered only when its `listChanged`
capability is, and per-URI subscriptions only when `resources.subscribe` is.

---

## Tasks extension (`_extensions.py`, `_server/_tasks.py`)

`ExtensionRegistry` declares what *we* offer, records what the *peer* declared,
and answers `is_negotiated()` / `owner_of()`. It is per-process: the dispatcher
calls `_observe_extensions()` on each request, reading
`RequestMeta.client_capabilities` from the modern `_meta`
(`.../clientCapabilities.extensions`), and observations *replace* the previous
one — a declaration belongs to the request that carried it, so one peer's
declaration never makes a method routable for the next. A `2025-11-25` peer
declares tasks through `capabilities.tasks`, which `_observe_extensions()` folds
into the same view. The **`task=True` gate is separate and stricter**: it reads
the current request's capabilities, falling back to the connection's (the tool
context's, else `current_request_meta().client_capabilities`), and
`TaskManager.negotiated_for(caps, "tools/call")` reads
`caps.tasks.requests[type]` → `caps.tasks` → the extension map → `False`.
`TASKS_EXTENSION == "io.modelcontextprotocol/tasks"`.

```python
from lauren_mcp import TASKS_EXTENSION, TaskManager, InMemoryTaskStore, TaskRecord, TaskState

manager = TaskManager()                  # InMemoryTaskStore, max_tasks=1000

async def reindex() -> str:
    return "done"

handle = manager.submit(tool_name="reindex", work=reindex)  # TaskHandle(task_id, state)
manager.get(handle.task_id)              # TaskRecord | None  (tasks/get)
manager.list()                           # newest first        (tasks/list)
manager.cancel(handle.task_id)           # idempotent          (tasks/cancel)
manager.result_of(handle.task_id)        #                            (tasks/result)
manager.enabled_for({"io.modelcontextprotocol/tasks": {}})  # True (2026 spelling)
manager.negotiated_for(caps, "tools/call")   # the ordered read both spellings
```

A task is an `asyncio.Task` with an externally visible id, started off the
request path. `TaskRecord.as_wire()` is the `tasks/get` shape; a raised
exception becomes `state="failed"` with `error`, and cancellation is recorded
as `cancelled`. `TaskManager` evicts oldest terminal records past `max_tasks`.
Durability is stated honestly: an in-memory store survives a transport drop and
a client restart **within the process lifetime**, not a process restart; inject
another `TaskStore` for that.

`@mcp_tool(task=True)` is only a declaration that the tool MAY run as a task.
`make_tools_call_handler` creates one only when `meta.task` **and**
`params.task` (`TaskMetadata`; its `ttl` becomes `TaskRecord.ttl_ms`) **and**
`task_manager.negotiated_for(caps, "tools/call")` all hold; otherwise the call
blocks exactly as before. `for_root()` advertises `capabilities.tasks` and
`ServerCapabilities.extensions[TASKS_EXTENSION]` only if some tool has
`task=True`, and registers the four methods against the extension id.

---

## `StreamableSessionStore` — Streamable HTTP session lifecycle

`StreamableSessionStore` (`_server/_streamable.py`) is a `@injectable(Singleton)`.

```python
class StreamableSession:
    session_id: str
    protocol_version: str
    client_capabilities: ClientCapabilities | None
    initialized: bool
    push_queue: asyncio.Queue[str | None]  # feeds the GET push channel
    pending_client_rpcs: dict[str, asyncio.Future[Any]]
    next_srv_id: int
    next_event_id: int   # counter for SSE event IDs when event_store is set

class StreamableSessionStore:
    def create(self, protocol_version: str) -> StreamableSession: ...
    def get(self, session_id: str) -> StreamableSession | None: ...
    def remove(self, session_id: str) -> None: ...
    # remove() drains push_queue (puts None sentinel) and fails pending RPCs
```

A **sessionless** request never touches this store (`route_request()` decides):
there is nothing to create, read or remove, so `stateless_http=True` and every
modern request bypass it entirely.

---

## `EventStore` / `InMemoryEventStore` — SSE resumability

`EventStore` (`_server/_event_store.py`) is an ABC for persisting SSE events
so that reconnecting clients can replay missed events using `Last-Event-ID`.

```python
class EventStore(ABC):
    async def store_event(self, session_id, event_id, data): ...
    async def replay_events_after(self, session_id, last_event_id, send): ...

class InMemoryEventStore(EventStore):
    def __init__(self, *, max_events: int = 1000): ...
    def evict_session(self, session_id: str) -> None: ...
```

Pass an `EventStore` instance to `mcp_streamable_http_controller`:

```python
from lauren_mcp._server._event_store import InMemoryEventStore
from lauren_mcp._server._streamable import mcp_streamable_http_controller

store = InMemoryEventStore(max_events=500)
controller = mcp_streamable_http_controller("/mcp", event_store=store)
```

When configured, every event emitted on the GET channel receives a
sequential `id:` field (`"{session_id}:{seq}"`). On reconnect the client
sends `Last-Event-ID`; the controller calls `replay_events_after()` to
deliver missed events before resuming the normal queue-drain loop.

Legacy sessions only. `2026-07-28` removed SSE resumability, so
`subscriptions/listen` streams never write an `id:` and have no
`Last-Event-ID` replay; a reconnecting client re-sends its subscription and,
with `snapshot=True` (the default), is told once to re-read everything. The
event store is also ignored (with a warning) when `stateless_http=True`.

---

## WebSocket gateway — `mcp_ws_controller`

`mcp_ws_controller(path)` (`_server/_ws.py`) mounts at `{path}/ws`.

**Lifecycle quirk**: Lauren calls `ws.accept()` only after `@on_connect`
returns. The MCP message loop never returns, so we call `await ws.accept()`
explicitly before entering the loop:

```python
@on_connect
async def handle_connect(self, ws: WebSocket) -> None:
    await ws.accept()           # must be explicit
    await self._message_loop(ws)   # blocks until connection closes
```

Protocol enforcement:
- Requests before `notifications/initialized` → `INVALID_REQUEST (-32600)`
- Unknown methods → `METHOD_NOT_FOUND (-32601)`
- `$/cancelRequest` notification → `dispatcher.cancel(id)`

Each WebSocket connection creates its own `send_notification` closure that
writes JSON frames directly to the socket. The connection key is registered
with `McpConnectionRegistry` on connect and removed on disconnect.

---

## Legacy SSE transport — `mcp_http_sse_controller`

Two endpoints at `base_path`:

```
GET  {base_path}/sse   → opens SSE stream; first event = "endpoint" with session_id
POST {base_path}/      → receives JSON-RPC; "mcp-session-id" header required
```

POST response codes:
- Missing `mcp-session-id` header → 400
- Unknown session_id → 404
- Malformed JSON → 202 (PARSE_ERROR response queued)
- Notification → 202 (no queue write)
- Request → 202 (response JSON queued to SSE stream)

Legacy SSE has no streaming *response*: `subscriptions/listen` is `-32601`
here and on WebSocket/stdio. A legacy peer keeps `resources/subscribe`, and
the `GET` stream carries `notifications/resources/updated` bytes unchanged.

---

## `SseSessionStore` — legacy SSE session registry

`SseSessionStore` (`_server/_session.py`) is a `@injectable(Singleton)`.

```python
class SseSessionStore:
    def create(self, session_id: str) -> asyncio.Queue[str]: ...
    def get(self, session_id: str) -> asyncio.Queue[str] | None: ...
    def remove(self, session_id: str) -> None: ...
```

Sessions created on `GET /sse`, removed in the generator's `finally` block.
In tests: `await app.container.resolve(SseSessionStore)` to create sessions
directly without opening a real SSE stream.

---

## `McpCatalogManager` — dynamic tool/resource/prompt catalog

`McpCatalogManager` (`_server/_catalog.py`) is a `@injectable(Singleton)`.
Holds the live catalog seeded at startup and mutable at runtime.

```python
class McpCatalogManager:
    def register_tool(self, meta, *, on_conflict="replace") -> None: ...
    def unregister_tool(self, name: str) -> bool: ...
    def list_tools(self) -> list[Any]: ...

    def register_resource(self, meta) -> None: ...
    def unregister_resource(self, name: str) -> bool: ...
    def list_resources(self) -> list[Any]: ...

    def register_prompt(self, meta) -> None: ...
    def unregister_prompt(self, name: str) -> bool: ...
    def list_prompts(self) -> list[Any]: ...

    def set_broadcast_fn(self, fn: BroadcastFn | None) -> None: ...
    def set_sync_notify_hook(self, fn: Callable[[str, dict | None], None] | None) -> None: ...
    # Mutations after set_broadcast_fn fire list_changed notifications
    @property
    def toolset_digest(self) -> str: ...       # sha256: of the projected catalogue
    def ensure_digest_current(self) -> str: ...
```

`_McpHandlerRegistrar` seeds the catalog in `@post_construct`, then wires two
taps off each mutation:

```python
catalog.set_sync_notify_hook(_list_changed_nowait)   # -> SubscriptionHub, in order
catalog.set_broadcast_fn(registry.broadcast_method)  # -> live connections
```

The synchronous tap hands the change to `subscriptions/listen` streams in the
order it happened (no task hop to reorder it against a resource update); the
async one fans out to the legacy transports' connections. A listen stream is
not in the connection registry, so nothing is delivered twice.

---

## `McpConnectionRegistry` — connection fan-out

`McpConnectionRegistry` (`_server/_registry.py`) is a `@injectable(Singleton)`.
Tracks every live connection's send function for broadcast.

```python
class McpConnectionRegistry:
    def register(self, send_fn: SendFn) -> str: ...   # returns opaque key
    def unregister(self, key: str) -> None: ...
    async def broadcast(self, payload: dict[str, Any]) -> None: ...
    async def broadcast_method(self, method: str) -> None: ...
    # broadcast failures on individual connections are logged, not raised
```

---

## `ResourceSubscriptionManager` — per-URI legacy subscriptions (hub-backed)

`ResourceSubscriptionManager` (`_server/_subscriptions.py`) is now the **legacy
face** of `SubscriptionHub`: the state and fan-out live on the hub, shared with
`subscriptions/listen` streams. The four methods `resources/subscribe` always
had are unchanged:

```python
class ResourceSubscriptionManager:
    def __init__(self, hub: SubscriptionHub | None = None) -> None: ...
    def use_hub(self, hub: SubscriptionHub) -> None: ...   # registrar adopts the DI hub
    def subscribe(self, uri, session_key, send_fn) -> None: ...
    def unsubscribe(self, uri, session_key) -> None: ...
    def unsubscribe_all(self, session_key) -> None: ...   # on disconnect/session termination
    def get_subscribers(self, uri) -> dict[str, SendFn]: ...
    async def notify_updated(self, uri: str) -> None: ...
    # delegates to hub.publish(ChangeEvent("resource", uri, {"uri": uri}))
```

`notify_updated()` reaches **both** legacy subscribers and every listen stream
that asked for the URI, so the two paths cannot diverge. Delivery is best-effort:
one send attempt per subscriber; same-URI updates serialize; repeated calls
intentionally produce repeated notifications.

Lifecycle rules:
- WebSocket uses a unique connection key; disconnect removes every subscription.
- Legacy SSE uses its session ID; closing the stream removes the session's subscriptions.
- Streamable HTTP uses the MCP session ID; GET event-stream reconnects preserve subscriptions,
  while DELETE terminates the session and removes them.
- Stateless HTTP and stdio cannot use `resources/subscribe` because they have no persistent
  push channel. A modern peer uses `subscriptions/listen` instead (Streamable HTTP only).
- Keep the protocol `session_id` separate from the internal `subscription_key`; WebSocket
  connections have no MCP HTTP session ID but still need a unique subscription identity.

Trigger update notifications from within your server logic:

```python
from lauren_mcp._server._subscriptions import ResourceSubscriptionManager

@mcp_server("/mcp")
class MyServer:
    def __init__(self, sub_mgr: ResourceSubscriptionManager) -> None:
        self._subs = sub_mgr

    @mcp_tool()
    async def update_config(self, key: str, value: str) -> str:
        # ... do update ...
        await self._subs.notify_updated("config://main")
        return "updated"
```

---

## `TransportSecuritySettings` — DNS-rebinding protection

`TransportSecuritySettings` (`_server/_transport_security.py`) is a frozen
dataclass that configures `McpTransportSecurityGuard`, a Lauren guard applied
to HTTP transports to block DNS-rebinding attacks.

```python
from lauren_mcp._server._transport_security import TransportSecuritySettings

settings = TransportSecuritySettings(
    enable_dns_rebinding_protection=True,
    allowed_hosts=["api.example.com", "localhost:8000"],
    allowed_origins=["https://app.example.com"],
)

# Pass to the controller factory
controller = mcp_streamable_http_controller("/mcp", transport_security=settings)
# Or through for_root (preferred): "auto" | "warn" | TransportSecuritySettings | False
McpServerModule.for_root(Server, transport="all", transport_security=settings)
```

The guard validates:
- `Host` header on every request (all methods)
- `Origin` header on POST requests (cross-origin only)
- `Content-Type: application/json` on POST requests

`for_root(transport_security=...)` defaults to `"auto"` (enforce with safe
defaults: loopback `Host`, loopback `Origin`, absent `Origin` passes); `"warn"`
evaluates and logs without blocking; `False`/`None` opts out with a warning.

When `allowed_hosts` is empty, only `localhost` and `127.0.0.1` are allowed.

---

## `_McpBaseRemoteClient` — shared remote client logic

All remote clients (`McpWebSocketClient`, `McpHttpSseClient`,
`McpStreamableHttpClient`) share pending-future request multiplexing:

```python
class _McpBaseRemoteClient(McpClientProtocol, _ClientFeaturesMixin):
    _pending: dict[int, asyncio.Future[Any]]
    _next_id: int

    async def _request(self, method, params=None) -> Any:
        req_id = self._next_id; self._next_id += 1
        fut = loop.create_future()
        self._pending[req_id] = fut
        await self._send_raw({"jsonrpc":"2.0","id":req_id,"method":method,"params":params})
        return await fut

    def _dispatch_message(self, raw: str) -> None:
        msg = parse_message(raw)
        if isinstance(msg, (JsonRpcResponse, JsonRpcErrorResponse)):
            fut = self._pending.pop(msg.id, None)
            if fut and not fut.done():
                if isinstance(msg, JsonRpcResponse): fut.set_result(msg.result)
                else: fut.set_exception(McpCallError(msg.error.message, msg.error.code))
        elif isinstance(msg, JsonRpcNotification):
            self._route_notification(msg)
        elif isinstance(msg, JsonRpcRequest):
            self._handle_server_request(msg)
```

`McpStdioClient` does **not** inherit from `_McpBaseRemoteClient` — it uses
the same pending-future pattern but reads from subprocess stdout directly.

---

## Per-Tool Guard Pipeline

Guards declared with `@use_guards` on `@mcp_tool` / `@mcp_resource` /
`@mcp_prompt` run **inside** the dispatcher, after `CURRENT_BINDING` is set
and arguments have been parsed, but **before** the method is called.

### Execution order

```
transport sets CURRENT_BINDING
  → dispatcher.dispatch(request)
    → tools/call handler (make_tools_call_handler)
      1. parse arguments
      2. set CURRENT_BINDING token
      3. inject McpToolContext into kwargs (if declared)
      4. inject Header[T], State[T], Depends[X] params
      5. BUILD McpExecutionContext  ← happens here
      6. _run_tool_guards()         ← guards run here, before method call
      7. _execute_with_interceptors()  ← interceptors wrap the method
      8. method(**kwargs)
      9. _run_tool_exception_handlers()  ← if method raises
```

### `McpExecutionContext`

`McpExecutionContext` (`src/lauren_mcp/_server/_exec_context.py`) is built
once per call and passed to every guard and interceptor:

```python
@dataclass(frozen=True)
class McpExecutionContext:
    tool_name: str               # registered MCP tool name
    method_name: str             # Python method name on the server class
    server_class: type           # the @mcp_server class
    headers: dict[str, str] | None  # None for stdio; populated for WS/HTTP
    execution_context: Any       # Lauren ExecutionContext | None (HTTP only)
    session_id: str | None       # MCP session ID | None
    metadata: dict[str, Any]     # merged server-level + per-tool @set_metadata
    tool_use_id: str | int | None  # JSON-RPC request id | None

    def get_metadata(self, key, default=None): ...
```

`McpExecutionContext` differs from `McpToolContext` in scope:
- `McpExecutionContext` is lightweight and available before the method runs.
  Guards and interceptors receive it.
- `McpToolContext` is richer (carries `sample()`, `log()`, `report_progress()`,
  `lifespan_context`, `request_input()` / `request_inputs()` for MRTR, …) and
  is injected into the tool method itself.

### Task-capable tools run before the method call

`make_tools_call_handler` checks `meta.task` **after the guards** and *before*
invoking the method. If the peer asked (`params.task`) and negotiated tasks for
`tools/call`, it returns the handle immediately; `_execute_with_interceptors` (and therefore the method and
its interceptors) runs inside the task. Per-tool **exception handlers run on
the synchronous path only** — code at step 9's `except Exception` wraps the
`await _execute_with_interceptors(...)`, which on a task call has already
returned the handle, so a tool that wants its failures visible to a poller
should record them (the task store records `status="failed"` with `statusMessage`).

### How it differs from transport-level guards

Transport-level `@use_guards` on the `@mcp_server` class gate the **connection**:
for WebSocket, the guard fires at `@on_connect`; rejection closes the socket
before any MCP handshake.

Per-tool guards gate individual **method calls** inside an already-established
session.  A per-tool guard rejection does not close the connection; the client
receives an error response and subsequent calls on the same session continue
normally.

### `McpForbiddenError` → `INTERNAL_ERROR` with `FORBIDDEN` data

When a per-tool guard returns `False` (or raises), `_run_tool_guards()` raises
`McpForbiddenError`.  `McpDispatcher.dispatch()` catches it and returns:

```json
{
  "jsonrpc": "2.0",
  "id": <request_id>,
  "error": {
    "code": -32603,
    "message": "Guard 'DenyGuard' denied the tool call for 'my_tool'",
    "data": {"type": "FORBIDDEN", "guard": "DenyGuard"}
  }
}
```

`McpForbiddenError` and `McpExecutionContext` are both exported from
`lauren_mcp` directly:

```python
from lauren_mcp import McpExecutionContext, McpForbiddenError
```

---

## Adding a new transport

1. Create `src/lauren_mcp/_client/_newtransport.py` extending
   `_McpBaseRemoteClient` (or use the mixin pattern like stdio).
2. Call `self._init_features(**feature_kwargs)` in `__init__`.
3. Implement `connect()` to open the connection and start a read loop that
   calls `self._dispatch_message(raw)` for each received frame.
4. Implement `async def _send_raw(self, obj: dict[str, Any]) -> None` to
   serialise and write.
5. Add `McpServer.newtransport(...)` static method in `_client/_factory.py`.
6. Guard the import: `try: import dep; _AVAIL=True except ImportError: _AVAIL=False`
   and raise informative `ImportError` in `__init__` if unavailable.
7. Add optional extra to `pyproject.toml`.
8. Update `docs/reference/client.md`, `llms-full.txt`, `llms.txt`, and this skill.

For a **server** transport, the modern-era hooks are opt-in per transport, not
automatic:
- resolve the era with `dispatcher.resolve_era(params, header)` and call
  `dispatcher.dispatch(msg, era=era)` only for modern peers, so the legacy call
  stays byte-for-byte the same;
- serve a stream method only if the transport can keep a response body open
  (`dispatcher.has_stream(method)` + `dispatcher.open_stream(...)`) — otherwise
  leave it to `dispatch`, which answers `-32601` as designed;
- set `CURRENT_BINDING` with a `subscription_key` so cancels and subscriptions
  are scoped to the connection.
