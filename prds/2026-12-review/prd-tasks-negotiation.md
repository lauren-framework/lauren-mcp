# PRD: negotiate the tasks extension the way the spec does

**Status:** open · **Found by:** external review, 2026-12-12 · **Severity:** P1

## Problem

The tasks extension cannot be used by a conforming client, and fires for clients that
did not ask for it.

`server/_handlers.py:1118` decides whether to run a tool as a task like this:

```python
if meta.task and task_manager is not None:
    caps = ... binding.client_capabilities ...
    extensions = getattr(caps, "extensions", None)
    if task_manager.enabled_for(extensions):     # clientCapabilities.extensions["io.modelcontextprotocol/tasks"]
```

Two things are wrong with that, and they compound:

1. **The wrong negotiation.** `clientCapabilities.extensions` is the `2026-07-28`
   extension map. Tasks are a `2025-11-25` feature, negotiated through
   `capabilities.tasks` (`/tmp/s.ts:346`) — an object naming which request types the
   peer supports task augmentation for:
   ```ts
   tasks?: {
     list?: object;
     cancel?: object;
     requests?: { sampling?: {...}; elicitation?: {...}; tools?: {...} };
   }
   ```
   A conforming `2025-11-25` client declares `capabilities.tasks` and gets a plain
   `CallToolResult`. Confirmed: a client sending `capabilities.tasks` plus
   `params.task: {"ttl": 60000}` receives `{"content": [...], "isError": false}`.

2. **The wrong trigger.** The spec says: *"To create a task, requestors send a request
   with the `task` field included in the request params"* (`TaskMetadata`, `/tmp/s.ts:38`).
   Nothing in this library ever reads `params.task`. Confirmed: a client that declares
   the *extension* and sends **no** `params.task` gets `{"task": {...}}` from a
   `task=True` tool. So the server does async work nobody requested.

## Goals

1. Read `params.task` and treat it as the request to create a task. No field, no task.
2. Negotiate through `capabilities.tasks`, not `extensions`.
3. Honour `capabilities.tasks.requests` — decline task augmentation for a request type the
   peer did not list.
4. Honour `TaskMetadata.ttl` as the record's retention (`TaskRecord.ttl_ms` already exists).
5. Keep the 2026 extension path working for a peer that declares it, since that is what
   shipped — but it must no longer be the only path.
6. Keep `@mcp_tool(task=True)` as the author's declaration that a tool *may* run as a task.

## Design

```python
# server/_handlers.py, before the guard pipeline
aug = params.get("task")            # TaskMetadata | None
if meta.task and aug is not None and task_manager.negotiated_for(caps, "tools/call"):
    handle = task_manager.submit(tool_name=meta.name, work=_work, ttl_ms=aug.get("ttl"))
    return {"task": handle.as_wire()}
```

`TaskManager.negotiated_for(caps, request_type)` reads, in order:
`caps.tasks.requests[request_type]` → `caps.tasks` → the 2026 `extensions` map. It returns
`False` for anything absent, so an undeclared peer gets today's synchronous path.

### Server capability

`for_root()` must advertise `capabilities.tasks = {"list": {}, "cancel": {},
"requests": {"tools": {}}}` when any tool is `task=True`, so a peer can see what is
augmentable. Today only the 2026 extension map is advertised.

## Acceptance criteria

- [ ] `grep -n 'params.get("task")' src/lauren_mcp/server/_handlers.py` returns ≥1 hit.
- [ ] A `2025-11-25` client declaring `capabilities.tasks` and sending `params.task`
      receives `{"task": {"taskId": ..., "status": "working", ...}}`.
- [ ] The same client **without** `params.task` receives a plain `CallToolResult`.
- [ ] A client declaring the 2026 extension and sending `params.task` still works.
- [ ] A client sending `params.task` for a tool with `task=False` gets the normal result.
- [ ] `capabilities.tasks.requests` excludes a request type → augmentation declined for it.
- [ ] `TaskMetadata.ttl` reaches `TaskRecord.ttl_ms` and appears in `tasks/get`.
- [ ] `server/discover` advertises `capabilities.tasks` when a task-aware tool exists.
- [ ] New `tests/integration/test_tasks_negotiation.py` covers each of the above.
- [ ] A `pins = "spec"` conformance scenario (`legacy/tasks-request-returns-handle`) fails
      on the pre-fix tree and passes after.

## Non-goals

- Changing `tasks/get`, `tasks/list`, `tasks/cancel` or `tasks/result` shapes: the
  2.1.1 fixes stand (see `prd-*.md` history in `CHANGELOG.md`).
- Cross-process task state.

## Risk

The 2026 extension path must keep working for anyone already using it. The ordered
lookup above does that; a peer declaring only the extension behaves exactly as today.
