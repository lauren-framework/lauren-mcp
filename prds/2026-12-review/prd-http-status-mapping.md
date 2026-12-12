# PRD: map JSON-RPC errors onto the HTTP statuses the spec requires

**Status:** open · **Found by:** external review, 2026-12-12 · **Severity:** P2

## Problem

Streamable HTTP returns `200 OK` for several responses the spec says must carry a
different status.

| Case | Spec | Ours |
|---|---|---|
| `HeaderMismatchError` (-32020) | `400 Bad Request` | `400` ✅ (header path only) |
| `MissingRequiredClientCapability` (-32021) | `400 Bad Request` | **`200`** |
| `UnsupportedProtocolVersion` (-32022, body-derived) | `400 Bad Request` | **`200`** |
| Unknown method over HTTP | `404 Not Found` with `-32601` | **`200`** |

Confirmed by reproduction: a modern elicitation call with no `elicitation` capability
returns `{"error": {"code": -32021, ...}}` with `HTTP 200`.

The header-derived paths already map correctly; only responses produced *inside* the
dispatcher — after routing — miss the mapping, because `_streamable.py:608` returns
`_json_response(response.to_json())` with the default status.

## Goals

1. One place that maps a `JsonRpcErrorResponse` to an HTTP status.
2. Applies to every HTTP path (POST JSON, POST SSE, and the stateless sessionless routes).
3. Does not change legacy behaviour where the spec is silent.

## Design

```python
_HTTP_STATUS = {
    McpErrorCode.HEADER_MISMATCH: 400,
    McpErrorCode.MISSING_REQUIRED_CLIENT_CAPABILITY: 400,
    McpErrorCode.UNSUPPORTED_PROTOCOL_VERSION: 400,
}
# A 404 is for an unknown method only on the modern HTTP transport.
```

`status_for(response: JsonRpcResponse | JsonRpcErrorResponse) -> int` sits beside
`_json_response` and is used by every return in the Streamable controller. It keys on
`error.code`, defaults to `200` for a success and `200` for an error code the spec does
not pin (JSON-RPC is transport-agnostic about those).

The `404` case is the awkward one: it applies to a method the server does not implement,
which the dispatcher currently answers with `-32601` and `200`. `status_for` maps
`METHOD_NOT_FOUND` to `404` **only** on Streamable HTTP, never stdio or WebSocket.

## Acceptance criteria

- [ ] `-32021` over Streamable HTTP returns status `400`.
- [ ] A body-derived `-32022` returns `400`.
- [ ] An unknown method over Streamable HTTP returns `404` with `-32601`.
- [ ] `-32020` still returns `400` (no regression in the header path).
- [ ] A `-32602` for bad arguments still returns `200` (the spec does not pin it).
- [ ] Legacy sessioned HTTP is unchanged.
- [ ] stdio and WebSocket responses are unchanged (no status exists there).
- [ ] `tests/integration/test_http_status_mapping.py`.
- [ ] Conformance scenarios `modern/status-400-missing-capability`,
      `modern/status-404-unknown-method`, both `pins = "spec"`.

## Open question

Whether a JSON-RPC error inside an SSE stream can carry a status at all — the stream has
already returned `200` by the time the error is written. The PRD distinguishes a
*response* (status applies) from a *frame within a stream* (status cannot apply), and only
guarantees the former.
