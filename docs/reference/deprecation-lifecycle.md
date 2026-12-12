# Feature lifecycle

Every MCP feature lauren-mcp implements, its lifecycle state, and what
replaces it. This page is generated from `lauren_mcp.lifecycle`; the block
below is checked in and refreshed by `scripts/generate_deprecation_table.py`.

<!-- BEGIN GENERATED: lifecycle -->
Features deprecated by MCP `2026-07-28` keep working for at least 12 months; the earliest any may be removed is `2027-07-28`, and none is scheduled.

| Feature | Status | Deprecated in | Removed in | Replacement | Evidence |
|---|---|---|---|---|---|
| `completion` | active | — | not scheduled | — | — |
| `elicitation` | deprecated | 2026-07-28 | not scheduled | MRTR (input_required + requestState) | E-26 |
| `logging.setLevel` | deprecated | 2026-07-28 | not scheduled | per-request _meta.logLevel | E-22, E-24 |
| `prompts` | active | — | not scheduled | — | — |
| `resources` | active | — | not scheduled | subscriptions/listen for the notification half (E-23) | E-23 |
| `roots` | deprecated | 2026-07-28 | not scheduled | client-provided cwd hints | E-24, E-26 |
| `sampling` | deprecated | 2026-07-28 | not scheduled | MRTR (input_required + requestState) | E-26 |
| `tools` | active | — | not scheduled | — | — |
| `transport.http_sse` | deprecated | 2026-07-28 | not scheduled | Streamable HTTP | E-20, E-28 |
| `transport.sse_resumption` | deprecated | 2026-07-28 | not scheduled | none — resumability is not in Streamable HTTP | E-23, E-28 |
| `transport.streamable_http` | active | — | not scheduled | sessions removed — see prd-sessionless-http-transport.md | E-20 |
<!-- END GENERATED: lifecycle -->
