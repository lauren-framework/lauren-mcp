# Security policy

## Supported versions

Security fixes are released as patch versions of the latest `1.x` line.

## Dependencies and scope

`lauren-mcp` has a deliberately small supply chain:

| Dependency | Where it is used |
|---|---|
| `lauren` (`>=1.7.0`) | The web framework `lauren-mcp` extends: server decorators, DI, transports. The import surface is `lauren`, `lauren.types`, `lauren.sse`, `lauren.decorators`, `lauren.exceptions`, `lauren.extractors`, `lauren.reflect`, plus lazy `lauren.LaurenFactory`/`lauren.module` in the CLI. |
| `anyio` (`>=4.0`) | One lazily imported call, `anyio.to_thread.run_sync`, in `lauren_mcp/server/_handlers.py`. |
| `jsonschema` (`>=4.20`) | Tool-result and argument validation. |

Optional extras (`ws`, `http`, `pydantic`, `msgspec`, `cli`, `otel`) add their own
dependencies only when installed.

**No upstream `mcp` SDK.** `lauren-mcp` implements the protocol itself and does not depend
on, import or wrap the `mcp` package, by design. Advisories filed against the upstream
`mcp` package therefore do not apply to `lauren-mcp`. If your application installs `mcp`
alongside `lauren-mcp`, you own that package's attack surface.

A vulnerability in `lauren`, `anyio` or `jsonschema` is in scope when it is reachable
through the paths above.

## Reporting a vulnerability

Please report privately through GitHub's
[private vulnerability reporting](https://github.com/lauren-framework/lauren-mcp/security/advisories/new)
for this repository. Do not open a public issue for an undisclosed vulnerability.

## Response and disclosure

- We acknowledge and triage a report, or an advisory against `lauren`, `anyio` or
  `jsonschema`, within 5 business days, and decide whether it is reachable and whether a
  fixed version exists.
- If a fixed dependency version exists we release a patch that raises the floor. If not, we
  document a mitigation under `Security` in `CHANGELOG.md` and add an upper bound following
  the rule in the installation guide.
- Disclosure is coordinated: we publish a fix and advisory within 90 days of the report, or
  earlier once a fix is available. HIGH and CRITICAL issues get a CVE through GitHub
  Security Advisories.
