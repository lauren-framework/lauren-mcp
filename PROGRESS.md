# MCP Landscape 2026-11 - implementation progress

**As of:** 2026-11-29, `main` at `f7ab47b` (`Tests`, `Lint`, `Docs` all green).
**Plan:** [`prds/2026-11-landscape/README.md`](./prds/2026-11-landscape/README.md) sections 2 and 5. Order and scope were set in the prioritisation
on the same day: defects first, then the modern-era core, then reach.
**Rule for this file:** it records what is merged, what is open and what is known to be missing. A
number here that disagrees with `docs/reference/conformance.md` or a PR is a bug in this file.

## 1. Done (merged to `main`)

| PRD | Issue | PR | Scope landed | Issue state |
|---|---|---|---|---|
| #5 cancellation | #65 | #86 | `notifications/cancelled` on WS, stdio and Streamable HTTP; `$/cancelRequest` kept as a legacy alias | closed by PR |
| #6 transport security | #66 | #87 | Host/Origin guard attached by default on WS, SSE and Streamable HTTP, `for_root(transport_security=)` | **open**: toolset digest, client pinning, client hardening not done |
| #15 conformance CI | #75 | #88, #92 | harness, `lmcp conformance`, recorded baseline, expected-failures ratchet; #92 fixed `tools-call-error`, `resources-read-text`, `prompts-list` | closed by PR |
| #19 packaging | #79 | #85 | extras fixed, `otel` extra, `SECURITY.md`, CHANGELOG | **open**: typing sweep, new CI jobs, `license-files`, compatibility doc |
| #1 dual-era core | #61 | #90 | era model, per-request era, sessionless modern path, `for_root(protocol_eras=)` | **open** |
| #2 `server/discover` | #62 | #94 | `server/discover`, `_meta` envelope, `RequestMeta` | **open** |
| #3 result envelope | #63 | #96 | `resultType`, `ttlMs`, `cacheScope`, `CachePolicy`, client list cache | **open**: see section 3 |
| #4 MRTR | #64 | #98 | `input_required` for `tools/call`, signed `requestState`, `call_tool_with_mrtr` | **open**: first slice only |
| #9 sessionless HTTP | #69 | #101 | `for_root(stateless_http=True)`, `event_store=`, 4xx fixes, scale-out tests | **open** |
| #10 OAuth | #70 | #99 | RFC 8707 resource indicators, audience enforcement, CIMD fetch | **open**: see section 3 |
| #13 JSON Schema | #73 | #100 | 2020-12 dialect finalizer, recursive-model fix, `schema_policy`, validation modes | **open** |

Housekeeping merged alongside: #84 agent git workflow, #89 user override of the do-not-merge rule,
#93 decorator convention, #95 convention enforced in code (`@mcp_lifespan()` is now a factory; bare
use of any decorator raises `TypeError`), #97 docs cleanup, #81 the PRDs themselves.

## 2. In progress

| PRD | Issue | State |
|---|---|---|
| #11 `subscriptions/listen` | #71 | an agent is building it on `feat/71-subscriptions-listen`; no PR yet |

Open PR not from this plan: #82 (`feat/47-health-readiness`). Untouched.

## 3. Known gaps and risks in what is merged

- **Modern-era field names are unverified against a tagged schema.** `server/discover`, `resultType`
  `"complete"`, `ttlMs`, `cacheScope` and the MRTR shapes follow the PRDs, EVIDENCE and the *draft*
  spec; none was checked against a published `2026-07-28` schema. Treat them as provisional.
- **MRTR `requestState` secret.** Without `LAUREN_MCP_MRTR_SECRET` or `for_root(mrtr_codec=)` each
  process uses a random secret, so a restart or a second replica invalidates in-flight retries.
  `stateless_http=True` logs a warning. Refusing to boot without a secret is an open PRD question.
- **Cancellation is process-local and keyed by request id only.** A cancel sent to another replica is a
  silent no-op, and two clients using the same id can cancel each other's call. Needs a per-client
  scoping design. Not started.
- **OAuth.** Only HS256 shared-secret verification ships (no RS256/JWKS, to avoid a dependency).
  Enforcement covers Streamable HTTP only. Verifier chains, introspection and subject binding are
  absent. Not tested against a real authorization server. Review `OAuthSettings` and the verifier
  before a release: it merged without human review.
- **Result envelope is only half wired.** The bundled clients never send the modern `_meta`, so they
  never receive `ttlMs`. `resources/templates/list` has no server method, so its policy entry is
  inert. Closing this is PRD #7.
- **Schema.** Every emitted tool schema now carries `$schema`: visible to clients. OpenAPI-derived and
  proxied tool schemas pass through unchanged. No server-level `schema_policy` yet.
- **Reclassified conformance scenario.** `legacy/http-no-session-rejected` moved from debt to pass in
  #101 on a reading of the spec ("SHOULD answer 400"). Worth a second look.
- **Breaking changes shipped:** bare `@mcp_lifespan` raises `TypeError`; the transport-security default
  returns 403 to non-loopback hosts until `allowed_hosts` is set; `initialize` returns -32601 for modern
  peers; tool exceptions now return `isError` results instead of -32603.
- **Third runtime dependency.** `jsonschema>=4.20` is a hard dependency, which contradicts the
  "two runtime dependencies" claim. Decision pending.
- **Other:** `-> ToolOutput` annotated tools are rejected for lacking `structuredContent` (#91); a
  missing or mistyped tool argument comes back as an `isError` result, not -32602; DELETE on a legacy
  session does not evict `InMemoryEventStore` events.

## 4. Conformance (local harness, `lmcp conformance --era all`)

| Point in time | Scenarios | Pass | Debt | Fail |
|---|--:|--:|--:|--:|
| #88 baseline | 13 | 11 | 2 | 0 |
| after #94 | 20 | 19 | 1 | 0 |
| after #96 | 29 | 28 | 1 | 0 |
| after #98 | 36 | 35 | 1 | 0 |
| after #101 | 46 | 46 | 0 | 0 |

Official suite `@modelcontextprotocol/conformance` 0.1.16, server mode: 22 of 32 at the baseline,
26 of 32 after #92. The six remaining failures need a client round-trip fixture (logging, progress,
sampling, elicitation x3). The official suite has no modern-era scenarios, so the modern numbers above
measure only what this repo emits against our reading of the draft spec. It runs in CI only on a
`conformance` label, a manual dispatch or weekly; it is not a PR check.

## 5. Remaining plan

In order:

1. **#11 `subscriptions/listen`** (in progress).
2. **#7 client parity**: modern `_meta`, `ttlMs` consumption and an MRTR round-trip through the bundled
   clients; closes the half-wired envelope and the untested bundled-client path.
3. **Cancellation scoping** (new item, from the #101 review).
4. **Finish #4**: `prompts/get`, `resources/read`, several `inputRequests` per round, proxy forwarding.
5. **Finish #6**: toolset digest, client pinning, client hardening.
6. **#18 OTel semantic conventions**, **#17 registry publishing**, **#16 host profiles**, **#8**
   trimmed to a generated deprecation table.
7. **Finish #19** (typing sweep, CI jobs) and #1, #3, #10, #13 leftovers listed in section 3.

Deferred: **#12 tasks extension**, **#14 tool presentation budget**, **#20 inspector tooling**.

## 6. Working agreement

Every change goes through a feature branch in a git worktree, a PR to `main` and a green CI; see the
"Git workflow for agents" section of `AGENTS.md` and `CLAUDE.md`. Decorators follow the convention in
the same files. Agents never merge; merging is done by the user or by a session the user has told to.
