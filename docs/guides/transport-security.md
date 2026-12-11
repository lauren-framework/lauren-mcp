# Transport security

Browsers can be tricked into talking to a server on your machine: a page on
`https://evil.example` that re-resolves to `127.0.0.1` can `POST` to your local
MCP endpoint (DNS rebinding), or open a WebSocket to it from another site. The
MCP Streamable HTTP specification therefore requires servers to validate the
`Origin` header.

`McpServerModule.for_root` attaches `McpTransportSecurityGuard` to **every**
generated transport controller (WebSocket, SSE, Streamable HTTP) by default.

## Defaults (`transport_security="auto"`)

| Check | Rule |
|---|---|
| `Host` (all methods, WS handshake) | must be loopback (`localhost`, `127.0.0.1`, `[::1]`, any port). A request with no `Host` header is accepted: browsers always send one. |
| `Origin` (all methods, WS handshake) | if present, its host must be loopback. No `Origin` (non-browser clients) is accepted. |
| `Content-Type` (POST) | media type must be exactly `application/json` (parameters such as `charset` are fine; `application/jsonp` is not). |

Local development (`http://localhost:8000`, your editor, the lauren-mcp client,
MCP Inspector on `localhost`) keeps working with no configuration.

## Configuring

```python
from lauren_mcp import McpServerModule, TransportSecuritySettings

McpServerModule.for_root(
    ChatServer,
    transport="streamable",
    transport_security=TransportSecuritySettings(
        allowed_hosts=["mcp.example.com", "mcp.example.com:*"],
        allowed_origins=["https://app.example.com"],
    ),
)
```

- `allowed_hosts` -- accepted `Host` values; `"host:*"` allows any port.
- `allowed_origins` -- accepted `Origin` values. When non-empty it is
  **authoritative**: only listed origins pass (there is no fallback to
  `allowed_hosts`). When empty, an origin passes if its host passes the host
  rule.
- Behind a reverse proxy, make the proxy forward the public host
  (`proxy_set_header Host $host;`) and list it in `allowed_hosts`.
  `X-Forwarded-Host` is deliberately not trusted.

## Modes and opt-out

| Value | Effect |
|---|---|
| `"auto"` (default), `True` | enforce with the safe defaults above |
| `TransportSecuritySettings(...)` | enforce your settings |
| `"warn"` | log `would reject ...` but never block -- use it to find the right allow-list before enforcing |
| `False` / `None` | **opt out**: no guard is attached and a warning is logged at startup |

A startup `INFO` line names the effective allow-lists.

## WebSocket

The guard runs before `ws.accept()`. `mcp_ws_controller(..., require_origin=True)`
additionally rejects handshakes without an `Origin` header; it defaults to
`False` because non-browser clients (including lauren-mcp's own) send none.

## Toolset digest: noticing a changed tool set

A host approves a tool set once, then wants to know if it changes. Every
`tools/list` result carries `_meta["lauren-mcp/toolsetDigest"]`, a `sha256:` over the
name, title, description, schemas, annotations and tags. Registration order does not
change it; a changed description does.

- `notifications/tools/list_changed` carries the new digest and, when it changed, the
  previous one (`lauren-mcp/previousToolsetDigest`).
- A field mutated on a live tool object is caught on the next `tools/list`, which emits
  the same notice before answering.
- A client pins it:

```python
client = McpServer.streamable_http(url, pin_toolset_digest="sha256:…")
# "tofu" trusts the first digest and calls on_toolset_change when it later differs;
# a fixed digest raises McpToolsetDigestMismatch instead.
```

- For gateways that cannot parse JSON-RPC, opt in to a plain `GET` route:

```python
McpServerModule.for_root(Server, transport="streamable",
                         toolset_digest_path="/mcp/toolset-digest")
# GET /mcp/toolset-digest -> {"digest": "sha256:…", "toolCount": 4}
```

The digest is an integrity comparison, not a signature: it shows the set changed, not
who changed it.

## Untrusted servers (client hardening)

The client bounds what a hostile server can do: a `request_timeout` (default 30 s)
instead of an unbounded wait, an `8 MiB` response cap, and no cross-origin redirect —
a same-origin `307`/`308` (trailing slash) is still followed, a cross-host one raises
`McpUntrustedRedirectError` rather than forwarding the `Authorization` header.
`serverInfo.instructions` is returned untouched and must never be treated as an
instruction.

## Upgrading

If a deployment behind a proxy starts returning `403`, add its public host to
`allowed_hosts`, or set `transport_security="warn"` for one release while you
find out which `Host`/`Origin` values clients actually send.

This guard is CSRF / DNS-rebinding defence, not authentication.

## Testing

Lauren's in-process `TestClient` sends `Host: testserver`, which the default
(loopback-only) allow-list rejects with `403`. Use
`TestClient(app, base_url="http://localhost")`, add `"testserver"` to
`allowed_hosts`, or build the test app with `transport_security=False`.
