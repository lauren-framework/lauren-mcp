# McpToolContext — Tool Context Injection

## Overview

When a `@mcp_tool` parameter is annotated as `McpToolContext`, the framework injects
a per-call context object at dispatch time. The parameter is **excluded** from the
JSON schema sent to AI clients, so they never see or attempt to supply it.

This lets tool implementations access transport metadata, send progress notifications,
log messages back to the client, issue server-initiated LLM calls (sampling), request
structured input from the user (elicitation), and check whether the caller has
cancelled the request — all without any special wiring.

```python
from lauren_mcp import mcp_server, mcp_tool, McpToolContext

@mcp_server(path="/tools")
class MyServer:
    @mcp_tool()
    async def do_work(self, query: str, ctx: McpToolContext) -> str:
        await ctx.info("Starting work for query: %s", query)
        await ctx.report_progress(0, 100)
        # ...
        return "done"
```

!!! note "Import path"
    `McpToolContext` is exported from the top-level package:
    `from lauren_mcp import McpToolContext`

---

## Declaring context

The injected parameter may appear anywhere in the signature. Any name is accepted;
the type annotation alone triggers injection.

=== "Positional (typical)"

    ```python
    @mcp_tool()
    async def search(self, query: str, ctx: McpToolContext) -> list[str]:
        ...
    ```

=== "Optional annotation"

    ```python
    from __future__ import annotations
    from lauren_mcp import McpToolContext

    @mcp_tool()
    async def search(
        self,
        query: str,
        ctx: McpToolContext | None = None,
    ) -> list[str]:
        if ctx is not None:
            await ctx.info("search called")
        ...
    ```

=== "Any name"

    ```python
    @mcp_tool()
    async def search(self, query: str, context: McpToolContext) -> list[str]:
        await context.report_progress(0, 1, "Searching…")
        ...
    ```

=== "No context (omit entirely)"

    ```python
    @mcp_tool()
    async def ping(self) -> str:
        return "pong"
    ```

    Tools that do not need the context simply omit it — there is no penalty.

!!! warning "Schema exclusion"
    The `McpToolContext` parameter is stripped from the JSON schema the server
    advertises to clients. Never declare it as the first positional parameter after
    `self` if you also rely on positional argument matching from client calls — put
    it after all real parameters.

---

## Transport fields

`McpToolContext` exposes read-only metadata about the current call:

| Attribute | Type | Description |
|---|---|---|
| `headers` | `dict[str, str]` | HTTP/WebSocket headers from the request, lower-cased |
| `execution_context` | `dict[str, Any]` | Lauren execution context (request-scoped DI values) |
| `session_id` | `str \| None` | SSE session identifier; `None` on WebSocket and Streamable HTTP |
| `metadata` | `dict[str, Any]` | MCP `_meta` dict from the `tools/call` request, if any |
| `state` | `dict[str, Any]` | MCP request-level state bag (populated by some clients) |
| `extras` | `dict[str, Any]` | Any additional fields from the `tools/call` params |
| `lifespan_context` | `dict[str, Any]` | Values yielded by the `@mcp_lifespan()` generator |

```python
@mcp_tool()
async def authenticated_action(self, resource: str, ctx: McpToolContext) -> str:
    token = ctx.headers.get("authorization", "")
    if not token.startswith("Bearer "):
        raise PermissionError("Missing bearer token")

    db = ctx.lifespan_context["db"]          # set up in @mcp_lifespan()
    return await db.fetch(resource)
```

---

## Progress notifications

Use `ctx.report_progress` to send incremental progress updates to the client. The
client must have included a `progressToken` in the `_meta` of its `tools/call`
request; if no token is present the call is a silent no-op.

```python
ctx.report_progress(progress, total=None, message=None)
```

| Parameter | Type | Description |
|---|---|---|
| `progress` | `float` | Current progress value (any unit) |
| `total` | `float \| None` | Optional total; if supplied the client can show a percentage |
| `message` | `str \| None` | Optional human-readable status string |

```python
@mcp_tool(description="Ingest a large dataset")
async def ingest(self, file_path: str, ctx: McpToolContext) -> str:
    rows = await load_rows(file_path)
    total = len(rows)

    for i, row in enumerate(rows):
        if ctx.cancel_requested.is_set():
            return f"Cancelled after {i} rows"

        await process(row)
        await ctx.report_progress(i + 1, total, f"Row {i + 1}/{total}")

    return f"Ingested {total} rows"
```

!!! tip "Cooperative cancellation"
    Pair `report_progress` with `ctx.cancel_requested` (see
    [Cancellation](#cancellation)) for long-running tools that should be
    interruptible.

---

## Roots from the connected client

When the peer advertises the MCP `roots` capability, `ctx.list_roots()` retrieves
its current roots as typed `Root` values. Roots are untrusted context, not filesystem
permissions. Resolve paths, enforce tenant boundaries, and authorize every operation
independently; never treat a returned URI as permission to read or write that location.

```python
roots = await ctx.list_roots()
for root in roots:
    # Use only as a hint for an independently-authorized workspace lookup.
    await audit_workspace_hint(root.uri, root.name)
```

It raises `McpRootsNotAvailable` if the transport cannot make server-to-client
requests or the client did not advertise roots.

---

## Logging to client

`McpToolContext` provides eight logging methods that map to MCP log levels. Log
messages are delivered to the client as `notifications/message` JSON-RPC
notifications in real time. Each MCP severity is also mapped to Python logging
(`debug` 10, `info` 20, `notice` 25, `warning` 30, `error` 40,
`critical` 50, `alert` 60, `emergency` 70). The original protocol severity
remains available as the log record's `mcp_level` attribute. If the active
transport has no client-notification channel, the message is still written to
Python logging and no MCP notification is attempted.

```python
await ctx.debug(msg, *args)
await ctx.info(msg, *args)
await ctx.notice(msg, *args)
await ctx.warning(msg, *args)
await ctx.error(msg, *args)
await ctx.critical(msg, *args)
```

All methods accept a `printf`-style format string and positional arguments — the
interpolation happens only if the client is listening at that level, so there is no
formatting overhead for suppressed messages.

```python
@mcp_tool(description="Run a database migration")
async def migrate(self, target_revision: str, ctx: McpToolContext) -> str:
    await ctx.info("Starting migration to %s", target_revision)

    try:
        result = await run_alembic(target_revision)
        await ctx.info("Migration complete: %d tables affected", result.tables)
        return result.summary
    except Exception as exc:
        await ctx.error("Migration failed: %s", exc)
        raise
```

### Controlling the client log level

Clients can request a minimum log level via `logging/setLevel`. The server respects
this and suppresses notifications below the requested level. You do not need to check
the level yourself.

```python
# The client sends:
# {"method": "logging/setLevel", "params": {"level": "warning"}}
#
# From that point on, ctx.debug() and ctx.info() calls are no-ops.
```

!!! note "Transport support"
    Log notifications are supported on all transports (WebSocket, Streamable HTTP,
    and SSE). On SSE they are delivered as server-sent events on the open SSE stream.

---

## Sampling (server-initiated LLM calls)

`ctx.sample()` lets the server ask the *client's* LLM to generate a response. This
is MCP's "sampling" capability — the client must advertise `{"sampling": {}}` in its
`ClientCapabilities` during the handshake, otherwise `ctx.sample()` raises
`McpSamplingNotAvailable`.

```python
result = await ctx.sample(
    messages,                      # list[SamplingMessage]
    model_preferences=None,        # ModelPreferences | None
    system_prompt=None,            # str | None
    max_tokens=1024,               # int
)
# result: CreateMessageResult
```

### Sampling policy and observability

Applications can pass a synchronous or asynchronous `policy` to inspect the
typed `CreateMessageParams` before the request is sent. Reject by returning
`False` or raising an application exception. Use it to cap `maxTokens`, allow-list
model preferences, and inspect permitted message content.

An optional `response_policy(result)` validates the typed `CreateMessageResult`
before it is returned to the tool. An optional `observer` receives `SamplingEvent`
values for requested, completed, rejected, and failed outcomes. Events contain counts, token limits, elapsed time,
model name and error type — **not prompt or response content**. Sampling is always
mediated by the connected MCP client; Lauren does not call a model provider directly.

```python
def allow_sampling(request) -> bool:
    return request.maxTokens <= 512 and approved_messages(request.messages)

async def record_sampling(event):
    metrics.increment("mcp.sampling", tags={"status": event.status})

def allow_response(result) -> bool:
    return result.model in APPROVED_MODELS

result = await ctx.sample(
    "Summarise this document",
    max_tokens=512,
    policy=allow_sampling,
    response_policy=allow_response,
    observer=record_sampling,
    timeout=30,
)
```

### Basic sampling

```python
from lauren_mcp import mcp_tool, McpToolContext
from lauren_mcp import SamplingMessage, TextContent

@mcp_tool(description="Summarise text using the client's LLM")
async def summarise(self, text: str, ctx: McpToolContext) -> str:
    result = await ctx.sample(
        messages=[
            SamplingMessage(
                role="user",
                content=TextContent(type="text", text=f"Summarise:\n\n{text}"),
            )
        ],
        max_tokens=256,
    )
    # result.content is a content block or a list of them; `result.text` joins
    # the text blocks (and is "" for image-only replies).
    return result.text
```

A `SamplingMessage.content` may also be a list of content blocks — text, image,
audio, tool use or tool result — matching the schema's
`SamplingMessageContentBlock | SamplingMessageContentBlock[]`:

```python
messages = [
    SamplingMessage(
        role="user",
        content=[
            TextContent(text="What is in this image?"),
            ImageContent(data=base64_png, mimeType="image/png"),
        ],
    )
]
```

The same union is accepted in a `CreateMessageResult`, so a client that answers
with several blocks does not crash `ctx.sample()`.

To continue an agentic loop, send the model's `ToolUseContent` back with a
`ToolResultContent` in a user-role message:

```python
from lauren_mcp import SamplingMessage, TextContent, ToolResultContent, ToolUseContent

messages.append(
    SamplingMessage(role="assistant", content=ToolUseContent(id="c1", name="lookup", input={}))
)
messages.append(
    SamplingMessage(
        role="user",
        content=ToolResultContent(
            tool_use_id="c1",
            content=[TextContent(text="42")],
            structured_content={"answer": 42},   # optional
            is_error=False,
        ),
    )
)
```

`ToolResultContent` keeps the Python attribute names `tool_use_id` / `is_error`
snake_case, but serialises to the schema's camelCase (`toolUseId`, `isError`,
`structuredContent`).  `from_dict()` also accepts the old snake_case spelling for
compatibility, so fixtures and peers that predate the fix keep working.

### Elicitation policies, validation and privacy

`ctx.elicit()` accepts an optional `policy(message, schema)` callback, a
`validator(content)` callback, and a timeout. The generated JSON Schema is
validated against accepted response content before the application validator runs.
Decline and cancel are returned as typed `ElicitResult.action` values; malformed
actions and malformed accepted content raise validation errors.

Use elicitation only for the minimum non-sensitive information needed to complete
the task. Do not request passwords, API keys, access tokens, recovery codes, or
other credentials. Use a dedicated authentication or secret-management flow instead.

```python
result = await ctx.elicit(
    "Which report format should I use?",
    Literal["pdf", "csv"],
    policy=lambda message, schema: "credential" not in message.lower(),
    validator=lambda content: content.get("value") in {"pdf", "csv"},
    timeout=60,
)
if result.action != "accept":
    return "No format selected."
```

### Agentic loops

For multi-step tasks where the LLM may call tools, use the extended form:

```python
result = await ctx.sample(
    messages,
    tools=tool_list,               # list[ToolSchema] — tools the LLM may call
    tool_choice="auto",            # "auto" | "any" | "none" | specific tool name
    max_tool_iterations=10,        # guard against infinite loops (default: 5)
    max_tokens=2048,
)
```

The framework automatically executes tool calls returned by the LLM, appends the
results to the conversation, and re-samples until the model produces a final
non-tool-call response or `max_tool_iterations` is reached.

!!! warning "Transport requirement"
    `ctx.sample()` requires a **bidirectional** transport — WebSocket or
    Streamable HTTP. Calling it on an SSE connection raises
    `McpSamplingNotAvailable` because SSE is server-to-client only; the server
    cannot issue a request to the client.

```python
from lauren_mcp import McpSamplingNotAvailable

@mcp_tool()
async def llm_powered_tool(self, prompt: str, ctx: McpToolContext) -> str:
    try:
        result = await ctx.sample(
            [SamplingMessage(role="user", content=TextContent(type="text", text=prompt))]
        )
        return result.content.text
    except McpSamplingNotAvailable:
        return "Sampling not available on this transport"
```

---

## Elicitation

Elicitation allows the server to pause a tool call and ask the *user* (via the
client) for additional structured input. The client must advertise
`{"elicitation": {}}` in its capabilities; otherwise `ctx.elicit()` raises
`McpElicitationNotAvailable`.

### `ctx.elicit(message, response_type)`

```python
result = await ctx.elicit(message, response_type)
# result: ElicitResult
# result.action: "accept" | "decline" | "cancel"
# result.data: the parsed value, or None if declined/cancelled
```

The `response_type` determines the JSON schema sent to the client and the Python
type of `result.data`.

#### Supported response types

=== "`None` — confirmation only"

    ```python
    result = await ctx.elicit("Are you sure you want to delete all records?")
    if result.action != "accept":
        return "Cancelled"
    ```

=== "`str` — free text"

    ```python
    result = await ctx.elicit("Enter a project name:", str)
    if result.action == "accept":
        project_name = result.data   # str
    ```

=== "`bool` — boolean toggle"

    ```python
    result = await ctx.elicit("Enable verbose logging?", bool)
    verbose = result.action == "accept" and result.data
    ```

=== "`int` — integer input"

    ```python
    result = await ctx.elicit("Maximum number of retries (0–10):", int)
    max_retries = result.data if result.action == "accept" else 3
    ```

=== "`list[str]` — multi-select"

    ```python
    result = await ctx.elicit("Select environments to deploy to:", list[str])
    if result.action == "accept":
        envs: list[str] = result.data
    ```

=== "`Literal` — enum choice"

    ```python
    from typing import Literal

    result = await ctx.elicit(
        "Choose log level:",
        Literal["debug", "info", "warning", "error"],
    )
    level = result.data if result.action == "accept" else "info"
    ```

=== "`dataclass` — structured form"

    ```python
    from dataclasses import dataclass

    @dataclass
    class DeployConfig:
        environment: str
        replicas: int
        dry_run: bool = False

    result = await ctx.elicit("Configure deployment:", DeployConfig)
    if result.action == "accept":
        cfg: DeployConfig = result.data
        await deploy(cfg.environment, cfg.replicas, cfg.dry_run)
    ```

=== "`TypedDict` — typed dict form"

    ```python
    from typing import TypedDict

    class SearchOptions(TypedDict):
        max_results: int
        include_archived: bool

    result = await ctx.elicit("Configure search:", SearchOptions)
    if result.action == "accept":
        opts: SearchOptions = result.data
    ```

=== "`BaseModel` — Pydantic model"

    ```python
    from pydantic import BaseModel, Field

    class BackupOptions(BaseModel):
        destination: str = Field(description="S3 bucket or local path")
        compress: bool = True
        retention_days: int = 30

    result = await ctx.elicit("Configure backup:", BackupOptions)
    if result.action == "accept":
        opts: BackupOptions = result.data
    ```

### `ctx.elicit_url(message, url)` — URL-based elicitation

For OAuth flows or any interaction that requires opening a URL in the user's browser,
use `ctx.elicit_url`. The client presents the URL to the user; the result contains
the response once the user completes the flow.

```python
result = await ctx.elicit_url(
    "Authenticate with GitHub to continue:",
    "https://github.com/login/oauth/authorize?client_id=…&state=…",
)
# result: UrlElicitResult
# result.action: "accept" | "cancel"
```

On the wire this is `elicitation/create` with `mode: "url"`, `message`, an
`elicitationId` (auto-generated as a UUID4 hex string when you do not pass one) and
`url` — the field names of the schema's `ElicitRequestURLParams`. It is distinct from
form elicitation, which sends `mode: "form"` with `requestedSchema` and no `url`. The
client must advertise `{"elicitation": {"url": {}}}` (the schema's spelling — `{}`
means form mode only); otherwise the call raises `McpUrlElicitationNotAvailable`.
Completion is asynchronous and out-of-band: an `action: "accept"` means the user
*consented*, not that the flow finished — signal that separately with
`ctx.notify_elicitation_complete()` and await `notifications/elicitation/complete`
on the client.

**With the bundled client**, pass `url_elicitation=True` alongside the handler, so it
declares `{"form": {}, "url": {}}` and will receive URL requests:

```python
from lauren_mcp import McpServer

async def handle_elicit(params: dict) -> dict:
    if params["mode"] == "url":
        open_in_browser(params["url"])       # url + elicitationId are present
        return {"action": "accept"}          # no content for URL mode
    # form mode: params["requestedSchema"]
    return {"action": "accept", "content": await prompt_user(params["requestedSchema"])}

client = McpServer.ws(url, elicitation_handler=handle_elicit, url_elicitation=True)
```

Without `url_elicitation=True` the client keeps declaring form-only `{}`, and this
call raises `McpUrlElicitationNotAvailable` rather than sending an unsupported mode.

```python
from lauren_mcp import McpUrlElicitationNotAvailable

@mcp_tool(description="Connect to GitHub")
async def connect_github(self, ctx: McpToolContext) -> str:
    auth_url = build_oauth_url()

    try:
        result = await ctx.elicit_url("Authenticate with GitHub:", auth_url)
    except McpUrlElicitationNotAvailable:
        return f"Please open: {auth_url}"

    if result.action != "accept":
        return "Authentication cancelled"

    # The out-of-band flow completes later; correlate it by elicitationId.
    return "Waiting for the browser flow to finish…"
```

!!! note "Elicitation vs sampling"
    - **Elicitation** asks the *human user* for input — the client shows a UI.
    - **Sampling** asks the *LLM* to generate a response — no human in the loop.

---

## Asking for input in both protocol eras (`request_input`)

`ctx.elicit()` and `ctx.sample()` send a request to the client while the tool is still
running. Peers on the `2026-07-28` protocol era cannot do that: there is no session and no
open channel, and the spec replaces the nested request with **multi round-trip requests**
(MRTR). The tool call *returns* a result with `resultType: "input_required"`, the client
gathers the answer and sends `tools/call` again, and the server resumes the tool.

`ctx.request_input()` is one call site for both eras:

```python
from lauren_mcp import McpToolContext, mcp_server, mcp_tool

@mcp_server("/mcp")
class Travel:
    @mcp_tool()
    async def book_flight(self, destination: str, ctx: McpToolContext) -> str:
        answer = await ctx.request_input(
            key="confirm",
            message=f"Confirm booking to {destination}?",
            schema={
                "type": "object",
                "properties": {"confirm": {"type": "boolean"}},
                "required": ["confirm"],
            },
        )
        return f"booked {destination}" if answer["confirm"] else "not booked"
```

| Peer | What happens at `request_input` |
|---|---|
| Legacy (`2024-11-05` to `2025-11-25`) | The same nested `elicitation/create` request `ctx.elicit()` sends; the call returns when the user answers. Nothing about this path changed. |
| Modern (`2026-07-28`) | The first run raises `McpInputRequired` and the call returns `input_required` with an `inputRequests` map and a signed `requestState`. No request is sent to the client. |

The first modern response looks like this (the field names follow the draft schema):

```json
{"resultType": "input_required",
 "inputRequests": {"confirm": {"method": "elicitation/create",
   "params": {"mode": "form", "message": "Confirm booking to LIS?",
              "requestedSchema": {"type": "object", "properties": {"confirm": {"type": "boolean"}},
                                  "required": ["confirm"]}}}},
 "requestState": "v1.eJytVAVT...9fQc.Zm9v..."}
```

The client retries `tools/call` with the same `name` and `arguments` plus `requestState`
(echoed verbatim) and `inputResponses`, a map keyed like `inputRequests` whose values are
the client's results, such as `{"action": "accept", "content": {"confirm": true}}`.

Rules to write tools by:

* **The tool is re-entered from the top on every round trip.** Code before `request_input`
  runs again, so keep it idempotent. Answers already given are returned immediately by
  the calls that asked for them.
* **`key` is the identity of a question.** It must be unique within the tool call and stable
  between runs. Asking twice builds a chain of round trips, one per unanswered key.
* **`data=` carries small JSON across the round trip** and is read back as `ctx.resume_data`.
* A declined or cancelled answer raises `McpInputDeclined` (`.key`, `.action`); uncaught, it
  is a normal tool error (`isError: true`).
* A modern client must have declared the `elicitation` capability in its per-request
  `_meta` envelope. If it did not, `request_input` raises `McpElicitationNotAvailable`
  (the server must not send a request the client did not declare).
* `McpInputRequired` is a `BaseException` on purpose: a blanket `except Exception` in a tool
  cannot swallow a resumption point. Do not catch it.
* `ctx.request_sample(key=..., messages=...)` is the sampling twin and returns a
  `CreateMessageResult`. `ctx.elicit()`, `ctx.sample()` and `ctx.elicit_url()` are unchanged and
  stay legacy-only.

### Several questions in one round trip (`request_inputs`)

Asking twice means two round trips: the tool returns `input_required`, the client
answers, the tool runs again, returns `input_required` for the second question, and so
on. When the questions are independent, collect them so the client answers them all in
one retry:

```python
answers = await ctx.request_inputs([
    {"key": "name", "message": "Your name?", "schema": NAME_SCHEMA},
    {"key": "city", "message": "Your city?", "schema": CITY_SCHEMA},
])
return f"{answers[0]['name']} / {answers[1]['city']}"
```

On a modern peer every question still unanswered is returned together in a single
`input_required` result, and a partial answer re-asks only the keys that are missing.
On a legacy peer this is the same loop of nested `elicitation/create` requests that
calling `request_input` twice would produce — nothing changes on the wire there.

### `requestState` is attacker-controlled

The token is `v1.<zlib JSON>.<HMAC-SHA256>`. The server verifies the signature before it
looks inside, and rejects a token that was issued for a different tool, for different
`arguments`, or more than 300 seconds ago. Any such failure is JSON-RPC `-32602` with
`data.field == "requestState"`, never a silent success. The body is limited to 4096 bytes.

The token is **integrity-protected, not encrypted** and not single-use: do not put secrets
in `data=`, and enforce one-time semantics yourself where you need them. Signing needs a
secret:

* One process: nothing to do (a random secret is generated).
* Several processes: set `LAUREN_MCP_MRTR_SECRET` to the same value everywhere, or pass
  `McpServerModule.for_root(Server, mrtr_codec=MrtrStateCodec(secret=..., max_age=120))`.
  Without a shared secret a retry that lands on another worker is rejected with
  "requestState signature mismatch".

### Driving the loop from a client

```python
from lauren_mcp import call_tool_with_mrtr

async def on_input(key: str, request: dict) -> dict:
    # request == {"method": "elicitation/create", "params": {...}}
    return {"action": "accept", "content": {"confirm": True}}

result = await call_tool_with_mrtr(client, "book_flight", {"destination": "LIS"},
                                   on_input=on_input, max_rounds=4)
```

`max_rounds` is a hard stop (`McpMrtrRoundLimit`). The bundled clients still perform the
legacy `initialize` handshake, so this driver is for a client that talks to a modern server
(`call_tool` accepts `request_state=` and `input_responses=` for the retries).

---

## Cancellation

`ctx.cancel_requested` is an `asyncio.Event` that is set when the **client** sends a
`notifications/cancelled` notification (`params.requestId`, optional `params.reason`)
for the current request. The server never sends cancellation. It is accepted on all
three server transports (WebSocket, stdio and Streamable HTTP) and is read while the
call is still running, so a cancel arriving 200 ms into a long tool is observed at
about 200 ms.

On a cancel the server, in this order: sets `ctx.cancel_requested`, records
`ctx.cancel_reason` (the client's `reason`, or `None`), then cancels the tool's
`asyncio` task. No response is written for a cancelled request, and `initialize`
cannot be cancelled. Tools should poll the event at natural checkpoints to exit
cleanly rather than being killed mid-operation.

!!! note "Legacy alias"
    The non-MCP name `$/cancelRequest` (with `params.id`) is still accepted for
    one minor release and logs a warning. Send `notifications/cancelled`.

!!! warning "Synchronous code cannot be preempted"
    The event is set and the task is cancelled, but a blocking synchronous call
    inside a tool keeps running until it returns.

```python
@mcp_tool(description="Process a large file line by line")
async def process_file(self, path: str, ctx: McpToolContext) -> str:
    lines = await read_lines(path)
    processed = 0

    for line in lines:
        if ctx.cancel_requested.is_set():
            await ctx.warning("Cancelled after %d lines: %s", processed, ctx.cancel_reason)
            return f"Partial result: processed {processed} lines"

        await process_line(line)
        processed += 1

        if processed % 100 == 0:
            await ctx.report_progress(processed, len(lines))

    return f"Done: {processed} lines"
```

!!! tip "Long-running async operations"
    For tools that `await` long operations, check `cancel_requested` before
    each `await`. You can also use `asyncio.wait` with the event to
    implement a timeout-or-cancel pattern:

    ```python
    import asyncio

    done, _ = await asyncio.wait(
        [asyncio.ensure_future(heavy_operation())],
        return_when=asyncio.FIRST_COMPLETED,
    )
    # If cancel_requested fires before the task, handle it here.
    ```

---

## Lifespan context

`ctx.lifespan_context` is the dictionary yielded by the `@mcp_lifespan()` async
generator. It is populated once at server startup and shared across all tool calls.
Use it to share expensive resources like database connections, HTTP sessions, or
ML models.

```python
from contextlib import asynccontextmanager
from lauren_mcp import mcp_server, mcp_tool, mcp_lifespan, McpToolContext

@mcp_server(path="/ml")
class MlServer:

    @mcp_lifespan()
    @asynccontextmanager
    async def lifespan(self):
        # Startup — load the model once
        model = await load_model("bert-base")
        yield {"model": model}
        # Shutdown — release resources
        await model.close()

    @mcp_tool(description="Embed text using BERT")
    async def embed(self, text: str, ctx: McpToolContext) -> list[float]:
        model = ctx.lifespan_context["model"]
        return await model.encode(text)
```

!!! note "Availability"
    `ctx.lifespan_context` is an empty dict `{}` if no `@mcp_lifespan()` method is
    defined on the server class.

---

## Full example

The following example combines progress, logging, elicitation, and cancellation
in a single tool:

```python
from dataclasses import dataclass
from lauren_mcp import mcp_server, mcp_tool, McpToolContext

@dataclass
class ExportOptions:
    format: str       # "csv" | "json" | "parquet"
    compress: bool = False
    max_rows: int = 10_000

@mcp_server(path="/data")
class DataServer:

    @mcp_tool(description="Export a table to a file")
    async def export_table(
        self,
        table: str,
        destination: str,
        ctx: McpToolContext,
    ) -> str:
        # 1. Ask the user for export options
        result = await ctx.elicit("Configure export:", ExportOptions)
        if result.action != "accept":
            return "Export cancelled"

        opts: ExportOptions = result.data
        await ctx.info(
            "Exporting %s as %s (compress=%s, max_rows=%d)",
            table, opts.format, opts.compress, opts.max_rows,
        )

        # 2. Fetch rows with cooperative cancellation
        rows = await fetch_rows(table, limit=opts.max_rows)
        total = len(rows)

        for i, batch in enumerate(chunk(rows, size=500)):
            if ctx.cancel_requested.is_set():
                await ctx.warning("Export cancelled at batch %d/%d", i, total // 500)
                return f"Partial export: {i * 500} rows written"

            await write_batch(destination, batch, opts.format, opts.compress)
            await ctx.report_progress(min((i + 1) * 500, total), total)

        await ctx.info("Export complete: %d rows → %s", total, destination)
        return f"Exported {total} rows to {destination}"
```
