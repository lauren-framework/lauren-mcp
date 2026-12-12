# PRD: advertise templated resources as templates

**Status:** open · **Found by:** external review, 2026-12-12 · **Severity:** P1

## Problem

A resource declared with a URI template is published as a *concrete* resource, and the
method that should list it does not exist.

`make_resources_list_handler` (`server/_handlers.py:1250`) emits every declared resource
into `resources/list`:

```json
{"uri": "memory://conversations/{conversation_id}", "name": "conversation"}
```

`Resource.uri` must be a concrete URI. Templated metadata belongs in `ResourceTemplate`:

```ts
export interface ResourceTemplate extends BaseMetadata, Icons {
  uriTemplate: string;   // RFC 6570
  description?: string;
  mimeType?: string;
}
```

and is served by `resources/templates/list`. That method is **never registered**
(`grep templates src/lauren_mcp/server/_module.py` → nothing), so a client asking for it
gets `-32601`.

The result: a client renders a bogus resource it cannot read, and cannot discover the
template that would let it construct a valid URI. The official interoperability suite's
"resources-templates-read" scenario passes only because it calls `resources/read`
directly with a URI it built itself.

## Goals

1. Split templated resources out of `resources/list`.
2. Register `resources/templates/list` returning `{"resourceTemplates": [...]}`.
3. Keep `resources/list` byte-identical for a server with no templates.
4. Make `resources/read` continue to resolve a URI against the template.

## Design

`McpResourceMeta` already knows whether it is templated — a URI containing `{` is a
template. `for_root()` partitions the catalogue:

```python
concrete  = [r for r in metas if "{" not in r.uri_template]
templated = [r for r in metas if "{" in r.uri_template]
handler_concrete = make_resources_list_handler(concrete)
handler_templates = make_templates_list_handler(templated)   # {"resourceTemplates": [...]}
dispatcher.register("resources/templates/list", handler_templates)
```

Reading is unaffected: `_uri.py` already compiles the template and matches request URIs.

## Acceptance criteria

- [ ] `grep -c 'resources/templates/list' src/lauren_mcp/server/_module.py` ≥1.
- [ ] `resources/list` contains no `uri` containing `{`.
- [ ] `resources/templates/list` returns `{"resourceTemplates": [{"uriTemplate": ..., "name": ...}]}`
      with the template unrendered.
- [ ] Every template in `resources/templates/list` is readable via a rendered URI.
- [ ] A server with only concrete resources returns `{"resourceTemplates": []}` and its
      `resources/list` is unchanged.
- [ ] Legacy and modern eras both answer the method.
- [ ] New `tests/integration/test_resource_templates.py`.
- [ ] `pins = "spec"` scenario `legacy/resources-templates-list` (currently `-32601`).

## Compatibility

A client that was (incorrectly) reading a templated URI out of `resources/list` loses it.
That is the point, and `resources/templates/list` is where it should have been looking —
but it is worth a `CHANGELOG` note under "Fixed".
