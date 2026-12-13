# Changelog

All notable changes to `lauren-mcp`, newest first. The canonical, complete changelog
lives in [`CHANGELOG.md`](https://github.com/lauren-framework/lauren-mcp/blob/main/CHANGELOG.md)
in the repository; this page summarises the headline changes.

## Unreleased

### Added — client and server capabilities

- Typed `McpToolContext.list_roots()`, roots-change callbacks and explicit guidance on
  treating client-provided filesystem roots as a trust boundary.
- Mapping for all eight MCP log severities, keeping the original protocol level on each
  log record.
- Elicitation policy and response-validation hooks, typed outcomes and timeouts.
- Sampling request policy hooks, redacted lifecycle events and request timeouts.
- `call_tool_with_task` plus `list_tasks`/`get_task`/`cancel_task`/`get_task_result`;
  clients advertise `capabilities.tasks` by default.
- Task TTL expiry: a task whose `ttl` has elapsed is reported as expired and swept.

### Improved — tool contracts

- Structured tool results are validated against the declared JSON Schema, including
  nested constraints and format assertions.
- `ToolAnnotation` hints are validated as booleans, and the docs state that annotations
  are advisory metadata rather than an authorization boundary.
- `Tool.execution.taskSupport` is advertised, so a client can discover which tools run
  as tasks.
- `ResourceLink` now carries `annotations` and `size`, matching the `Resource` it
  extends.

### Fixed

- `ToolResultContent` emits the schema's camelCase `toolUseId`/`isError` keys.
- Content blocks accept `annotations`, and `ResourceAnnotations` carries `lastModified`.
- `Implementation` carries `description` and `websiteUrl`.
- HTTP transports map JSON-RPC errors onto the status codes the spec requires.

## 2.1.0 — 2026-12-13

Current release. See the repository changelog for the full history.
