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

**Repo-local scenarios: 13 total, 11 pass, 2 debt, 0 fail** (all legacy era).

**Official suite 0.1.16, server mode, active suite: 22 of 32 scenarios pass (69 %).**
For reference, the SDK tier rules are 100 % for Tier 1 and 80 % for Tier 2 (SEP-1730).
This is a baseline, not a claim of tier.

Official scenarios that fail today, and why (all pre-existing behaviour, not caused by
the harness):

| Scenario | Cause |
|---|---|
| `dns-rebinding-protection` | A request with a non-loopback `Host`/`Origin` is answered `200`; the default for the fixture is no enforcement. |
| `prompts-list` | `prompts/list` emits `"description": null` for arguments that have no description; the schema wants a string or the key omitted. |
| `resources-read-text` | `resources/read` for a text resource returns content with no `mimeType`. |
| `tools-call-error` | A tool that raises produces a JSON-RPC `-32603` error instead of a result with `isError: true`. |
| `tools-call-with-logging`, `tools-call-with-progress` | No fixture: the scenario needs a tool that sends log/progress notifications. Not yet written. |
| `tools-call-sampling`, `tools-call-elicitation`, `elicitation-sep1034-defaults`, `elicitation-sep1330-enums` | No fixture: these need a client round-trip. Not yet written. |

Two caveats about reading this number:

1. The official suite looks entities up by name (`test_simple_text`, `test://static-text`,
   ...). The fixture provides most of them, so the score reflects protocol behaviour
   rather than a missing fixture. The six scenarios in the "No fixture" rows are fixture gaps, not
   proven protocol defects; they are listed as expected failures until a fixture exists.
2. A tool annotated `-> ToolOutput` gets an `outputSchema` derived from the annotation and
   is then rejected for returning no `structuredContent`. The fixture avoids that by not
   annotating those tools, so that one defect does not mask the behaviour under test. It
   is a real defect that the suite does not report.

Local debt (pinned current behaviour that differs from the spec, or is unsettled):

| Scenario | Pinned behaviour |
|---|---|
| `legacy/cancel-request` | The server listens for LSP's `$/cancelRequest`, not MCP's `notifications/cancelled`, so a cancelled call runs to completion. Becomes `pass` once cancellation is fixed. |
| `legacy/http-no-session-rejected` | Streamable HTTP requires a session; a request without `mcp-session-id` is an error. Whether sessionless mode is in scope is an open question. |

## What the official suite cannot measure

* **Server mode only takes a URL.** There is no `--command` form for servers, so the
  stdio transport is covered by the local scenarios only.
* **Client side is not measured.** The suite's client mode needs a driver script that
  speaks its scenario protocol; none exists here yet. `client_side` in the baseline says so.
* **Version negotiation and legacy transports.** The suite targets `2025-06-18` and
  `2025-11-25`. Echoing each of the four advertised versions (`2024-11-05`, `2025-03-26`,
  `2025-06-18`, `2025-11-25`), unknown-version fallback, and the legacy HTTP+SSE transport
  are covered only by local scenarios.
* **Modern (`2026-07-28`) era.** The suite has no scenarios for it. The server now has
  the era core (per-request era detection, sessionless Streamable HTTP, `ping` and
  `logging/setLevel` removed for modern peers) but not yet `server/discover`, `resultType`
  or `subscriptions/listen`, so no modern conformance scenario can pass; the local
  `modern` bucket stays empty until those land.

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
