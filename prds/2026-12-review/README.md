# Post-review conformance PRDs — 2026-12-12

Four defects an external review confirmed against the published MCP schemas on
2026-12-12, which the 2.1.0 sweep did not catch. Each is a case where the code and its
own tests agreed with each other and disagreed with the schema, so no amount of running
the existing suite would have found it.

| # | PRD | Symptom | Severity |
|---|---|---|---|
| 1 | [`prd-tasks-negotiation.md`](./prd-tasks-negotiation.md) | A conforming 2025-11-25 client cannot request a task; one that never asked still gets one | P1 |
| 2 | [`prd-resource-templates.md`](./prd-resource-templates.md) | Templated URIs are advertised as concrete resources; `resources/templates/list` is `-32601` | P1 |
| 3 | [`prd-read-resource-caching.md`](./prd-read-resource-caching.md) | `resources/read` omits the `ttlMs`/`cacheScope` that `CacheableResult` requires | P2 |
| 4 | [`prd-http-status-mapping.md`](./prd-http-status-mapping.md) | `-32021`, `-32022` and unknown methods return `200` where the spec says `400`/`404` | P2 |

## Why a separate directory

`2026-11-landscape/` is closed and archived. These are new findings from an independent
review of that work, so they get their own record rather than reopening a completed plan.

## The shared root cause, and what to do about it

Every one of these was invisible to the test suite because the tests asserted this
library's behaviour rather than the specification's. The conformance harness already has
the right idea — `pins = "spec"` marks a scenario that asserts the spec, `pins =
"current"` marks one that pins a known deviation, and the baseline ratchets — but three
of these four have no scenario at all.

**Each PRD therefore requires a `pins = "spec"` scenario that fails on the current tree.**
A fix without one is not done: that is precisely how these survived the last sweep.
