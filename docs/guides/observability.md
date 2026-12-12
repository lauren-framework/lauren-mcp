# Observability

`lauren-mcp` emits OpenTelemetry traces and metrics that follow the MCP
semantic conventions published in the OpenTelemetry GenAI registry. The
integration is optional and inert when the SDK is absent: installing the plain
package changes nothing.

```bash
pip install "lauren-mcp[otel]"     # opentelemetry-api only
```

A tracer/meter provider must still be configured by your application (for
example with `opentelemetry-sdk`); `lauren-mcp` never configures exporters or
sampling.

## Enabling instrumentation

Server-side tracing is enabled per module:

```python
from lauren_mcp import McpServerModule

app_module = McpServerModule.for_root(
    McpServer,
    instrument_otel=True,   # default: auto-detect when opentelemetry-api is installed
    otel_semconv="dual",    # "legacy" | "dual" | "stable"
)
```

`instrument_otel` is unchanged: `True` forces instrumentation, `False`
disables it, and `None` (the default) auto-detects the installed package.

## Semconv migration modes

The attribute names changed once and the old names are kept for one release.
`otel_semconv` (or the `LAUREN_MCP_OTEL_SEMCONV` environment variable, which the
kwarg overrides) selects what is emitted:

| Mode | Emits | Use |
|---|---|---|
| `legacy` | pre-migration names only, `mcp.<method>` span names, `INTERNAL` kind | escape hatch for one release |
| `dual` *(default)* | both name sets, canonical span name, `SERVER` kind | migration window |
| `stable` | canonical names only | steady state |

The plan: `1.1.0` defaults to `dual` (both spellings on every span),
`1.2.0` makes `stable` the default, and `1.3.0` removes `legacy` and `dual`.

## Span attributes

Every server span carries:

| Attribute | Value | Cardinality |
|---|---|---|
| `mcp.method.name` | JSON-RPC method, e.g. `tools/call` | ~20 |
| `mcp.protocol.version` | negotiated/best-known MCP revision | 4 |
| `lauren_mcp.request.id` | JSON-RPC request id (string) | unbounded, spans only |
| `error.type` | exception class or `INTERNAL_ERROR`, on failure only | low |

`tools/call` adds `mcp.tool.name`, `resources/read` adds `mcp.resource.uri`,
and `prompts/get` adds `mcp.prompt.name`. No session attribute is ever emitted:
sessions are both deprecated in the convention and removed from the modern
protocol.

Server spans are `SERVER` kind and named `<method> <target>`
(`tools/call get_weather`, `resources/read file:///tmp/a`), or just the method
when there is no target (`tools/list`).

### Legacy names (removed in 1.3.0)

| Old | Canonical |
|---|---|
| `mcp.method` | `mcp.method.name` |
| `mcp.tool_name` | `mcp.tool.name` |
| `mcp.request_id` | `lauren_mcp.request.id` |
| span name `mcp.tools/call` | span name `tools/call <name>` |

If you have dashboards on `mcp.method`, rename them before 1.3.0. If you filter
by span name, use `span.name LIKE 'tools/call %'`.

## Client spans and the duration metric

The remote and stdio clients produce a `CLIENT` span named `<method> <target>`
for each outbound request, and record one observation on the
`mcp.client.operation.duration` histogram (unit: seconds) per transport call.

Only a fixed allow-list of labels is recorded:

`mcp.method.name`, `mcp.tool.name`, `mcp.protocol.version`, `error.type`,
`server.address`, `server.port`.

A request id, session id, resource URI or error message is a span attribute at
most — never a metric label. With 20 methods, N tools, 4 protocol versions and
2 error types the histogram is bounded at `160·N` series by the tool catalogue,
not by traffic.

## Trace propagation

Inbound W3C `traceparent`/`tracestate` is read from, in order:

1. `params._meta` in the JSON-RPC envelope (works over stdio and any transport);
2. the transport carrier — HTTP headers for Streamable HTTP and SSE, the
   WebSocket handshake headers for WS.

The server span becomes a child of the caller's span. Outbound, the Streamable
HTTP, SSE and WebSocket clients inject the current context into request headers;
the WebSocket client carries it in the `initialize` frame's `_meta` (a WS
upgrade happens once, so per-request headers are not available).

### stdio `_meta` caveat

stdio has no header channel, so context rides in `params._meta`. Two
consequences: the context is **per-request** (there is no connection-level
context across a pipe), and it is **visible to the server process**. A trace id
is not a credential — do not treat it as one.

## A manual check

```bash
curl -s -X POST http://127.0.0.1:8000/mcp/ \
  -H 'content-type: application/json' \
  -H 'accept: application/json, text/event-stream' \
  -H 'traceparent: 00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'
```

With a configured exporter, the resulting span has trace id
`4bf92f3577b34da6a3ce929d0e0e4736`.
