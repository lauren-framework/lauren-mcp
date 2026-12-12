# Conformance

`lauren-mcp` measures its own protocol behaviour instead of asserting it. There are
two instruments, and they answer different questions.

| Instrument | Needs | Runs | Answers |
|---|---|---|---|
| Repo-local scenarios (`tests/conformance/scenarios.toml`) | Python only | every PR | "Did a legacy-era behaviour we ship regress?" |
| Official suite, pinned `@modelcontextprotocol/conformance@0.1.16` | Node + network | label / manual / weekly | "What fraction of the official server scenarios do we pass?" |

Both run against one fixture server (`tests/conformance/_fixture_server.py`) started
for real: as a stdio subprocess and bound to an ephemeral loopback TCP port for
Streamable HTTP. Neither uses the in-process ASGI test client, because an external
Node process cannot reach an in-process app.

## Baseline (recorded 2026-11-29)

Recorded in `tests/conformance/baseline.json`.

**Repo-local scenarios: 54 total, 54 pass, 0 debt, 0 fail** (18 legacy, 36 modern; run with
`lmcp conformance --era all`, the default is legacy only). Ten of them are new with the
sessionless Streamable HTTP work (see below), and five `modern/status-*` scenarios pin
the schema's HTTP statuses.

**Repo-local scenarios: 51 total, 51 pass, 0 debt, 0 fail** (18 legacy, 33 modern; run with

**Repo-local scenarios: 52 total, 52 pass, 0 debt, 0 fail** (20 legacy, 32 modern; run with
`lmcp conformance --era all`, the default is legacy only). Ten of them are new with the
sessionless Streamable HTTP work (see below). Three more pin the `resources/templates/list`
split: a templated resource is a `ResourceTemplate` served there, unrendered, and never
appears in `resources/list`.

**Repo-local scenarios: 52 total, 52 pass, 0 debt, 0 fail** (21 legacy, 31 modern; run with
`lmcp conformance --era all`, the default is legacy only). Ten of them are new with the
sessionless Streamable HTTP work (see below); three pin the tasks negotiation
(`legacy/tasks-request-returns-handle`, `legacy/tasks-no-params-task-blocks`,
`legacy/tasks-requests-omits-tools-blocks`), which declare client `capabilities` in the
`initialize` handshake.

**Official suite 0.1.16, server mode, active suite: 26 of 32 checks pass (81 %); by scenario
name that is 24 of 30** (a scenario such as `dns-rebinding-protection` runs more than one check;
`baseline.json` records the per-scenario count). Re-run on 2026-11-29 with the sessionless
changes in: the same 6 expected failures, no new one.
For reference, the SDK tier rules are 100 % for Tier 1 and 80 % for Tier 2 (SEP-1730).
This is a baseline, not a claim of tier.

Official scenarios that fail today, and why (fixture gaps, not proven protocol defects):

| Scenario | Cause |
|---|---|
| `tools-call-with-logging`, `tools-call-with-progress` | No fixture: the scenario needs a tool that sends log/progress notifications. Not yet written. |
| `tools-call-sampling`, `tools-call-elicitation`, `elicitation-sep1034-defaults`, `elicitation-sep1330-enums` | No fixture: these need a client round-trip. Not yet written. |

`dns-rebinding-protection`, `prompts-list`, `resources-read-text` and `tools-call-error`
failed in the first baseline (22 of 32) and have since been fixed.

Two caveats about reading this number:

1. The official suite looks entities up by name (`test_simple_text`, `test://static-text`,
   ...). The fixture provides most of them, so the score reflects protocol behaviour
   rather than a missing fixture. The six scenarios in the "No fixture" rows are fixture gaps, not
   proven protocol defects; they are listed as expected failures until a fixture exists.
2. A tool annotated `-> ToolOutput` gets an `outputSchema` derived from the annotation and
   is then rejected for returning no `structuredContent`. The fixture avoids that by not
   annotating those tools, so that one defect does not mask the behaviour under test. It
   is a real defect that the suite does not report.

Local debt (pinned current behaviour that differs from the spec, or is unsettled): none.
`legacy/cancel-request` was debt until cancellation landed. `legacy/http-no-session-rejected`
was debt while sessionless mode was an open question; it is now a spec-pinned `pass`, because
the 2025-11-25 transport says a server that requires a session SHOULD answer a request without
one (other than `initialize`) with `400`, and the default server does. A deployment that
cannot pin clients to a replica opts into the sessionless shape with
`McpServerModule.for_root(..., stateless_http=True)`, measured by the `legacy/stateless-http-*`
scenarios below.

## What the official suite cannot measure

* **Server mode only takes a URL.** There is no `--command` form for servers, so the
  stdio transport is covered by the local scenarios only.
* **Client side is not measured.** The suite's client mode needs a driver script that
  speaks its scenario protocol; none exists here yet. `client_side` in the baseline says so.
* **Version negotiation and legacy transports.** The suite targets `2025-06-18` and
  `2025-11-25`. Echoing each of the four advertised versions (`2024-11-05`, `2025-03-26`,
  `2025-06-18`, `2025-11-25`), unknown-version fallback, and the legacy HTTP+SSE transport
  are covered only by local scenarios.
* **Modern (`2026-07-28`) era.** The official suite has no scenarios for it, so the 33

* **Modern (`2026-07-28`) era.** The official suite has no scenarios for it, so the 32
  local `modern/*` scenarios are the only measurement: `server/discover` over stdio and
  Streamable HTTP, sessionless `tools/call` carrying the `_meta` envelope, the
  `-32602` answers for a malformed envelope and an unserved revision, and the result
  envelope (`resultType` on `tools/call`; `resultType`, `ttlMs` and `cacheScope` on
  `tools/list`, `resources/list`, `prompts/list` and `resources/read` — the last is
  `CacheableResult`-typed, so `modern/resources-read-cache-fields` pins its fields over
  both transports), and multi
  round-trip requests (`modern/mrtr-*`, over both transports): a `tools/call` returns
  `resultType: "input_required"` with `inputRequests` and a `requestState`, the retry
  (`kind = "mrtr"`: the runner echoes the state and sends the scenario's `answers`)
  completes, and a tampered state is `-32602` naming `requestState`. The batch
  scenarios (`modern/mrtr-batch-*`) pin that several questions arrive in one round
  trip, that a partial answer re-asks only the missing keys, and that answering them
  all completes the call.
  `legacy/tools-call-no-input-required` guards that a legacy peer never sees the new
  shape. These assert
  the field names and values this repo emits; they are not checked against the published
  `2026-07-28` schema. `legacy/tools-list-no-envelope` guards that legacy peers never see
  the new keys. They use
  `kind = "modern"` (no `initialize`; the scenario's params carry their own `_meta`).
  Sessionless Streamable HTTP is measured by 10 more scenarios, all asserting this repo's
  own behaviour rather than the published schema. Seven are modern: a `tools/list` with no
  session header (`modern/http-tools-list-no-session`), `GET` and `DELETE` answering `405`
  with `Allow: POST` (`modern/http-get-channel-405`, `modern/http-delete-405`), a
  `Mcp-Protocol-Version` header that contradicts `_meta` or names an unserved revision
  answering `400` (`modern/http-protocol-header-*-400`), and `initialize` being `-32601` over
  stdio and HTTP (`modern/initialize-removed-*`). Three are legacy and run against a second
  fixture server built with `stateless_http=True` (`target = "stateless"`): `initialize` mints
  no session, a call needs none, and `GET` is `405`. They use `kind = "http"`, one raw request
  whose every header the scenario states. The HTTP 400 for a header that contradicts `_meta`
  is this repo's reading of "an invalid `Mcp-Protocol-Version` is a client error"; it is not
  taken from the `2026-07-28` text. Cross-process behaviour (a `requestState` minted by one
  replica resumed on another) is covered by `tests/end_to_end/test_sessionless_multiprocess.py`,
  not by a scenario.
  The schema's HTTP statuses are pinned by five `modern/status-*` scenarios, the first
  local scenarios whose assertion comes from the published text rather than this repo's
  behaviour: `-32021` and a body-derived `-32022` are `400`
  (`modern/status-400-missing-capability`, `modern/status-400-unsupported-version`), an
  unimplemented method is `404` with `-32601` (`modern/status-404-unknown-method`), the
  header-derived `-32020` keeps its `400` (`modern/status-400-header-mismatch`), and
  `-32602` stays `200` because the schema does not pin it (`modern/status-200-invalid-params`).
  Not yet measured: MRTR on `prompts/get` and `resources/read` (implemented, no
  scenario), `subscriptions/listen` (implemented server-side, no scenario), MRTR
  through a composed/proxied server (the harness serves only the default and
  stateless fixtures, so there is nothing to point a proxy at), and a modern-era
  client.

Local scenarios supplement the official suite; they never replace it. A scenario that
pins current behaviour which contradicts the spec is `pins = "current"` and reports
`DEBT`, so it cannot be mistaken for conformance.

## Known failures can only shrink

The gate is a ratchet. It never goes red for a failure that is already recorded, and it
always goes red for a regression.

* **Local scenarios.** `tools/check_conformance_baseline.py` (and `lmcp conformance`)
  exit 1 when a scenario that passed now fails, errors or disappears, when `debt` gets
  worse, or when an era bucket shrinks. New scenarios and improvements are free.
* **Official suite.** Known failures are listed in
  `tests/conformance/official-expected-failures.yml`. The suite itself exits 1 for a
  failure that is not listed and for a listed scenario that now passes (a stale entry),
  so a fix has to remove its line in the same change.

To record an intentional change, run `LMCP_NETWORK_TESTS=1 lmcp conformance --official
--update-baseline`, review the diff of `baseline.json` and the YAML like code, and put
`CONFORMANCE-BASELINE: <why>` in the PR description.

## Running it

```bash
# Hermetic: local scenarios + baseline gate. No Node, no network.
lmcp conformance                        # legacy era, stdio and Streamable HTTP
lmcp conformance --transport stdio
lmcp conformance --scenario legacy/initialize-echo-2025-11-25
lmcp conformance --list

# Official suite (needs Node >= 22 and network; opt in explicitly).
LMCP_NETWORK_TESTS=1 lmcp conformance --official

# Through nox, as CI does.
uv run --no-sync nox -s conformance
uv run --no-sync nox -s conformance_official
```

`lmcp conformance` needs a source checkout, because the scenarios live in
`tests/conformance`. Exit codes: `0` gate passed, `1` gate failed, `2` environment
problem (missing Node or opt-in for `--official`, unreadable baseline, no checkout).
`--official` never exits `0` by silently skipping.

## CI

* `conformance-hermetic` runs on every pull request.
* `conformance-official` runs for pull requests labelled `conformance`, on manual
  dispatch, and weekly. It is not on every PR: it fetches a package from npm and cannot
  catch a legacy regression the local scenarios already catch.

The suite version is pinned exactly (`tests/conformance/_official.py`) so a baseline
means something; bump it deliberately and re-record the baseline.
