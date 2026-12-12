# PRD: cache fields on `resources/read`

**Status:** open · **Found by:** external review, 2026-12-12 · **Severity:** P2

## Problem

`ReadResourceResult extends CacheableResult` (`/tmp/s2.ts:1230`), which requires:

```ts
export interface CacheableResult extends Result {
  ttlMs: number;
  cacheScope: "public" | "private";
}
```

A modern `resources/read` returns `{"contents": [...], "resultType": "complete"}` with
neither field.

The cause is a one-line omission: `LIST_METHODS` in `_server/_envelope.py` lists the list
methods, and `resources/read` is not among them, so `stamp_result` is called without a
cache policy.

Confirmed by reproduction: `resources/read` against a stateless server with `cache=`
configured returns no `ttlMs`.

## Goals

1. Include `resources/read` in the set of methods that receive cache fields.
2. Give it a sane default when no `CachePolicy` is configured (a read is cacheable for a
   short time or not at all — the caller decides).
3. Do not change legacy results.

## Design

Move the set from a method-name list to a mapping that also carries the default scope:

```python
CACHEABLE_METHODS = {
    "tools/list": "public", "resources/list": "public", "prompts/list": "public",
    "resources/templates/list": "public",
    "resources/read": "private",   # a resource body is per-caller
}
```

`for_root(resources=..., cache=...)` already accepts a `CachePolicy`; extend it so a
`Mapping[str, CachePolicy]` can key on the method, and default `resources/read` to
`CachePolicy(ttl_ms=0, scope="private")` when nothing is supplied — present on the wire,
"do not cache" in meaning.

## Acceptance criteria

- [ ] A modern `resources/read` result contains `ttlMs` and `cacheScope`.
- [ ] `for_root(..., cache={"resources/read": CachePolicy(ttl_ms=5000)})` reaches the wire.
- [ ] With no policy, `resources/read` returns `ttlMs: 0` and `cacheScope: "private"`.
- [ ] Legacy `resources/read` is byte-identical to today.
- [ ] `resources/templates/list` (once it exists, see `prd-resource-templates.md`) also
      carries the fields.
- [ ] `tests/unit/test_result_shapes_conformance.py` extended to assert the cache fields
      on `resources/read`.
- [ ] `pins = "spec"` scenario `modern/resources-read-cache-fields`.

## Non-goals

- Server-side caching of resource bodies. The spec's fields are an advertisement; the
  server does not have to honour them.
