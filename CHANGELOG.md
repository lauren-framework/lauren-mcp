# Changelog

All notable changes to `lauren-mcp` will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

### Changed — documentation moved to https://mcp.lauren.uvwx.ai

- The README, `llms.txt`, both `llms-full.txt` copies, `pyproject.toml`'s Documentation
  URL and `mkdocs.yml`'s `site_url` now name the live documentation site instead of the
  retired `lauren-framework.github.io/lauren-mcp` host. The README's doc links point at
  the site's versioned URLs (`/docs/2.1.0/<page>`), which replace mkdocs' path layout.
- `website/src/site.config.ts` sets `siteUrl`, so canonical links and Open Graph URLs are
  absolute instead of falling back to `http://localhost:3000`.
- The README's protocol badge read `2025-11-25`; it reads `2026-07-28`, the revision the
  library actually defaults to since the modern era was promoted.

### Changed — `2026-07-28` is now the default protocol revision

- `LATEST` is `"2026-07-28"`. The modern era was fully implemented but never promoted:
  `server/discover`, the `resultType` result envelope (with `ttlMs`/`cacheScope` on the
  cacheable list methods and `resources/read`), `subscriptions/listen`, sessionless
  transport and MRTR had all shipped, while the version comment still described them as
  missing.
- New `LEGACY_LATEST = "2025-11-25"`. A legacy client and the `initialize` handshake now
  pin it instead of `LATEST`, so a legacy peer is never offered a modern revision and an
  unknown revision still falls back to the newest *legacy* one.
- The bundled clients keep `era="legacy"` as their default; pass `era="modern"` (or
  `protocol_version="2026-07-28"`) to speak the modern dialect.

### Added — documentation website

- A Next.js documentation site under `website/`: version-tagged docs at
  `/docs/<version>/<page>`, copy-as-markdown on every page, and an MCP endpoint at
  `/api/mcp` that serves the same documentation to agents. `docs/site/` holds the eight
  pages the site renders; `docs/` stays mkdocs' source.
- JSON-LD structured data (`Organization`, `WebSite`, `SoftwareLibrary`, `TechArticle`,
  `BreadcrumbList`, `FAQPage`), an answer-engine-aware `robots.txt`, and `llms-full.txt`
  alongside `llms.txt`.
- README gains 44 badges; `pyproject.toml` keywords and classifiers are expanded for
  discovery on PyPI.

### Fixed

- Doc descriptions were empty when a page's h1 was followed directly by a section
  heading; the parser now skips headings and reads the first prose paragraph.
- `mobile-nav` and `use-mobile` no longer call `setState` synchronously in an effect.

### Added

- **Lauren dependency injection on `@mcp_server` classes is now covered by
  tests.** `tests/integration/test_di_on_mcp_server.py` pins down what injection
  guarantees: a constructor dependency is the same singleton object across tool
  calls, a DI-resolved guards denial surfaces as `FORBIDDEN`, an injected service
  and `McpToolContext` coexist in one signature (with the context absent from the
  JSON schema), a missing provider raises `MissingProviderError` at startup, and a
  singleton depending on a `TRANSIENT` provider is rejected with
  `DIScopeViolationError`. No behaviour changed; the guarantees were already
  implemented and are now asserted.

- **`Implementation` carries `description` and `websiteUrl`.** The `2025-11-25`
  schema's `Implementation` defines both; we modelled only `name`, `version` and
  `icons`, so a server could not describe itself. `Implementation` gains
  `description: str | None` and `websiteUrl: str | None`, plus a `to_dict()` that
  emits each only when set. `McpServerModule.for_root(server_info=...)` passes them
  through to `initialize`'s `serverInfo`, to `server/discover`, and (because the
  schema permits the full `Implementation` under `ResultMetaObject`) to
  `_meta["io.modelcontextprotocol/serverInfo"]` on modern results. The bundled
  clients send them in `clientInfo` (legacy handshake and modern `_meta`), and
  `client.server_info` exposes every field a peer sent.

- **Content blocks carry `annotations`.** `TextContent`, `ImageContent`,
  `AudioContent` and `EmbeddedResource` gain an optional `annotations:
  ResourceAnnotations`, emitted only when set. This lets a tool mark a block for the
  `"user"` or `"assistant"` audience, rank its `priority`, or timestamp it with
  `lastModified`. `ResourceAnnotations` itself gains `lastModified` (ISO 8601), so
  the one `Annotations` type is complete for resources and content blocks alike.
  The field round-trips through `tools/call`, `sampling/createMessage` and prompt
  messages.

- **`ToolAnnotations.title`.** The schema's `ToolAnnotations` starts with an
  optional `title`; our frozen dataclass rejected it. `ToolAnnotations(title=...)`
  now constructs and `to_dict()` emits `title` before the hint fields, omitting it
  when `None`. Clients use it as the tool's display name, ahead of `name`.

- **The bundled clients now request tasks, so `@mcp_tool(task=True)` no longer blocks.**
  A task is created only when the client sends `params.task` *and* advertises
  `capabilities.tasks`; the server honoured that since the tasks-negotiation fix, but no
  `McpServer.*` client ever sent it. Every client now advertises `capabilities.tasks`
  (`{"list": {}, "cancel": {}}`, plus the `io.modelcontextprotocol/tasks` extension) by
  default, and gains the tasks API on `McpClientProtocol`:
  `call_tool_with_task(name, arguments, *, ttl=None)` returns a `Task` handle when the
  server created one or the ordinary `CallToolResult` when it did not;
  `list_tasks()`, `get_task(task_id)`, `cancel_task(task_id)` and
  `get_task_result(task_id)`. `get_task_result` returns the original request's payload
  **unwrapped** (`GetTaskPayloadResult` matches the original result type), so a
  `tools/call` task yields its `CallToolResult`, not a wrapper. `Task` is a new public
  type with `.terminal` and `Task.from_wire`. The declaration is opt-out via
  `tasks=False` on any factory. A tool without `task=True` ignores the request and
  returns its ordinary result.

- **`Resource.size` is modelled and advertised.** The `2025-11-25` `Resource` type
  carries an optional `size` (contents in bytes) that a host uses to decide whether
  to fetch a resource at all; it was not emitted. `ResourceSchema` gains `size`, and
  `@mcp_resource(..., size=...)` sets it; `resources/list` emits `size` when known and
  omits it otherwise. `FileResource` derives it from one `stat` at construction time
  (never on the list path) unless `size=` is passed; `DirectoryResource` and
  `HttpResource` leave it unset. Clients populate `ResourceSchema.size` from the list.

- **Modern results carry `_meta["io.modelcontextprotocol/serverInfo"]`.** The
  `2026-07-28` spec says a server SHOULD name itself in every result's `_meta`, under
  the same key `server/discover` already uses. `stamp_result` now merges that
  `{name, version}` into every modern result, keeping any `_meta` the handler already
  set (and never over-writing a handler's own `serverInfo`). It is on by default; opt
  out with `McpServerModule.for_root(..., advertise_server_info=False)`. Legacy
  results are byte-identical.

- **The bundled client can declare URL-mode elicitation.** A client built with an
  `elicitation_handler` used to advertise `{"elicitation": {}}` in `initialize`, and
  per the schema an empty object means *form mode only*. The server-side gate added in
  #147 correctly refuses URL elicitation to such a client, so `ctx.elicit_url()` was
  unreachable end to end through `lauren-mcp`'s own clients. All four factories (and
  `McpStdioClient` / the remote client constructors) accept `url_elicitation=True`,
  which advertises the schema's `{"elicitation": {"form": {}, "url": {}}}`. It is
  opt-in: a handler that can render a form cannot necessarily open a browser and track
  the out-of-band flow, and the spec says a server MUST NOT send a mode the client did
  not declare, so the default stays form-only.
  The `elicitation_handler` now always receives `mode` (`"form"` or `"url"`) in its
  params, so it can branch without re-deriving the mode; URL requests arrive with
  `url` and `elicitationId`. A URL answer is normalised to `{"action": "accept" |
  "cancel"}` with no `content`, and a URL request that still arrives at a client which
  did not declare `url` is answered `{"action": "cancel"}` instead of being dispatched.

- **`ResourceLink` modelled less than `Resource`, so a linked resource lost its
  audience and size.** The spec declares `ResourceLink extends Resource`, but the type
  carried only `uri`/`name`/`description`/`mimeType`. It now also declares — and
  `to_dict()` emits when set — `title`, `icons`, `size` (contents in bytes) and
  `annotations` (`ResourceAnnotations`, the existing type used by `ResourceSchema`), so
  a host can tell a link's audience/priority and whether fetching it is worthwhile.
  `ResourceLink` gains `to_dict()`/`from_dict()`, and the server's tool-result content
  coercion now serialises a `ResourceLink` through it instead of falling back to a text
  block. The bundled clients also now populate `title`, `icons` and `annotations` on
  `ResourceSchema` from `resources/list` (they already read `size`). A unit test asserts
  every `ResourceSchema` field is declared by `ResourceLink`, so an "extends" type that
  models less than its parent fails loudly.

### Fixed

- **`ToolResultContent` put snake_case keys on the wire.** `to_dict()` emitted
  `tool_use_id` and `is_error` where the `2025-11-25` schema requires `toolUseId` and
  `isError`, so a conforming peer reading a tool result inside a sampling message saw
  neither — corrupting the agentic loop it was meant to continue. It now emits
  `toolUseId` and `isError`, and models the schema's optional `structuredContent`
  (`structured_content`), emitted only when set. `from_dict()` accepts both spellings,
  preferring camelCase, so existing peers and fixtures keep parsing; the snake_case
  spelling is never emitted. Python attribute names are unchanged.

- **`tools/list` did not advertise `execution.taskSupport`, so a conforming client
  could not discover which tools run as tasks.** The wire `Tool` interface carries an
  optional `execution: {taskSupport: "forbidden" | "optional" | "required"}`, and the
  documented default when it is absent is `"forbidden"`. A `@mcp_tool(task=True)` tool
  now emits `"execution": {"taskSupport": "optional"}` — it *may* run as a task but does
  not require one, so `"required"` would be false for a peer that did not negotiate.
  Plain tools omit `execution` entirely (the spec default, and a smaller record). A new
  `task_required=True` keyword (implies `task=True`) emits `"required"` and refuses a
  `tools/call` that will not run as a task (no `params.task`, or no negotiated
  task-augmented `tools/call`) with `-32021`
  (`requiredCapabilities.tasks.requests.tools.call`) instead of a blocking call.
  `ToolExecution` is a new frozen wire type (`to_dict()` / `from_dict()`), exported from
  `lauren_mcp`; the bundled clients parse `execution` off `tools/list`, and
  `lmcp inspect` prints it.

- **`CreateMessageParams` was missing the schema's `tools` and `toolChoice`, and
  `SamplingMessage` crashed on a list of content blocks.** `CreateMessageParams` now
  carries `tools` and `toolChoice` as real fields that `to_dict()` serialises (and
  omits when `None`), replacing the hand-patched wire dict in `ctx.sample()` — the
  bytes on the wire are unchanged for a call that passes no tools. `SamplingMessage`
  and `CreateMessageResult` now accept `content` as a single content block or a list
  of them (`SamplingMessageContentBlock | SamplingMessageContentBlock[]`); a
  `SamplingMessage` with list content serialises instead of raising
  `AttributeError: 'list' object has no attribute 'data'`, and a client that answers
  `sampling/createMessage` with a list no longer crashes the server.
  `CreateMessageResult.text` joins the text blocks of a list.

- **Task `ttl` was advertised but never enforced.** `TaskRecord.ttl_ms` reached the
  wire (`Task.ttl`) and nothing expired it, so a record outlived its promised retention
  and `InMemoryTaskStore` grew without bound on a long-lived server. Expiry now matches
  the spec: once `ttl_ms` elapses from creation the record is deleted, so `tasks/get`,
  `tasks/cancel` and `tasks/result` answer `-32602` ("no such task"), `tasks/list`
  omits it, and the memory is reclaimed. A tombstone was rejected because the schema's
  `TaskStatus` union has no `expired` member; deletion is the only wire-consistent
  option. Expiry is checked on access and swept on every `submit`. `ttl: null` (or
  `ttl_ms=None`) is unlimited. `TaskManager` gains an injectable clock
  (`TaskManager(now=callable)`) so tests need not sleep.

- **Streamable HTTP answered `200 OK` for errors the schema pins to another status.**
  A `MissingRequiredClientCapabilityError` (-32021) or a body-derived
  `UnsupportedProtocolVersionError` (-32022) now returns `400`, and a request for an
  unimplemented method returns `404` with `-32601`, instead of all three arriving as
  `200`. `HeaderMismatchError` (-32020) still returns `400`; `INVALID_PARAMS` (-32602)
  still returns `200`, because the schema does not pin it. One table,
  `status_for()` in `_server/_streamable.py`, is used by every whole-response return on
  the transport (sessionless and legacy sessioned POST JSON, a refused
  `subscriptions/listen`). stdio and WebSocket are unchanged; so is a JSON-RPC error
  written as a frame inside an already-open SSE stream, whose status was decided when the
  stream opened. The Streamable HTTP client now reads the JSON-RPC body of a `4xx` so it
  surfaces the error code (`-32021`, `-32601`, ...) instead of a generic `HTTP 400`.

- **`resources/read` omitted the cache fields `CacheableResult` requires.**
  `ReadResourceResult extends CacheableResult`, so a `2026-07-28` peer must receive
  `ttlMs` and `cacheScope`; a read returned `{"contents": [...], "resultType":
  "complete"}` with neither, because only the list methods were stamped. A read is now
  cacheable: with no policy declared it advertises `ttlMs: 0` / `cacheScope:
  "private"` (per-caller body, "do not cache"), and `@mcp_server(cache=...)` /
  `McpServerModule.for_root(cache=...)` reach it — the latter also accepts a
  `{"resources/read": CachePolicy(...)}` mapping. Legacy results are unchanged.
  Pinned by the `modern/resources-read-cache-fields` conformance scenarios.

- **Templated resources were advertised as concrete resources, and
  `resources/templates/list` did not exist.** `resources/list` emitted
  `{"uri": "memory://conversations/{conversation_id}"}`; `Resource.uri` must be a
  concrete URI, so a client rendered a resource it could not read. Templated
  resources are now served by the (previously `-32601`) `resources/templates/list`
  as `{"resourceTemplates": [{"uriTemplate": ..., "name": ...}]}`, unrendered;
  `resources/read` still resolves a rendered URI against the template. `resources/list`
  is unchanged for a server with no templates, and `resources/templates/list` returns
  `{"resourceTemplates": []}` there. Both eras answer the method.
  **Behaviour change:** a templated URI is no longer listed by `resources/list`; read
  it from `resources/templates/list` instead.
  Covered by the `legacy/resources-templates-list` spec-pinned conformance scenario.

- **Tasks are now negotiated the way the spec says.** `tools/call` gated task mode on
  the `2026-07-28` extension map (`clientCapabilities.extensions["io.modelcontextprotocol/tasks"]`)
  and ignored `params.task`, so a conforming `2025-11-25` client declaring
  `capabilities.tasks` received a plain `CallToolResult`, while a client that declared
  the extension and sent nothing got a task it never asked for.
  `TaskManager.negotiated_for(caps, request_type)` now reads, in order,
  `capabilities.tasks.requests[type]` → `capabilities.tasks` → the extension map →
  `False`; a task is created only when `params.task` (`TaskMetadata`) is present and
  task support for `tools/call` was negotiated. `@mcp_tool(task=True)` remains the
  author's declaration that a tool *may* run as a task.
- **`TaskMetadata.ttl` reaches `TaskRecord.ttl_ms`** and is emitted as the `Task`'s
  required `ttl` on the `tools/call` handle and on `tasks/get`.
- **`capabilities.tasks` is advertised** (`{"list": {}, "cancel": {}, "requests":
  {"tools": {"call": {}}}}`) in `initialize` and `server/discover` when a task-aware
  tool exists; the extension map is still advertised for peers that only speak it.
- New `pins = "spec"` conformance scenarios
  (`legacy/tasks-request-returns-handle`, `legacy/tasks-no-params-task-blocks`,
  `legacy/tasks-requests-omits-tools-blocks`); the scenario runner can now declare
  client `capabilities` at `initialize`.

## [2.1.0] — 2026-12-12

Twelve PRs of spec-conformance work, found by testing against the published MCP schemas
(`2025-11-25` and `2026-07-28`) instead of against our own documentation. Several of
these made a feature unusable with a conforming peer.

### Fixed — messages a peer could not read

- **Tasks returned our internal record, not the spec's `Task`.** `tasks/get`,
  `tasks/cancel`, `tasks/list`, `tasks/result` and the `tools/call` handle used `state`
  instead of `status`, epoch floats instead of ISO-8601 `createdAt`/`lastUpdatedAt`, and
  `error` instead of `statusMessage`. Nothing a spec-compliant client received could be
  parsed. `revision` and `tool` remain as additive fields.
- **`server/discover` sent `protocolVersions`**, which the schema calls
  `supportedVersions` — so our own `era="auto"` client, and every other, read nothing.
  It also omitted `ttlMs`/`cacheScope`, which `DiscoverResult extends CacheableResult`
  requires.
- **`elicitation/create` never sent `mode`** (`"form"` / `"url"`, the schema's
  discriminator between the two parameter types) and the URL variant sent `requestedUrl`
  where the schema says `url`.
- **`subscriptions/listen`'s acknowledgment** was the one result a modern peer received
  without `resultType`, which the schema says servers MUST include.

### Fixed — capabilities and errors

- **URL elicitation was unreachable.** We looked for a `urlElicitation` sub-capability;
  the spec declares `{"elicitation": {"form": {}, "url": {}}}`. No conforming client
  could satisfy our check.
- **A missing client capability returned `isError: true`.** The spec defines
  `MissingRequiredClientCapabilityError` (-32021) carrying `requiredCapabilities`, and
  its own example is elicitation. `McpElicitationNotAvailable`,
  `McpUrlElicitationNotAvailable` and `McpSamplingNotAvailable` now carry the capability
  they need and reach the peer as -32021.
- **Header errors used `-32602`.** The schema defines `HEADER_MISMATCH` (-32020) and
  `UNSUPPORTED_PROTOCOL_VERSION` (-32022); a client branching on the code could not
  distinguish "wrong header" from "bad argument".

### Added

- **`notifications/elicitation/complete`** — the only way a client learns an
  out-of-band URL flow actually finished (`action: "accept"` means consent, not
  completion). `ctx.notify_elicitation_complete()`, and `on_elicitation_complete()` on
  the client.
- **`notifications/tasks/status`** — `TaskManager.submit(on_change=...)` fires after
  every transition; the client routes it via `on_task_status()`.
- **`Icon` metadata** — `icons` on `Implementation`, `Tool`, `Resource`, `Prompt` and
  `@mcp_tool(icons=...)`. Nothing modelled it before, so a server could not advertise an
  icon.
- **`URLElicitationRequiredError`** (-32042) in `McpErrorCode`.

### Fixed — public surface

- **`mcp_completion` and `McpSamplingLoopError` were documented but not exported**;
  `from lauren_mcp import ...` raised `ImportError`. Both exported, with a test that
  walks README, `docs/` and `skills/` for package-root imports and asserts each resolves.
- **The four `McpServer` factories hid fourteen feature parameters** behind
  `**feature_kwargs`, so `help()`, IDEs and type checkers saw none of `era=`, `roots=`,
  `sampling_handler=` and the rest that every doc example passes. Now explicit.

### Added — coverage

- `tests/integration/test_elicitation_conformance.py` — both elicitation modes against
  the schema.
- `tests/integration/test_result_shapes_conformance.py` — every result method's required
  members and `resultType`, against a real server.
- `tests/integration/test_live_spec_end_to_end.py` — one full modern-era session:
  discover, list, an MRTR round trip, a task, a subscription stream.
- `tests/unit/test_public_export_imports.py` — documented imports must resolve.
- The conformance harness's legacy scenarios can now assert a JSON-RPC error; before,
  only a successful reply could be checked.

## [2.0.2] — 2026-12-12

Closes out the `2026-11` landscape programme: all 196 acceptance criteria across its
twenty PRDs now verify, and every linked issue (#61–#80) is closed.

### Fixed

- **`mcp-session-id` was not redacted in `--transcript`.** The inspector PRD requires
  it; the sensitive-key set omitted it, so a session id was printed. Now redacted,
  alongside `authorization`, `cookie` and token/secret claims, covered by
  `tests/unit/test_inspect_transcript_redaction.py` in both directions.
- **`guides/json-schema.md` was unreachable on the website.** The page existed and was
  in the search index but had no nav entry, so it could only be reached by guessing the
  URL. Added to `mkdocs.yml`; a docs test now fails when a page is not navigable.

### Added

- `lauren_mcp._mcp_version.MODERN_LATEST` — the name the discovery work uses for the
  newest modern revision, as an alias of `MODERN`.

### Documentation

- `prds/2026-11-landscape/_research/inspector-surface.md` settles `U-01` against
  `@modelcontextprotocol/inspector@2.16.0`: fourteen rows pairing Inspector's actual
  CLI surface with the `lmcp inspect` equivalent and its source line. Three
  capabilities are recorded as absent rather than glossed — the `--load-*` load-testing
  flags (a PRD §3 non-goal), `--task-id`, and the OAuth flow flags.
- The PRD index records the programme as complete.

## [2.0.1] — 2026-12-12

### Fixed

- **Extension negotiation leaked between peers.** `ExtensionRegistry` is a dispatcher
  singleton, but an extension declaration rides on the per-request `_meta` envelope.
  Once one client declared `io.modelcontextprotocol/tasks`, the `tasks/*` methods
  stayed routable for every later client that declared nothing, so an unnegotiated
  peer got the handler's `-32602` instead of `-32601` with `notSupported`. The peer
  view is now replaced on every request, and an absent declaration clears the previous
  one. Regression test: `test_negotiation_does_not_leak_between_peers`.
- **`lmcp inspect` execution gate.** `--allow-exec` was demanded for any local target,
  so no scenario could exit 0. It now follows the documented rule: the command line
  may name a file (the operator's own instruction); a scenario naming one needs
  `--allow-exec`. Exit codes are 0 pass, 1 assertion, 2 command-bearing, 3 file target
  without opt-in, as documented.
- **`lmcp hosts`** printed a `jetbrains — no profile` line unconditionally, so the
  matrix read as eleven hosts. It appears only under `--include-unverified`.

### Added

- `lmcp inspect --presentation --host <id>` renders the catalogue in the mode that
  host would receive (a deferring host gets the compact record).
- `examples/demo_server.py` and `examples/scenarios/*.json`: the reference server and
  the four scenario fixtures the CLI documentation and tests refer to.

### Documentation

- All eight `skills/*/SKILL.md` files cover the 2.0 feature set: `subscriptions/listen`,
  `server/discover`, MRTR, the tasks extension, presentation, host profiles and client
  eras, with the rules that are easy to get wrong (exception handlers do not wrap task
  execution; `TestClient`'s `http://testserver` default meets loopback-only transport
  security).
- `docs/guides/{decorators,mcp-client,tool-context}.md` and `docs/reference/cli.md`
  document presentation, tasks, `request_inputs`, `listen()` and the host and registry
  commands.

## [2.0.0] — 2026-12-12

This release completes the implementation of all twenty PRDs in the
`2026-11` MCP landscape plan: the modern (`2026-07-28`) era end to end, the
legacy-era repairs, the conformance harness, and the ecosystem tooling.

### Breaking changes

- **`mcp_lifespan` is a decorator factory.** Bare `@mcp_lifespan` raises `TypeError`;
  write `@mcp_lifespan()`.
- **Every decorator rejects bare use.** `@mcp_tool`, `@mcp_resource`, `@mcp_prompt`,
  `@mcp_completion` and `@mcp_server` used without a call raise `TypeError` instead of
  misreading the decorated function as an argument.
- **`@mcp_server` no longer applies `@injectable`.** It attaches metadata only;
  `for_root()` applies the injectable.
- **Transport security is on by default.** A non-loopback `Host` gets `403` until
  `allowed_hosts` is set; `transport_security="warn"` and `False` exist for migration.
- **Tool exceptions return an `isError` result**, not `-32603`.
- **A modern peer calling `initialize` gets `-32601`**: the handshake was removed in
  `2026-07-28`.
- **The client sends the modern `_meta` envelope** once a connection negotiates
  `2026-07-28`; legacy connections are byte-identical. `era=` defaults to `"legacy"`,
  so traffic to a 2025 server does not change unless asked.

### Modern era (`2026-07-28`)

- **Dual-era core**: per-request era resolution, sessionless modern HTTP,
  `for_root(protocol_eras=)`.
- **`server/discover`** and the per-request `_meta` envelope.
- **Result envelope**: `resultType`, `ttlMs`, `cacheScope`, with list caching.
- **Multi round-trip requests**: `input_required` for `tools/call`, `prompts/get` and
  `resources/read`; several questions in one round trip via `ctx.request_inputs()`;
  method-bound, signed `requestState`; proxied servers forward the envelope.
- **`subscriptions/listen`**: one long-lived stream multiplexing resource, list and log
  changes, bounded queues and a drop policy.
- **Sessionless Streamable HTTP**: no session is read, minted or required.
- **Tasks extension**: `@mcp_tool(task=True)` returns a handle; `tasks/get`,
  `tasks/list`, `tasks/cancel`, `tasks/result`; honest in-process durability.
- **Client parity**: cancellation, `era=` selection with `server/discover`,
  `discover()`, `Last-Event-ID`, modern `_meta`, bundled-client MRTR round trip.

### Legacy-era repairs

- **Cancellation** on WS, stdio, Streamable HTTP and SSE, scoped to the connection that
  sent the request so two clients sharing an id cannot cancel each other.
- **Transport security**: Host/Origin guard on by default; toolset digest with client
  pinning; untrusted-server hardening (bounded timeout, response cap, same-origin-only
  redirect).
- **OAuth**: RFC 8707 resource indicators, audience enforcement, CIMD,
  `JwksTokenVerifier` (RS256/ES256 behind the `jwt` extra), verifier chains and subject
  binding.
- **JSON Schema 2020-12 alignment** for emitted schemas.

### Tooling and ecosystem

- **Presentation budget**: `summarise=`/`max_tokens=`/`verbatim=`, `PresentationPolicy`,
  compact projection, per-tool digests, output clamping.
- **Host compatibility profiles**: ten evidenced hosts, `lmcp hosts`, `lmcp init`, and
  subtract-only capability degradation.
- **MCP Registry publishing**: `server.json` derivation and validation,
  `lmcp registry-init` / `registry-validate`.
- **OpenTelemetry** spans and metrics aligned with the MCP semantic conventions.
- **Deprecation lifecycle**: `lauren_mcp.lifecycle`, once-per-process warnings, a
  generated table, `lmcp inspect --features`.
- **Inspector**: `lmcp inspect` prints schemas, emits a versioned JSON document, runs
  scenario files with an exit-code contract, records/diffs, and shows a redacted
  transcript.
- **Packaging and typing**: `TypeVar`-bound decorators, `tests/typing/` checked under
  `mypy --strict`, and CI jobs for the dependency floor, ceiling, prereleases, extras,
  typing and wheel contents.

### Python support

- Python 3.15 is supported; 3.11 through 3.15 are tested.


### Added

- `lmcp inspect` is a developer tool rather than a lister (PRD #20): it prints each
  tool's `inputSchema`, resource `uri`/`mimeType` and prompt arguments; `--json`
  emits a versioned document (`schemaVersion: 1`) on stdout with logs on stderr;
  `--call NAME --args JSON` invokes one tool and `--raw` prints the envelope
  unchanged; `--script` runs a JSON scenario with assertions and a stable exit-code
  contract (0 pass, 1 assertion, 2 refused, 3 local target needs `--allow-exec`);
  `--record`/`--diff` capture and replay a scenario; and nothing spawns a local
  server without `--allow-exec`.

- Budget-aware tool presentation (PRD #14): `@mcp_tool(summarise=, max_tokens=,
  verbatim=, always_load=)` and a server-level `PresentationPolicy`. `compact` mode
  emits name, title, a one-sentence summary, tags, annotations and the validation
  subset of the schema — no prose, no `outputSchema` — for hosts that defer and
  search; `full` mode caps each description at `description_max_tokens`. `verbatim`
  tools are never rewritten. Mode selection is request `_meta` hint > policy >
  `LAUREN_MCP_PRESENTATION`, since no MCP capability describes deferral.
  `tools/list` `_meta` gains `lauren-mcp/toolset` (digest, count, bytes, estTokens,
  mode, policy) and per-tool digests; `tools/call` output over `output_max_tokens`
  is cut with a marker naming shown/total bytes and the payload digest, never cutting
  binary blocks. Token counts are estimated at `chars/3.6` and injectable;
  `lmcp inspect --presentation` shows the bytes a host would receive.
- `TokenVerifierChain` (PRD #10): try several token verifiers in order, so an issuer
  or algorithm migration does not need a flag day. The first verifier that
  authenticates the token wins; one that raises a non-`TokenRejected` error is treated
  as unavailable for that token rather than deciding for every request. Sync and async
  verifiers both work, and audience/expiry/scope/subject are still checked afterwards.
- Subject binding (PRD #10): `ResourcePolicy(require_subject=True)` rejects a token
  with no `sub`, and `subject_binding=(claim, expected_for)` additionally requires
  that claim to match the value derived from the authenticated subject for this
  request, so a valid token issued for another tenant is refused.

- `JwksTokenVerifier` (PRD #10): RS256/ES256 token verification against a JWKS
  document, for deployments whose authorization server signs asymmetrically. It is
  available behind the new `jwt` extra (`cryptography`), so the runtime dependencies
  stay `lauren`/`anyio`/`jsonschema`; without the extra its constructor raises
  `ImportError` rather than silently doing nothing. It accepts only RS256 (RSA >=
  2048) and ES256 (P-256), selects the key by `kid` and rejects an unknown one,
  verifies the signature before parsing the payload, requires an https `jwks_uri`,
  and caches the key set for `max_age` seconds. Audience, expiry and scope are still
  checked by `check_claims`, so the verifier cannot skip them.

- Generic extension negotiation and the `io.modelcontextprotocol/tasks` extension
  (PRD #12): both capability objects gain `extensions`, and `@mcp_tool(task=True)`
  returns `{"task": {"taskId", "state"}}` immediately when the peer declared the
  extension, running the tool off the request path. `tasks/get` polls,
  `tasks/list` enumerates (the post-session re-discovery path), `tasks/cancel` is
  idempotent and `tasks/result` returns the content. A client that did not
  negotiate falls back to today's blocking call with no envelope change; calling a
  `tasks/*` method without the extension is `-32601` with `data.notSupported`, so it
  is distinguishable from a typo. Failures are recorded as `state: "failed"` rather
  than left hanging. `TaskManager(store=...)` accepts any `TaskStore`; the default
  in-memory store survives a drop and a client restart within the process, not a
  process restart. No new runtime dependency.

- OpenTelemetry semantic-convention alignment (PRD #18, refs #78). Spans now carry
  the canonical `mcp.*` attributes (`mcp.method.name`, `mcp.tool.name`,
  `mcp.protocol.version`, `mcp.resource.uri`, `mcp.prompt.name`) plus the
  namespaced `lauren_mcp.request.id`; server spans are `SERVER` kind and named
  `<method> <target>`. Clients emit `CLIENT` spans and the
  `mcp.client.operation.duration` histogram (seconds) with an explicit label
  allow-list. Inbound `traceparent`/`tracestate` is read from `params._meta` or the
  transport headers over Streamable HTTP, SSE and WebSocket, and stdio context
  rides in `_meta`. `for_root(otel_semconv=...)` / `LAUREN_MCP_OTEL_SEMCONV`
  selects `"legacy"`, `"dual"` (default) or `"stable"`.
  **Migration:** dual emission keeps the old `mcp.method`, `mcp.tool_name` and
  `mcp.request_id` names working in 1.1.0; the span name changes to
  `tools/call <target>` (query `span.name LIKE 'tools/call %'`), and **the old
  attribute names are deprecated and will be removed in 1.3.0**.

- Feature lifecycle registry (PRD #8): `lauren_mcp.lifecycle` records every MCP
  feature lauren-mcp implements, whether it is active or deprecated by
  `2026-07-28`, and what replaces it. Six legacy mechanisms are deprecated and
  none is scheduled for removal — the spec's 12-month window puts the earliest at
  `2027-07-28`. Using `ctx.log` / `ctx.elicit` / `ctx.sample` (the legacy paths)
  warns once per process, as a `UserWarning` subclass so it is visible; silence it
  with `LAUREN_MCP_LIFECYCLE_WARNINGS=0`. `lmcp inspect --features` prints the
  table, and `docs/reference/deprecation-lifecycle.md` is generated from the
  registry by `scripts/generate_deprecation_table.py --check`, which `nox -s docs`
  runs and a test re-renders, so the page cannot drift.

- The bundled clients stamp the modern per-request `_meta` envelope
  (`io.modelcontextprotocol/protocolVersion`, `clientInfo` and, when configured,
  `clientCapabilities`) on every request once a connection has negotiated `2026-07-28`.
  Legacy connections are unchanged byte for byte. This is what makes the server's
  modern results (`resultType`, `ttlMs`, `subscriptions/listen`) reachable from
  `McpServer.stdio/ws/http/streamable`, and it completes the MRTR round trip through
  the bundled clients: `call_tool_with_mrtr` now works end to end against a modern
  server. A caller-supplied `_meta` is preserved, but the negotiated revision cannot
  be overridden.
- Toolset digest (PRD #6): every `tools/list` result carries
  `_meta["lauren-mcp/toolsetDigest"]`, a canonical `sha256:` over the name, title,
  description, input/output schemas, annotations and tags. `list_changed` notifications
  carry the new digest and the previous one; an in-place metadata edit is caught on the
  next list. Clients can pin the digest (`pin_toolset_digest=`, `"tofu"` or a fixed
  value) and raise `McpToolsetDigestMismatch`. Opt-in
  `for_root(toolset_digest_path=...)` serves `{"digest", "toolCount"}` over plain GET.
- Client hardening against untrusted servers (PRD #6): `request_timeout` (default 30 s)
  and `max_response_bytes` (8 MiB) on the Streamable HTTP client, and no cross-origin
  redirect — a same-origin `307`/`308` is followed, a cross-host one raises
  `McpUntrustedRedirectError` instead of forwarding credentials.

- Authorization hardening (PRD #10, refs #70): RFC 8707 resource indicators and CIMD.
  - Client: `ClientCredentialsProvider(resource=...)` and
    `McpServer.http/streamable_http(..., auth=, resource=)` send one canonicalised,
    repeated `resource` form field per resource (never space-joined) so the
    authorization server can bind the token. With no `resource` the token request is
    byte-identical to before. A provider binds once, before its first token request.
  - Server (opt-in): `OAuthSettings(verifier=..., resource_policy=ResourcePolicy(...))`,
    passed as `mcp_streamable_http_controller(oauth_settings=)` or
    `McpServerModule.for_root(oauth_settings=)`, enforces a bearer token on every `POST`,
    `GET` and `DELETE` of the Streamable HTTP endpoint, before the body is read: `aud` /
    `resource` must name this server exactly, `iss` must match when configured, `exp` /
    `nbf` are checked, `required_scopes` yield `403`. Rejections are `401` with an
    RFC 6750 `WWW-Authenticate` challenge whose `resource_metadata` comes from the policy.
    A token that names another resource is rejected even with `require_audience=False`.
    Stdlib-only `HmacTokenVerifier` (HS256 only, no `alg: none`, key >= 32 bytes) and a
    `TokenVerifier` protocol for your own. A verifier without a policy, or the reverse, is
    refused; enforcement with a ws/sse transport raises `ValueError`. With no verifier and
    policy the server behaves exactly as before.
  - `fetch_client_metadata()` / `CimdDocument` / `CimdError`: fetch and validate a Client ID
    Metadata Document (https only, same-origin redirects, 64 KiB cap, `client_id` must equal
    the URL, no shared-secret methods). Dynamic client registration is deprecated in
    `2026-07-28` and deliberately not implemented.
  - New public symbols: `OAuthSettings`, `ResourcePolicy`, `TokenVerifier`, `TokenRejected`,
    `HmacTokenVerifier`, `canonicalize_resource`, `ClientCredentialsProvider`,
    `fetch_client_metadata`, `CimdDocument`, `CimdError`. No new runtime dependency. See
    `docs/guides/authorization.md` for the threat model.

### Added (client parity, PRD #7, refs #67)

- Client-side cancellation (PRD #7). `client.cancel(request_id, reason=)` sends one
  `notifications/cancelled` and returns `False` for an unknown or already-cancelled id.
  Cancelling the task awaiting a request sends the same notification (unless
  `cancel_on_cancel=False`) and re-raises `asyncio.CancelledError` unchanged. `_request`
  now empties `_pending` on every path, so a cancelled request leaks no future and a late
  response is dropped silently. `McpRequestCancelled(McpCallError)` is exported.
- Era selection (PRD #7). `era=` on every factory: `"legacy"` (the default, byte-identical
  traffic), `"modern"` (`server/discover` probe, then `McpEraMismatch` if the server is not
  modern) or `"auto"` (probe, then fall back to the `initialize` handshake). `era` and
  `negotiated_era` are readable on every client. `protocol_version=` is validated against
  `SUPPORTED` and rejects an unknown revision.
- `server/discover` probe and `discover()` on all four transports. `McpEraMismatch(McpCallError)`
  is exported.
- The list cache consults `resultType`: only `"complete"` results are cached, so a
  `"partial"` or `"input_required"` answer cannot poison a list.
- `McpStreamableHttpClient` captures the SSE `id:` of push frames and sends
  `Last-Event-ID` when the GET channel reconnects, and sends the negotiated
  `mcp-protocol-version` once one is known.
- `tests/unit/test_client_parity_matrix.py` re-derives the PRD's parity matrix from the tree,
  so the table cannot rot; `test_client_transport_surface.py` pins the four-transport surface.

### Added (subscriptions/listen, PRD #11, refs #71)

- Multiplexed change notifications via `subscriptions/listen` (PRD #11). A modern peer POSTs
  the method with `Accept: text/event-stream` and receives one long-lived stream: the ack
  first, then the legacy notification methods (`notifications/resources/updated`,
  `notifications/{tools,resources,prompts}/list_changed`, `notifications/message`), each
  tagged with `params._meta` (`io.modelcontextprotocol/subscriptionId` and `lauren/listen`
  `{seq, dropped}`), then `event: end` or EOF.
  - `ListenConfig` (public) bounds each stream: `queue_frames` (256), `queue_bytes` (1 MiB),
    `drop_policy` (`drop_oldest` | `close`), `max_subscriptions` (64), `coalesce_ms`,
    `idle_timeout_s`, `max_streams`. Pass it as `McpServerModule.for_root(..., listen=)`.
  - `SubscriptionHub` now owns every subscription in the process and feeds both sinks: the
    legacy `ResourceSubscriptionManager` is a thin adapter over it, so a change raised in a
    tool reaches legacy subscribers and listen streams through one path. Legacy bytes are
    unchanged.
  - `McpStreamableHttpClient.listen(notifications=..., snapshot=, coalesce_ms=)` iterates the
    stream's frames, stops at `event: end`/EOF, and raises `McpCallError` on a JSON refusal.
  - A `2026-07-28` `GET` still answers `405` and now names this method as the replacement.
  - Legacy `resources/subscribe`, the GET push channel and `InMemoryEventStore` keep working
    for the deprecation window. No new runtime dependency.

### Security

- Documented that the server does not authenticate callers unless a verifier and resource
  policy are configured; the `.well-known` metadata alone enforces nothing.
- The token request never follows redirects, so the client secret cannot be forwarded to
  another host; a non-https token endpoint (other than loopback) logs a warning.

### Changed (authorization)

- `ClientCredentialsProvider` logs one `WARNING` at construction when `client_id` is not a
  URL (the dynamically-registered shape; DCR is deprecated in `2026-07-28`).

### Added (MRTR on prompts and resources, PRD #4, refs #64)

- `prompts/get` and `resources/read` now support multi round-trip requests, like
  `tools/call`. A prompt or resource method that takes a `McpToolContext` parameter can
  call `ctx.request_input(...)` / `ctx.request_sample(...)`; on a `2026-07-28` peer the
  result is `resultType: "input_required"` with a signed `requestState`, and the client
  retries the same method with `inputResponses`.
- The `requestState` token is now bound to the JSON-RPC method as well as the tool and
  its arguments: a `tools/call` token is refused (`-32602`) by `prompts/get`, and a token
  issued for one resource URI is refused by another.
- `McpResourceMeta` / `McpPromptMeta` gain `reads_context` and `context_param_name`, so a
  decorated resource or prompt is detected as taking a `McpToolContext`.
- Legacy peers are unchanged: a prompt or resource that takes a `McpToolContext` now gets
  one on a legacy request too, so `ctx.request_input(...)` falls back to the nested
  `elicitation/create` / `sampling/createMessage` request exactly as before. The
  interceptor path on `resources/read` handles `input_required` the same way the direct
  path does.

### Fixed (cancellation scoping)

- `notifications/cancelled` is now scoped to the connection that sent the request.
  Request ids are chosen by the peer, so two clients using `id: 1` could previously
  cancel each other's in-flight call on the same replica. The dispatcher keys in-flight
  state by `(request id, connection)`; the connection is the WS/Streamable session, or a
  synthetic shared key for stdio and sessionless HTTP (no session to scope to). A cancel
  that names an id in flight on another connection is now a no-op and returns `False`.
  `McpDispatcher.cancel()` / `was_peer_cancelled()` and `register_context()` take the
  connection key; existing two-argument calls keep their old behaviour only for the
  unscoped `None` key.

### Fixed (review follow-ups to #103–#106)

- **Legacy `resources/read` with a `McpToolContext` parameter no longer crashes.** The
  context was built only for modern peers, so a legacy read of such a resource raised
  `missing 1 required positional argument: 'ctx'` (-32603). It is now built for both eras,
  matching `prompts/get`; only the MRTR state is modern-only.
- SSE now accepts and forwards `notifications/cancelled`, scoped to the SSE session, and
  drops the response of a peer-cancelled request. Cancellation previously never worked on
  the SSE transport at all.
- `prompts/get` and `resources/read` now register their `McpToolContext` with the
  dispatcher, so `ctx.cancel_requested` works for them as it does for `tools/call`.
- Client `cancel()` records the id only after the frame is sent, so a failed send leaves
  the request cancellable; and `_cancelled_ids` is cleared across a stdio restart, where
  request ids restart at 0.
- `_settle_era` only reports `"modern"` when `server/discover` names a modern revision. A
  server whose `protocol_eras` narrows it to legacy still registers the method, so its
  presence alone proved nothing.
- Out-of-tree transports without `_cancel_on_cancel` no longer raise `AttributeError` from
  inside the cancellation handler.
- Dark-cache claim removed: the client's list cache honours `resultType`, but
  `resources/updated` invalidation was a no-op (nothing is cached per URI). The CHANGELOG
  no longer claims it.

### Added

- Python 3.15 is a supported runtime and a CI target. The classifiers, the nox
  `SUPPORTED_PYTHONS` list, the unit/integration and extras matrices, and the install
  docs all include it. `requires-python` stays `>=3.11`.

### Changed

- A `2026-07-28` peer calling `initialize` now gets `-32601` on every transport; the method
  was removed in that revision and answering it recreated the handshake it replaced. Legacy
  peers are unaffected. A modern `GET`/`DELETE` to Streamable HTTP is `405` instead of `400`.
- Conformance: `legacy/http-no-session-rejected` is now a spec-pinned `pass` (was `debt`).
  The 2025-11-25 transport says a server that requires a session SHOULD answer a request
  without one with `400`, which is what the default server does; the sessionless shape is the
  opt-in `stateless_http`.
- **Breaking:** `mcp_lifespan` is now a decorator factory like every other decorator.
  Bare `@mcp_lifespan` raises `TypeError`; write `@mcp_lifespan()`.
- Every decorator (`mcp_server`, `mcp_tool`, `mcp_resource`, `mcp_prompt`,
  `mcp_completion`, `mcp_lifespan`) now rejects bare use (`@mcp_tool` without a call)
  with a `TypeError` that names the correct form, instead of misreading the decorated
  function as a configuration argument.
- `@mcp_server` no longer applies `@injectable(scope=Scope.SINGLETON)` itself; it only
  attaches `McpServerMeta` and returns the class unchanged. `McpServerModule.for_root()`
  and `make_mount_binder()` apply it (unless the class already carries `@injectable`).

### Added

- Sessionless Streamable HTTP (PRD #9, first slice, refs #69). `McpServerModule.for_root(...,
  stateless_http=True)` serves legacy-era clients with no session too: `initialize` mints no
  `Mcp-Session-Id`, a stale one is ignored, `GET`/`DELETE` answer `405` with `Allow: POST`,
  and any replica can answer any request. Modern (`2026-07-28`) requests were already
  sessionless; they now also get `405` (not a session `400`) on `GET` and `DELETE`, and a
  `Mcp-Protocol-Version` header that names an unserved revision or contradicts `_meta` is a
  `400` (`-32602`, `error.data.supported`) on every sessionless request. `for_root` now takes
  `event_store=` (README and `llms.txt` already listed it, but it never existed); `EventStore`
  and `InMemoryEventStore` are exported. The pure `route_request()` decides sessionless vs
  sessioned for POST, GET and DELETE. Legacy sessioned requests behave exactly as before.
  Tests: two-process and in-process multi-replica suites (MRTR `requestState` resumed on a
  different replica; no sessions, in-flight entries or cancellations left behind).
- Conformance: 10 more local scenarios (7 modern, 3 legacy on a second `stateless_http`
  fixture server; new `kind = "http"` and `target = "stateless"`). Baseline 46 scenarios,
  46 pass, 0 debt.
- Multi round-trip requests for `tools/call` (PRD #4, part of #61, #64). A tool can ask for
  user input without a session or an open channel: on a `2026-07-28` peer
  `ctx.request_input(key=, message=, schema=, data=)` (and `ctx.request_sample(...)`) makes
  the call return `resultType: "input_required"` with `inputRequests` and a signed
  `requestState`; the client retries `tools/call` with `requestState` and `inputResponses`
  and the tool is re-entered from the top (`ctx.resume_data` carries `data=`). On a legacy
  peer the same call falls back to the nested `elicitation/create` /
  `sampling/createMessage` request, with bytes unchanged; `ctx.elicit()`, `ctx.sample()` and
  `ctx.elicit_url()` are untouched. `requestState` is HMAC-SHA256 signed and bound to the
  tool, a digest of the arguments and a TTL (default 300 s); a malformed, forged, expired or
  misdirected token is `-32602` naming `requestState`. New: `McpInputRequired`,
  `McpInputDeclined`, `MrtrStateCodec`, `McpServerModule.for_root(mrtr_codec=...)`,
  `LAUREN_MCP_MRTR_SECRET`. Client: `call_tool_with_mrtr` / `McpMrtrRoundLimit` and
  `call_tool(..., request_state=, input_responses=)`. Not covered yet: `prompts/get` and
  `resources/read`, batching several requests per round trip, roots, principal binding.
- Conformance: 7 local scenarios (6 modern, 1 legacy) for multi round-trip requests; new
  `kind = "mrtr"` runner step. Baseline 36 scenarios (35 pass, 1 debt).
- Result envelope and list-result caching (PRD #3, part of #61, #63). Every successful
  result sent to a `2026-07-28` peer carries `resultType: "complete"`; `tools/list`,
  `resources/list`, `resources/templates/list` and `prompts/list` also carry `ttlMs` and
  `cacheScope`. Shaped once in `McpDispatcher.dispatch`; legacy peers receive the
  handler's result unchanged (same object, same bytes). New `CachePolicy` and
  `@mcp_server("/mcp", cache=CachePolicy(ttl_ms=..., scope=...))` (or a per-method
  mapping); the default advertises `ttlMs: 0`. A handler-set `resultType` is preserved,
  the seam for multi round-trip requests.
- Clients honour the hints: `list_tools`/`list_resources`/`list_prompts` on every client
  gain `force_refresh=False` and cache lists while `ttlMs` is live (invalidated by
  `list_changed` and on connect).
- Conformance: 9 more local modern scenarios and 1 legacy scenario for the envelope;
  fixture server advertises `ttlMs` 60000 / `public`.
- Dual-era protocol core (PRD #1, part of #61). The server answers legacy peers
  (`2024-11-05`..`2025-11-25`: `initialize`, `Mcp-Session-Id`) exactly as before and can
  also serve modern (`2026-07-28`) peers: the era is resolved per request from the
  `_meta` `io.modelcontextprotocol/protocolVersion` or the `Mcp-Protocol-Version` header
  (`lauren_mcp._era`), modern Streamable HTTP requests need no session, and `ping` and
  `logging/setLevel` return `-32601` for modern peers. `"2026-07-28"` is in `SUPPORTED`;
  `LATEST` stays `"2025-11-25"` until the modern era is complete.
- `McpServerModule.for_root(protocol_eras=...)` narrows the served revisions
  (default: all of `SUPPORTED`; unknown revisions raise `ValueError`).
- `server/discover` (PRD #2, part of #61): modern-era peers learn `protocolVersions`,
  `capabilities`, `serverInfo` and `instructions` without `initialize`, on stdio, WebSocket
  and Streamable HTTP (no session needed). `McpServerModule.for_root(instructions=...)`
  sets the optional instructions text for both `initialize` and `server/discover`.
- Per-request `_meta` envelope (`io.modelcontextprotocol/protocolVersion`, `clientInfo`,
  `clientCapabilities`, `logLevel`) parsed once in `McpDispatcher.dispatch` into an
  immutable `RequestMeta`; `McpToolContext` gains `protocol_version`, `client_info`,
  `client_capabilities` and `era`. A malformed envelope, an envelope without
  `protocolVersion`, or a `protocolVersion` the server does not serve now returns
  `-32602` (the latter lists `data.supported`) instead of being served; requests without
  `io.modelcontextprotocol/*` keys are untouched. `server/discover` is always answered.
- Conformance: 7 local `modern/*` scenarios (`lmcp conformance --era all`).
- Not yet implemented (separate PRDs): multi round-trip requests, `subscriptions/listen`.
- `otel` extra (`opentelemetry-api>=1.27`) backing `instrument_otel=True`; it is also part
  of `lauren-mcp[all]`.
- `SECURITY.md`: scope, no-upstream-`mcp` stance, triage SLA and a 90-day disclosure window.
- Dependency-advice section in the installation guide.

### Fixed

- A tool that raises now returns a normal result with `isError: true` and the message in
  `content` instead of a JSON-RPC `-32603` error (MCP tools spec). Unknown tools, invalid
  params, guard rejections and unknown resources remain protocol errors.
- `resources/read` for a text resource now always includes `mimeType` (`text/plain` unless
  the resource declares one).
- `prompts/list` omits an argument's `description` when it is undocumented instead of
  emitting `null`.

- Install instructions printed by the HTTP+SSE, Streamable HTTP, OAuth and client-factory
  code, and by the docs, named a `lauren-mcp[sse]` extra that did not exist; they now name
  `lauren-mcp[http]`. `[sse]` is accepted as a deprecated alias of `[http]` so instructions
  printed by earlier releases work.
- `[otel]`, advertised in the README and in the `instrument_otel` error message, now exists.
- The wheel `artifacts` list no longer names `src/lauren_mcp/llms.txt`, which never existed
  (the repo-root `llms.txt` still ships in the sdist).
- `lauren-mcp[cli]` now composes `[ws,http]` instead of duplicating their requirements.
- The YAML OpenAPI `ImportError` names `lauren-mcp[http]` (which now carries `pyyaml`)
  instead of an unmanaged `pip install pyyaml`.

### Deprecated

- The `sse` extra. Use `http`. It will be removed in 2.0.0.


### Added — conformance harness

- `lmcp conformance`, `tests/conformance/` and `nox -s conformance` / `conformance_official`:
  hermetic legacy-era scenarios plus the pinned official `@modelcontextprotocol/conformance`
  suite, gated by a checked-in baseline that known failures cannot grow. See
  `docs/reference/conformance.md` for the recorded baseline.

### Security — Transport security on by default

- `McpServerModule.for_root(transport_security=...)` (default `"auto"`) now attaches the
  `Host`/`Origin` guard to the WebSocket, SSE and Streamable HTTP controllers. Defaults accept
  loopback hosts/origins only; use `TransportSecuritySettings(allowed_hosts=..., allowed_origins=...)`
  behind a proxy, `"warn"` to log without blocking, or `False` to opt out (see
  `docs/guides/transport-security.md`).
- `mcp_ws_controller` gains `transport_security` / `require_origin`; the guard rejects the
  handshake before `ws.accept()`.
- A non-empty `allowed_origins` is now authoritative (no host fallback); `Origin` is checked on
  every HTTP method, not only `POST`; `Content-Type` is parsed rather than substring-matched.
- `TransportSecuritySettings` and `McpTransportSecurityGuard` are exported from `lauren_mcp`.

### Added — MCP client/server capabilities

- Typed `McpToolContext.list_roots()`, roots-change callback registration, and explicit
  trust-boundary guidance for client-provided filesystem roots.
- Python logging-level mapping for all eight MCP log severities while retaining the
  original protocol level on each log record.
- Elicitation policy and response-validation hooks, strict typed outcomes, and timeouts.
- Sampling request policy hooks, content-redacted lifecycle events, and request timeouts.

### Improved — Tool contracts

- Validate complete structured tool results against declared JSON Schemas, including
  nested constraints and format assertions; reject missing structured content and
  malformed schema declarations.
- Validate ToolAnnotations hint values as booleans and document that annotations are
  advisory metadata, not an authorization boundary.

## [1.2.2] — 2026-09-03

_Reconstructed from `git log v1.2.1..v1.2.2`._

### Fixed

- Client: do not set an exception on abandoned futures in `_fail_all_pending`.

## [1.2.1] — 2026-09-03

_Reconstructed from `git log v1.2.0..v1.2.1`._

### Fixed

- Client: `McpStreamableHttpClient` follows HTTP redirects.
- Tooling: the `llms-full-txt-sync` pre-commit hook uses `language: system` to avoid an
  editable-install regression in uv 0.12.9.

## [1.2.0] — 2026-08-14

_Reconstructed from `git log v1.1.0..v1.2.0` (single commit, "update types")._

### Changed

- Type updates across the public surface.

## [1.1.0] — 2026-07-23

_Reconstructed from `git log v1.0.0..v1.1.0` (single commit, "making sure cli works")._

### Fixed

- The `lmcp` CLI works end to end.

## [1.0.0] — 2026-06-14

### Added — Transports

- Streamable HTTP transport (MCP 2025-03-26): single POST endpoint, JSON/SSE response body
  negotiated via `Accept` header, `mcp-session-id` session management, GET push channel,
  DELETE session teardown
- Protocol versions 2025-06-18 and 2025-11-25 added to `SUPPORTED`; `LATEST` updated to
  `"2025-11-25"`
- `McpServer.streamable_http()` client factory for the Streamable HTTP transport
- DNS rebinding protection: `TransportSecuritySettings` and `McpTransportSecurityGuard`
- SSE event store: `EventStore` ABC, `InMemoryEventStore`, Last-Event-ID replay for
  resumable connections
- Stateless HTTP mode: `stateless=True` on `mcp_streamable_http_controller`
- OAuth discovery endpoints (`.well-known/`) on the Streamable HTTP transport
- `transport="streamable"` and `transport="all"` options on `McpServerModule.for_root()`

### Added — Schema generation

- `SchemaBuilder`: recursive JSON Schema generation from Pydantic `BaseModel`,
  `msgspec.Struct`, `@dataclass`, `TypedDict`, `Literal[...]`, `Annotated[T, Field(...)]`,
  `list[T]`, `dict[K, V]`, `UUID`, `datetime`, and other standard types
- Per-parameter descriptions auto-extracted from Google, Sphinx, and NumPy docstrings
- `pydantic` and `msgspec` optional extras for schema generation

### Added — Tool features

- `McpToolContext` injection: declare `ctx: McpToolContext` in a `@mcp_tool` signature;
  the parameter is excluded from the generated JSON Schema
- `ctx.report_progress(progress, total, message)` — sends `notifications/progress`
- `ctx.log/debug/info/notice/warning/error/critical()` — sends `notifications/message`;
  8-level severity
- `ctx.sample()` with `tools=`, `tool_choice=`, `max_tool_iterations=` — agentic
  sampling loop
- `ctx.elicit()` accepting `list[str]`, `@dataclass`, `TypedDict`, or Pydantic model —
  structured user input
- `ctx.elicit_url()` — URL-based elicitation for OAuth flows
- `ctx.cancel_requested` — `asyncio.Event` set on `$/cancelRequest`
- `ctx.lifespan_context` — dict yielded by `@mcp_lifespan`
- `@mcp_lifespan` decorator for startup/shutdown lifecycle hooks with context propagation
- `@mcp_tool(title=, annotations=ToolAnnotations(...), timeout=, tags=, meta=,
  output_schema=, structured_output=)`
- `ToolAnnotations(readOnlyHint, destructiveHint, idempotentHint, openWorldHint)`
- SEP-986 tool name validation: 1–128 characters, `[A-Za-z0-9_\-.]` only,
  raises `McpToolNameCollision` on duplicate registration
- Auto-detect output schema from return type annotation when `structured_output=True`

### Added — Resource features

- Binary blob resources: `bytes` return value auto-encoded as base64 blob; `BlobResource`,
  `ResourceResult`
- RFC 6570 URI template extensions: `{+param}`, `{param*}`, `{?p1,p2}` with type coercion
- `@mcp_resource(title=, annotations=ResourceAnnotations(audience, priority))`
- Resource subscriptions: `resources/subscribe`, `resources/unsubscribe`,
  `notifications/resources/updated`
- `ResourceSubscriptionManager` singleton for fan-out update notifications
- Built-in resource types: `FileResource`, `HttpResource`, `DirectoryResource`

### Added — Prompt and completion

- `@mcp_prompt(title=)`
- `@mcp_completion(target, argument)` decorator and `completion/complete` handler
- `client.complete(ref, argument)` method
- `CompletionResult` wire type
- `ServerCapabilities.completions` field

### Added — Dynamic catalog

- `McpCatalogManager`: register/unregister tools, resources, and prompts at runtime with
  automatic `list_changed` notifications
- `McpConnectionRegistry`: fan-out notifications to all currently connected clients
- `listChanged: True` advertised by default in server capabilities

### Added — Server composition

- `McpServerModule.for_root(mounts=[(Cls, "prefix_")], proxies=[(client, "prefix_")])`
- `make_mount_binder` and `make_proxy_binder` helpers
- `McpToolNameCollision` exception raised on duplicate tool name registration

### Added — OpenAPI import

- `build_openapi_server_class(spec, http_client=..., route_entries=...)` generates an
  `@mcp_server` class from an OpenAPI 3.x specification
- `RouteEntry` for custom route mapping rules

### Added — Client features

- `McpServer.streamable_http()` factory
- All client factories now accept: `protocol_version=`, `roots=`, `progress_handler=`,
  `log_handler=`, `list_changed_handler=`, `resource_updated_handler=`,
  `sampling_handler=`, `elicitation_handler=`, `sampling_tools=`
- `client.protocol_version` property available after `connect()`
- `client.on_progress/on_log/on_list_changed/on_resource_updated()` return an unsubscribe
  callable
- `client.subscribe_resource(uri)` and `client.unsubscribe_resource(uri)`
- `client.set_logging_level(level)` — 8 severity levels
- `client.complete(ref, argument)`
- `ClientCredentialsProvider` and `InMemoryTokenStorage` for OAuth client credentials flow
- `client.notify_roots_changed()`

### Added — Wire types

- `AudioContent`, `ResourceLink` content block types
- `ToolUseContent`, `ToolResultContent` for agentic sampling messages
- `ResourceAnnotations`, `Role`
- `UrlElicitResult`, `McpUrlElicitationNotAvailable`
- `CompletionResult`
- `validate_sampling_messages()` helper
- `ToolSchema.title`, `ResourceSchema.title`, `PromptSchema.title`
- `ToolSchema.outputSchema`, `ToolSchema.annotations`
- `ToolResult.structuredContent`
- `ServerCapabilities.completions`

### Added — Observability and CLI

- OpenTelemetry tracing: `instrument_otel=True` on `for_root()`,
  `instrument_dispatcher()` standalone helper; requires `[otel]` extra
- `lmcp` CLI: `run`, `dev`, `inspect`, `call`, `install` commands; requires `[cli]` extra

### Added — Examples

- `examples/filesystem/client.py`: interactive CLI client for the Filesystem MCP server,
  powered by the Poolside inference backend (OpenAI-compatible API); uses `rich` for
  pretty-printed panels, tables, progress spinners, and a live agentic tool-call loop
- `examples/filesystem/pyproject.toml`: self-contained project with `[client]` extra
  (`openai>=1.30`, `rich>=13`, `python-dotenv`) and `[deploy]` extra for Modal deployment
- `examples/filesystem/.env.example`: documents all recognised environment variables
  (`OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_API_BASE_URL`, `MCP_SERVER_URL`,
  `MCP_FS_ROOT`, `SYSTEM_PROMPT`)

### Added — Per-method cross-cutting decorators

- `@use_guards` on individual `@mcp_tool` / `@mcp_resource` / `@mcp_prompt` methods;
  guard runs per-call and receives `McpExecutionContext`
- `@use_interceptors` on individual methods; `McpCallHandler` abstraction wraps the
  next step in the chain (`await call_handler.handle() -> dict`)
- `@use_exception_handlers` on individual methods; maps domain exceptions to
  `isError: True` tool results
- `@set_metadata(key, value)` on individual methods; merged into `McpToolContext.metadata`
  at call time; method-level value wins over class-level value for the same key
- `@use_middlewares` on `@mcp_tool` / `@mcp_resource` / `@mcp_prompt` methods raises
  `TypeError` at decoration time (correct — middlewares are not meaningful at the
  per-tool dispatch level)
- `McpExecutionContext` frozen dataclass passed to guards and interceptors; fields:
  `tool_name`, `method_name`, `server_class`, `headers`, `execution_context`,
  `session_id`, `metadata`, `tool_use_id`; method `get_metadata(key)`
- `McpForbiddenError(guard_name)` exception raised by the dispatcher when a guard's
  `can_activate()` returns `False`; serialised as `INTERNAL_ERROR` with
  `data.type = "FORBIDDEN"`
- `McpCallHandler` class for interceptor chains; `await handle() -> dict`
- Guard, interceptor, and exception-handler classes referenced in per-method decorators
  are auto-registered as DI providers by `_McpHandlerRegistrar` at `@post_construct` time
- `guards`, `interceptors`, `exception_handlers`, `tool_metadata` fields added to
  `McpToolMeta`, `McpResourceMeta`, and `McpPromptMeta`
- New file `src/lauren_mcp/_server/_exec_context.py` — `McpExecutionContext`,
  `McpForbiddenError`, `McpCallHandler`
- Tests: `tests/unit/test_per_tool_*.py`, `tests/integration/test_per_tool_*.py`,
  `tests/end_to_end/test_per_tool_*.py`

### Added — Tests

- `tests/unit/test_decorators_coverage.py` / `test_decorators_coverage2.py` — expanded
  decorator and metadata edge-case coverage
- `tests/unit/test_handlers_coverage.py` / `*2.py` / `*3.py` / `*4.py` — handler
  branch and error-path coverage
- `tests/unit/test_schema_coverage.py` / `*2.py` / `*3.py` — `SchemaBuilder` edge cases
- `tests/unit/test_client_transports_coverage.py` — all client transport paths (stdio,
  ws, SSE, streamable) including reconnect and error handling
- `tests/unit/test_cli_commands_coverage.py` — `lmcp` CLI command coverage
- `tests/unit/test_server_transport_coverage.py` — server transport branch coverage
- `tests/unit/test_openapi_coverage.py` — `build_openapi_server_class` coverage
- `tests/integration/test_composition_coverage.py` — server composition (mounts,
  proxies) integration tests
- `tests/integration/test_server_sse_streamable_coverage.py` — SSE and Streamable HTTP
  transport integration tests
- `tests/integration/test_cli_commands_integration.py` — CLI integration tests
- `examples/filesystem/tests/test_basic_functionality.py` and
  `test_filesystem_edge_cases.py` — example server test suite

### Changed

- `LATEST` protocol version updated: `"2025-03-26"` → `"2025-11-25"`
- Client defaults to `LATEST` during the `initialize` handshake
- `McpServerModule.for_root()` now accepts: `log_level=`, `mounts=`, `proxies=`,
  `instrument_otel=`, `event_store=`, `stateless_http=`
- `make_tools_call_handler()` accepts `context_factory=` and `dispatcher=` parameters
- `McpDispatcher.cancel()` now also sets the `cancel_requested` `asyncio.Event` in
  addition to cancelling the asyncio task
- `listChanged` advertised as `True` by default (was `False`)
- All client factories accept `**feature_kwargs` for handlers, roots, and version
- Build system switched from `setuptools`/`setuptools-scm` to `hatchling`/`hatch-vcs`;
  `pyproject.toml` updated with `[tool.hatch.version]`, `[tool.hatch.build.targets.wheel]`,
  and `[tool.hatch.build.targets.sdist]` tables
- `dev` optional-dependency group removed from `[project.optional-dependencies]`; all
  development dependencies moved to `[dependency-groups] dev` (PEP 735 / uv native)
- Coverage minimum threshold raised from 80% to 88% (base deps); running with `[all]`
  extras reaches 94%+; total test coverage improved to above 90%
- `PyPI` classifier promoted from `Development Status :: 3 - Alpha` to
  `Development Status :: 4 - Beta`
- Documentation URL updated to `https://lauren-framework.github.io/lauren-mcp/`

---

### Historical phases

### Phase 7 — Native WS guard/interceptor support + reflect API

- **`lauren>=1.6.0` minimum** — `@use_guards` and `@use_interceptors` now work natively
  on `@ws_controller` (and therefore on `@mcp_server`) classes; the framework's WS
  runtime reads and enforces them before `@on_connect` fires. No workarounds needed in
  extension packages.
- **`McpServerModule.for_root()` simplified** — the manual
  `server_cls.__dict__.get("__lauren_use_guards__", ())` reads replaced with the stable
  public API: `reflect_guards(server_cls)`, `reflect_interceptors(server_cls)`,
  `reflect_middlewares(server_cls)` from `lauren.reflect`.
- **`docs/comparisons.md`** — new page comparing `lauren-mcp` with FastMCP and the
  official Anthropic `mcp` SDK.

### Phase 6 — Documentation and developer experience

- Full MkDocs Material documentation site
- Guides: MCP Server, MCP Client, Agent Tools, Testing
- API reference for all public symbols
- `llms.txt` and `llms-full.txt` for AI assistant consumption
- Skills: `using-mcp-server`, `using-mcp-client`, `mcp-agent-tools`, `mcp-testing`,
  `mcp-transport-internals`
- `scripts/check_llms_full.py` — CI check that `llms-full.txt` covers `__all__`
- `scripts/generate_api_docs.py` — generate `docs/generated-reference/` pages

### Phase 5 — Testing infrastructure

- Echo server fixture at `tests/fixtures/echo_server.py`
- Unit test suite for all wire types, schema generation, and dispatcher routing
- Integration test suite using the echo server subprocess
- `pytest.mark.eval` for live-network tests
- Coverage reporting with 80% minimum threshold

### Phase 4 — Agent integration

- `AgentModule.for_root(mcp_servers=[...])` accepting a list of `McpServerConfig`
- Automatic tool namespacing: `{alias}__{tool_name}`
- System prompt injection with tool catalogue
- `tool_filter` support to whitelist tool subsets
- Startup log output listing all registered MCP tools

### Phase 3 — Client transports

- `McpServer.stdio(command)` — subprocess stdin/stdout transport (no extra deps)
- `McpServer.ws(url)` — WebSocket transport (`[ws]` extra, `websockets>=12`)
- `McpServer.http(url)` — HTTP+SSE transport (`[http]` extra, `httpx>=0.27`)
- `_McpBaseRemoteClient` shared base with pending-request registry and timeout handling
- Exponential backoff reconnect for WebSocket client
- `McpServerConfig` dataclass with alias, client, description, tool_filter fields
- `McpToolBridge` adapter for registering and calling remote tools

### Phase 2 — Server decorators

- `@mcp_server(path)` class decorator with name, version, description parameters
- `@mcp_tool()` method decorator with automatic JSON Schema generation from type hints
- `@mcp_resource(uri)` method decorator with URI template variable extraction
- `@mcp_prompt()` method decorator for parameterised prompt templates
- `McpServerModule.for_root()` Lauren module that mounts all `@mcp_server` classes
- `McpDispatcher` body-based JSON-RPC routing engine
- `SseSessionStore` for HTTP+SSE session lifecycle management
- WebSocket handler (`_ws.py`) and SSE handler (`_sse.py`)
- MCP handshake implementation in `_handshake.py`

### Phase 1 — Foundation

- Initial package skeleton: `pyproject.toml`, `noxfile.py`, GitHub Actions workflows
- `src/lauren_mcp/` package structure with `__init__.py`, `_version.py`, `_types.py`
- Wire types: `JsonRpcRequest`, `JsonRpcNotification`, `JsonRpcResponse`,
  `JsonRpcErrorResponse`, `McpErrorCode`, `parse_message`, `build_error_response`
- MCP message types: `ToolSchema`, `ResourceSchema`, `PromptSchema`, `TextContent`,
  `ImageContent`, `EmbeddedResource`, `PromptArgument`, `PromptMessage`,
  `InitializeParams`, `InitializeResult`, `ClientCapabilities`, `ServerCapabilities`,
  `Implementation`, `ToolCallParams`, `ToolResult`, `ReadResourceParams`,
  `ReadResourceResult`, `GetPromptParams`, `GetPromptResult`
- Version constants: `LATEST`, `STABLE`, `SUPPORTED`

[2.1.0]: https://github.com/lauren-framework/lauren-mcp/compare/v2.0.2...v2.1.0
[2.0.2]: https://github.com/lauren-framework/lauren-mcp/compare/v2.0.1...v2.0.2
[2.0.1]: https://github.com/lauren-framework/lauren-mcp/compare/v2.0.0...v2.0.1
[2.0.0]: https://github.com/lauren-framework/lauren-mcp/compare/v1.2.2...v2.0.0
[1.2.2]: https://github.com/lauren-framework/lauren-mcp/compare/v1.2.1...v1.2.2
[1.2.1]: https://github.com/lauren-framework/lauren-mcp/compare/v1.2.0...v1.2.1
[1.2.0]: https://github.com/lauren-framework/lauren-mcp/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/lauren-framework/lauren-mcp/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/lauren-framework/lauren-mcp/releases/tag/v1.0.0
