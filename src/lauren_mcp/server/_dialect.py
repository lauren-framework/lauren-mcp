"""JSON Schema 2020-12 dialect declaration, policy and structural checks.

Every object schema ``lauren-mcp`` puts on the wire (``inputSchema``,
``outputSchema``, elicitation ``requestedSchema``) passes through
:func:`finalize_object_schema` at the *edge* where it is assembled.  The
:class:`~lauren_mcp.server._schema.SchemaBuilder` keeps returning bare
fragments; this module decides what the finished document looks like:

* ``$schema`` is stamped once, at the root, and never inside ``$defs``;
* a legacy ``definitions`` map is folded into ``$defs`` and its ``#/definitions/``
  references rewritten;
* non-annotation keywords that sit beside a ``$ref`` are moved into an
  ``allOf`` so the reference composes the same way in every dialect;
* every in-document ``$ref`` must resolve, a ``$ref`` that only points at
  itself (a loop with no content) is rejected, and resolution depth is capped;
* objects are optionally closed (``close_objects``).

Standard library only: nothing here imports ``jsonschema``.
"""

from __future__ import annotations

import copy
import os
import typing
import urllib.parse
from dataclasses import dataclass
from typing import Any, Literal

JSON_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"

#: Keywords that may sit beside ``$ref`` without changing how it composes
#: (2020-12 section 10.3 applies the rest, older dialects ignore them, so the
#: finalizer moves everything else into an ``allOf``).
_REF_SIBLING_ANNOTATIONS = frozenset(
    {
        "$comment",
        "$id",
        "$schema",
        "$defs",
        "title",
        "description",
        "default",
        "deprecated",
        "readOnly",
        "writeOnly",
        "examples",
    }
)

# Subschema-bearing keywords, by shape.
_SCHEMA_KEYWORDS = (
    "items",
    "additionalProperties",
    "unevaluatedProperties",
    "unevaluatedItems",
    "contains",
    "not",
    "if",
    "then",
    "else",
    "propertyNames",
    "contentSchema",
)
_SCHEMA_LIST_KEYWORDS = ("allOf", "anyOf", "oneOf", "prefixItems")
_SCHEMA_MAP_KEYWORDS = ("properties", "patternProperties", "$defs", "dependentSchemas")

_NULLABLE_MODES = ("omit", "type-null", "anyof")


class SchemaDialectError(ValueError):
    """An emitted schema violates a dialect or ``$ref`` bound."""


@dataclass(frozen=True)
class SchemaPolicy:
    """How lauren-mcp spells the JSON Schema it emits.

    Attributes:
        dialect: ``$schema`` URI stamped at the root of every emitted object
            schema, or ``None`` to leave the dialect undeclared.
        nullable: Spelling of ``X | None``: ``"omit"`` (default) emits ``X`` and
            lets the absence of ``required`` carry optionality; ``"type-null"``
            emits ``{"type": [..., "null"]}`` where ``X`` is a plain typed
            schema (falling back to ``anyOf``); ``"anyof"`` always emits
            ``{"anyOf": [X, {"type": "null"}]}``.
        close_objects: Emit ``additionalProperties: false`` on object schemas
            that declare ``properties`` (``unevaluatedProperties: false`` beside
            composition), and ``items: false`` after ``prefixItems``.  Never
            applied to ``dict[K, V]``.
        strict_refs: Enforce the ``$ref`` bounds (dangling targets, content-free
            loops, depth) and normalise ``$ref`` siblings.
        max_ref_depth: Longest chain of definitions a ``$ref`` may traverse.
        honor_user_dialect: An ``output_schema`` dict that declares a different
            ``$schema`` is returned verbatim.
        binary: Spelling of ``bytes``: ``"content-encoding"`` (2020-12
            ``contentEncoding``/``contentMediaType``) or ``"format-byte"`` (the
            OpenAPI ``format: byte`` older releases emitted).
    """

    dialect: str | None = JSON_SCHEMA_DIALECT
    nullable: Literal["omit", "type-null", "anyof"] = "omit"
    close_objects: bool = False
    strict_refs: bool = True
    max_ref_depth: int = 64
    honor_user_dialect: bool = True
    binary: Literal["content-encoding", "format-byte"] = "content-encoding"

    def __post_init__(self) -> None:
        if self.nullable not in _NULLABLE_MODES:
            raise ValueError(f"nullable must be one of {_NULLABLE_MODES}, got {self.nullable!r}")
        if self.binary not in ("content-encoding", "format-byte"):
            raise ValueError(f"binary must be 'content-encoding' or 'format-byte': {self.binary!r}")
        if self.max_ref_depth < 1:
            raise ValueError("max_ref_depth must be >= 1")


#: Reproduces the pre-dialect output: no ``$schema``, ``format: byte``, no ``$ref`` checks.
LEGACY_POLICY = SchemaPolicy(dialect=None, strict_refs=False, binary="format-byte")
DEFAULT_POLICY = SchemaPolicy()

#: Environment variable selecting the global policy (``legacy`` or ``default``).
POLICY_ENV_VAR = "LAUREN_MCP_SCHEMA_POLICY"


def resolve_policy(policy: SchemaPolicy | None = None) -> SchemaPolicy:
    """Return *policy*, else the policy named by ``LAUREN_MCP_SCHEMA_POLICY``, else the default."""
    if policy is not None:
        return policy
    choice = os.environ.get(POLICY_ENV_VAR, "").strip().lower()
    if choice == "legacy":
        return LEGACY_POLICY
    return DEFAULT_POLICY


# ---------------------------------------------------------------------------
# Walking
# ---------------------------------------------------------------------------


def _iter_subschemas(node: dict[str, Any]) -> typing.Iterator[dict[str, Any]]:
    """Yield the direct child schemas of *node* (never ``enum``/``const``/``default`` data)."""
    for kw in _SCHEMA_KEYWORDS:
        child = node.get(kw)
        if isinstance(child, dict):
            yield child
        elif isinstance(child, list) and kw == "items":  # pre-2020 tuple form
            yield from (c for c in child if isinstance(c, dict))
    for kw in _SCHEMA_LIST_KEYWORDS:
        children = node.get(kw)
        if isinstance(children, list):
            yield from (c for c in children if isinstance(c, dict))
    for kw in _SCHEMA_MAP_KEYWORDS:
        mapping = node.get(kw)
        if isinstance(mapping, dict):
            yield from (c for c in mapping.values() if isinstance(c, dict))


def _walk(node: dict[str, Any]) -> typing.Iterator[dict[str, Any]]:
    """Yield *node* and every schema below it, depth first."""
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(_iter_subschemas(current))


# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------

_LEGACY_DEFS_KEY = "".join(("def", "initions"))  # pre-2019 spelling of ``$defs``
_LEGACY_REF_PREFIX = f"#/{_LEGACY_DEFS_KEY}/"


def normalize_defs(schema: dict[str, Any]) -> dict[str, Any]:
    """Fold a legacy definitions map into ``$defs`` and rewrite its references, in place.

    A model emitted by an old Pydantic must not leak a draft-07 shape through
    the 2020-12 path.  Existing ``$defs`` entries win over a legacy entry of the
    same name.  Returns *schema* for chaining.
    """
    legacy = schema.pop(_LEGACY_DEFS_KEY, None)
    if isinstance(legacy, dict) and legacy:
        defs = schema.setdefault("$defs", {})
        for name, body in legacy.items():
            defs.setdefault(name, body)
    for node in _walk(schema):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith(_LEGACY_REF_PREFIX):
            node["$ref"] = "#/$defs/" + ref[len(_LEGACY_REF_PREFIX) :]
    return schema


def _split_ref_siblings(schema: dict[str, Any]) -> None:
    """Move validation keywords sitting beside ``$ref`` into an ``allOf`` wrapper, in place."""
    for node in _walk(schema):
        if "$ref" not in node:
            continue
        extra = {k: v for k, v in node.items() if k != "$ref" and k not in _REF_SIBLING_ANNOTATIONS}
        if not extra:
            continue
        ref = node.pop("$ref")
        for key in extra:
            del node[key]
        prior_all_of = extra.pop("allOf", [])
        node["allOf"] = [{"$ref": ref}, *prior_all_of]
        node.update(extra)


# ---------------------------------------------------------------------------
# $ref checks
# ---------------------------------------------------------------------------


def _anchors(schema: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for node in _walk(schema):
        for key in ("$anchor", "$dynamicAnchor"):
            value = node.get(key)
            if isinstance(value, str):
                out.add(value)
    return out


def _resolve_pointer(schema: dict[str, Any], fragment: str) -> Any:
    """Resolve a JSON Pointer *fragment* (the part after ``#``) inside *schema*."""
    target: Any = schema
    if fragment == "":
        return target
    for raw in fragment[1:].split("/"):
        token = urllib.parse.unquote(raw).replace("~1", "/").replace("~0", "~")
        if isinstance(target, dict) and token in target:
            target = target[token]
        elif isinstance(target, list) and token.isdigit() and int(token) < len(target):
            target = target[int(token)]
        else:
            raise KeyError(fragment)
    return target


def check_ref_targets(schema: dict[str, Any]) -> None:
    """Raise :class:`SchemaDialectError` when an in-document ``$ref`` does not resolve.

    External references (anything not starting with ``#``) cannot be verified
    here and are left alone.
    """
    anchors: set[str] | None = None
    for node in _walk(schema):
        ref = node.get("$ref")
        if not isinstance(ref, str) or not ref.startswith("#"):
            continue
        fragment = ref[1:]
        if fragment.startswith("/") or fragment == "":
            try:
                _resolve_pointer(schema, fragment)
            except KeyError:
                raise SchemaDialectError(f"$ref {ref!r} does not resolve in this schema") from None
        else:
            if anchors is None:
                anchors = _anchors(schema)
            if fragment not in anchors:
                raise SchemaDialectError(f"$ref {ref!r} names no $anchor in this schema")


def _local_def_name(ref: Any) -> str | None:
    if isinstance(ref, str) and ref.startswith("#/$defs/"):
        name = ref[len("#/$defs/") :]
        if "/" not in name:
            return urllib.parse.unquote(name).replace("~1", "/").replace("~0", "~")
    return None


def _refs_in(node: Any) -> list[str]:
    """Names of every ``#/$defs/<name>`` target referenced anywhere under *node*."""
    found: list[str] = []
    if not isinstance(node, dict):
        return found
    for sub in _walk(node):
        name = _local_def_name(sub.get("$ref"))
        if name is not None:
            found.append(name)
    return found


def check_ref_depth(schema: dict[str, Any], policy: SchemaPolicy = DEFAULT_POLICY) -> None:
    """Bound ``$ref`` resolution and reject loops that carry no content.

    ``$defs`` is treated as a graph.  A definition whose whole body is a bare
    ``$ref`` (annotations aside) is an alias; following aliases back to a node
    already visited is a content-free cycle and raises.  Genuine recursion (a
    definition with its own ``properties`` that refers to itself) is fine.  The
    longest chain of distinct definitions a resolver would traverse may not
    exceed ``policy.max_ref_depth``.
    """
    defs = schema.get("$defs")
    if not isinstance(defs, dict):
        return

    # (a) alias loops: {"A": {"$ref": "#/$defs/A"}}
    for start in defs:
        seen = [start]
        current = start
        while True:
            body = defs.get(current)
            if not isinstance(body, dict):
                break
            keys = set(body) - _REF_SIBLING_ANNOTATIONS
            target = _local_def_name(body.get("$ref")) if keys == {"$ref"} else None
            if target is None:
                break
            if target in seen:
                raise SchemaDialectError(
                    f"$ref cycle at #/$defs/{target} with no lexical content "
                    f"({' -> '.join(seen + [target])})"
                )
            seen.append(target)
            current = target

    # (b) depth: longest chain of distinct definitions, back edges (recursion) excluded.
    edges = {name: list(dict.fromkeys(_refs_in(body))) for name, body in defs.items()}
    heights: dict[str, int] = {}
    limit = policy.max_ref_depth

    def height(name: str, on_stack: tuple[str, ...]) -> int:
        if name in heights:
            return heights[name]
        if len(on_stack) + 1 > limit:
            raise SchemaDialectError(
                f"$ref resolution depth exceeds max_ref_depth={limit} at #/$defs/{name}"
            )
        best = 1
        for child in edges.get(name, ()):
            if child in on_stack or child == name or child not in edges:
                continue
            best = max(best, 1 + height(child, (*on_stack, name)))
        heights[name] = best
        return best

    roots = _refs_in({k: v for k, v in schema.items() if k != "$defs"})
    for name in dict.fromkeys(roots) if roots else edges:
        if name in edges:
            height(name, ())


# ---------------------------------------------------------------------------
# Closing
# ---------------------------------------------------------------------------

_COMPOSITION = ("allOf", "anyOf", "oneOf", "$ref", "if", "then", "else")


def _close_objects(schema: dict[str, Any]) -> None:
    for node in _walk(schema):
        if "prefixItems" in node and "items" not in node:
            node["items"] = False
        if "additionalProperties" in node or "unevaluatedProperties" in node:
            continue
        is_object = "properties" in node or node.get("type") == "object" and "allOf" in node
        if not is_object:
            continue
        if any(k in node for k in _COMPOSITION):
            # additionalProperties cannot see properties declared in a sibling
            # subschema, so close with unevaluatedProperties instead.
            node["unevaluatedProperties"] = False
        else:
            node["additionalProperties"] = False


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def declared_dialect(schema: dict[str, Any]) -> str | None:
    """Return the ``$schema`` a user-supplied *schema* declares, if any."""
    value = schema.get("$schema")
    return value if isinstance(value, str) else None


def finalize_object_schema(
    schema: dict[str, Any], policy: SchemaPolicy = DEFAULT_POLICY
) -> dict[str, Any]:
    """Return a finished copy of *schema*: normalised, checked, closed, dialect stamped.

    ``$schema`` is written at the root only (``setdefault``: a root that already
    declares one keeps it).  The input is never mutated.

    Raises:
        SchemaDialectError: ``strict_refs`` is on and a ``$ref`` dangles, loops
            without content, or is resolved deeper than ``max_ref_depth``.
    """
    out = copy.deepcopy(schema)
    normalize_defs(out)
    if policy.strict_refs:
        _split_ref_siblings(out)
        check_ref_targets(out)
        check_ref_depth(out, policy)
    if policy.close_objects:
        _close_objects(out)
    if policy.dialect is not None and "$schema" not in out:
        out = {"$schema": policy.dialect, **out}
    return out
