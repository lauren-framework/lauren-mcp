"""Public helpers for writing JSON Schema 2020-12 by hand.

Pass the result of :func:`object_schema` to ``@mcp_tool(output_schema=...)`` to
get a correct 2020-12 object without remembering the keyword rules::

    from lauren_mcp.schema import object_schema

    @mcp_tool(output_schema=object_schema(
        {"kind": {"enum": ["a", "b"]}, "other": {"type": "string"}},
        required=["kind"],
        dependent_required={"other": ["kind"]},
    ))
    async def probe(self) -> dict: ...

The policy types that steer the emitted dialect are re-exported here:
``SchemaPolicy``, ``LEGACY_POLICY``, ``DEFAULT_POLICY``,
``JSON_SCHEMA_DIALECT`` and ``SchemaDialectError``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from lauren_mcp.server._dialect import (
    DEFAULT_POLICY,
    JSON_SCHEMA_DIALECT,
    LEGACY_POLICY,
    SchemaDialectError,
    SchemaPolicy,
    finalize_object_schema,
)

__all__ = [
    "DEFAULT_POLICY",
    "JSON_SCHEMA_DIALECT",
    "LEGACY_POLICY",
    "SchemaDialectError",
    "SchemaPolicy",
    "array_schema",
    "binary_schema",
    "object_schema",
]


def object_schema(
    properties: Mapping[str, Mapping[str, Any]] | None = None,
    *,
    required: Sequence[str] = (),
    additional_properties: bool | Mapping[str, Any] | None = None,
    dependent_required: Mapping[str, Sequence[str]] | None = None,
    dependent_schemas: Mapping[str, Mapping[str, Any]] | None = None,
    defs: Mapping[str, Mapping[str, Any]] | None = None,
    title: str | None = None,
    description: str | None = None,
    policy: SchemaPolicy | None = None,
    root: bool = True,
) -> dict[str, Any]:
    """Build a JSON Schema 2020-12 object schema.

    Args:
        properties: Property name to subschema.
        required: Names of required properties; each must be in *properties*.
        additional_properties: ``False`` to close the object, ``True``/a schema
            to describe extra keys, ``None`` to leave it unspecified.
        dependent_required: ``{"a": ["b"]}`` means *b* is required when *a* is present.
        dependent_schemas: ``{"a": {...}}`` applies the subschema when *a* is present.
        defs: Shared definitions, emitted as ``$defs`` and reachable by
            ``{"$ref": "#/$defs/Name"}``.
        title / description: Annotations.
        policy: Overrides the default dialect policy.
        root: When ``True`` (default) the result is a finished document that
            declares ``$schema``; pass ``False`` for a nested fragment.

    Raises:
        ValueError: a name in *required* or a key of *dependent_required* is not
            a declared property, or a dependency names an undeclared property.
        SchemaDialectError: a ``$ref`` does not resolve (root documents only).
    """
    props = {k: dict(v) for k, v in (properties or {}).items()}
    missing = [r for r in required if r not in props]
    if missing:
        raise ValueError(f"required names undeclared properties: {missing}")
    schema: dict[str, Any] = {"type": "object"}
    if title is not None:
        schema["title"] = title
    if description is not None:
        schema["description"] = description
    schema["properties"] = props
    if required:
        schema["required"] = list(required)
    if additional_properties is not None:
        schema["additionalProperties"] = (
            additional_properties
            if isinstance(additional_properties, bool)
            else dict(additional_properties)
        )
    if dependent_required:
        for key, deps in dependent_required.items():
            undeclared = [n for n in (key, *deps) if n not in props]
            if undeclared:
                raise ValueError(
                    f"dependent_required[{key!r}] names undeclared properties: {undeclared}"
                )
        schema["dependentRequired"] = {k: list(v) for k, v in dependent_required.items()}
    if dependent_schemas:
        schema["dependentSchemas"] = {k: dict(v) for k, v in dependent_schemas.items()}
    if defs:
        schema["$defs"] = {k: dict(v) for k, v in defs.items()}
    if not root:
        return schema
    return finalize_object_schema(schema, policy or DEFAULT_POLICY)


def array_schema(
    items: Mapping[str, Any] | None = None,
    *,
    prefix_items: Sequence[Mapping[str, Any]] | None = None,
    min_items: int | None = None,
    max_items: int | None = None,
    unique_items: bool = False,
    closed: bool = False,
) -> dict[str, Any]:
    """Build a JSON Schema 2020-12 array fragment.

    *prefix_items* describes positional elements (a tuple); *closed* adds
    ``items: false`` after them ("nothing past the prefix").  *items* and
    *closed* are mutually exclusive when *prefix_items* is given.
    """
    schema: dict[str, Any] = {"type": "array"}
    if prefix_items is not None:
        schema["prefixItems"] = [dict(p) for p in prefix_items]
    if items is not None:
        if closed:
            raise ValueError("items and closed=True are mutually exclusive")
        schema["items"] = dict(items)
    elif closed:
        schema["items"] = False
    if min_items is not None:
        schema["minItems"] = min_items
    if max_items is not None:
        schema["maxItems"] = max_items
    if unique_items:
        schema["uniqueItems"] = True
    return schema


def binary_schema(media_type: str = "application/octet-stream") -> dict[str, Any]:
    """Build the 2020-12 spelling of a base64 binary payload (``contentEncoding``)."""
    return {"type": "string", "contentEncoding": "base64", "contentMediaType": media_type}
