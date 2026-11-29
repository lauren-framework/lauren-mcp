# JSON Schema dialect

`lauren-mcp` builds the JSON Schema it advertises itself, rather than asking Pydantic for
it, so it can say exactly which dialect it writes. MCP made JSON Schema **2020-12** the
default dialect for schema definitions in `2025-11-25`; every object schema we emit now
declares it at the root:

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "type": "object",
  "properties": {"a": {"type": "integer"}},
  "required": ["a"]
}
```

This covers `inputSchema`, every `outputSchema` route (explicit `output_schema=`,
auto-detected return types, and the `{"result": ...}` wrapper of
`structured_output=True`) and the `requestedSchema` sent by `ctx.elicit(...)`.
`$schema` appears **only at the root**, never inside `$defs`.

A client that ignores `$schema` sees the same keywords as before: `type`, `properties`,
`required`, `$defs`, `$ref`, `prefixItems`, `uniqueItems`, `enum`, `default` and every
constraint keyword keep their spelling.

## What changed in the output

| Type | Before | Now |
|---|---|---|
| any tool schema | no `$schema` | `$schema` at the root |
| `bytes` | `{"type": "string", "format": "byte"}` | `{"type": "string", "contentEncoding": "base64", "contentMediaType": "application/octet-stream"}` |
| recursive Pydantic model | `$defs.Node` was `{"$ref": "#/$defs/Node"}` (a reference to itself) | `$defs.Node` holds the real definition |
| `Path` | `format: "path"` | unchanged (an annotation; validators ignore it) |

`format: byte` is an OpenAPI spelling; JSON Schema 2020-12 describes binary payloads with
`contentEncoding` and `contentMediaType`. Both values mean "base64 text".

## `$ref` bounds

Emitted schemas are checked at decoration time (`strict_refs`, on by default):

- every `#/...` reference must resolve inside the document;
- a definition that is only a reference to itself (a loop with no content) is rejected with
  `SchemaDialectError`; genuine recursion, such as a tree node with its own `properties`,
  is fine;
- the longest chain of definitions a client would resolve is capped by `max_ref_depth`
  (default 64);
- validation keywords written beside a `$ref` are moved into an `allOf`
  (`{"allOf": [{"$ref": ...}], ...}`), so the reference composes the same way for every
  client. Annotations (`description`, `default`, `title`, ...) stay beside the `$ref`.

An `output_schema` dict is checked too, so a typo in a `$ref` fails when the module is
imported instead of at the client.

## Choosing a policy

```python
from lauren_mcp import mcp_tool
from lauren_mcp.schema import SchemaPolicy

@mcp_tool(schema_policy=SchemaPolicy(close_objects=True, nullable="type-null"))
async def create(self, name: str, note: str | None = None) -> dict: ...
```

| Field | Default | Effect |
|---|---|---|
| `dialect` | 2020-12 URI | Written to `$schema`; `None` leaves the dialect undeclared |
| `nullable` | `"omit"` | `str \| None` emits `{"type": "string"}` and absence from `required` carries optionality. `"type-null"` emits `{"type": ["string", "null"]}`; `"anyof"` emits `anyOf: [..., {"type": "null"}]` |
| `close_objects` | `False` | `additionalProperties: false` on objects that declare `properties` (`unevaluatedProperties: false` beside `allOf`/`$ref`), `items: false` after `prefixItems`; never on `dict[K, V]` |
| `strict_refs` | `True` | The `$ref` bounds above |
| `max_ref_depth` | `64` | Cap for the bound above |
| `honor_user_dialect` | `True` | An `output_schema` dict that declares another `$schema` (say draft-07) is returned untouched |
| `binary` | `"content-encoding"` | `"format-byte"` restores `format: byte` |

`LEGACY_POLICY` reproduces the pre-dialect output (no `$schema`, `format: byte`, no `$ref`
checks) for a client that cannot cope with the change:

```python
from lauren_mcp.schema import LEGACY_POLICY

@mcp_tool(schema_policy=LEGACY_POLICY)
async def old_client_tool(self, blob: bytes) -> str: ...
```

Set `LAUREN_MCP_SCHEMA_POLICY=legacy` to apply it to every tool without touching code.

!!! note "Nullable models"
    `nullable` shapes what lauren-mcp builds itself (parameters, dataclasses, TypedDicts).
    Definitions produced by Pydantic or msgspec keep the spelling those libraries emit.

## Writing a schema by hand

`lauren_mcp.schema` has small helpers for `output_schema=` that produce correct 2020-12
without remembering the keyword rules:

```python
from lauren_mcp import mcp_tool
from lauren_mcp.schema import object_schema

@mcp_tool(
    output_schema=object_schema(
        {"card": {"type": "string"}, "cvv": {"type": "string"}},
        dependent_required={"card": ["cvv"]},   # cvv is required whenever card is present
    )
)
async def charge(self) -> dict: ...
```

`object_schema` also takes `required`, `additional_properties`, `dependent_schemas`,
`defs`, `title` and `description`; `array_schema` covers `prefixItems`, `minItems`,
`maxItems`, `uniqueItems`; `binary_schema(media_type)` spells a base64 payload.

Keywords that cannot be derived from an annotation, such as `dependentRequired`, can also be
attached to a parameter with `Annotated[T, Field(json_schema_extra={...})]`.

## Startup validation

At `McpServerModule.for_root()` time every tool's `inputSchema` and `outputSchema` is
checked against the JSON Schema metaschema:

```python
@mcp_server("/mcp", schema_validation="strict")
class Server: ...
```

| Mode | Behaviour |
|---|---|
| `"off"` | nothing |
| `"warn"` (default) | one warning per offending tool, plus an OpenTelemetry span event when a span is recording |
| `"strict"` | `SchemaValidationError` (a `SchemaDialectError`, itself a `ValueError`) |

`LAUREN_MCP_SCHEMA_VALIDATION` supplies the mode when the decorator does not. The check costs
O(tools) at startup and nothing per request. If `jsonschema` is missing, `"warn"` skips it
and `"strict"` raises `ImportError`.

Validating each `tools/call` argument against `inputSchema` remains the client's job: objects
are open by default and rejecting unknown keys would break deployments.
