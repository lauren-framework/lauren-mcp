"""One canonical identity for a server's advertised tool set.

A host approves a tool set once and wants to notice when it changes; a gateway that
cannot parse JSON-RPC wants the same fact over HTTP.  Both need a single digest that is
stable across registration order and computable by either side, so the server and the
client run *the same* canonicaliser: :func:`compute_toolset_digest`.

The digest covers only what a host would approve on: the name, the human-facing text,
the schemas and the annotations.  It is an integrity check, not a signature: it shows
the set changed, not who changed it.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from typing import Any

__all__ = [
    "DIGEST_META_KEY",
    "PREVIOUS_DIGEST_META_KEY",
    "compute_toolset_digest",
]

#: ``_meta`` key carrying the digest in a ``tools/list`` result or a notification.
DIGEST_META_KEY = "lauren-mcp/toolsetDigest"
#: ``_meta`` key carrying the digest the server had before the change.
PREVIOUS_DIGEST_META_KEY = "lauren-mcp/previousToolsetDigest"

#: The fields a host approves. Everything else (ids, ownership, registries) is ignored
#: so an unrelated mutation cannot look like a change to the approved surface.
_COVERED_FIELDS = (
    "name",
    "title",
    "description",
    "inputSchema",
    "outputSchema",
    "annotations",
    "tags",
)


def _from_wire(row: Mapping[str, Any]) -> dict[str, Any]:
    """Project a ``tools/list`` entry onto the covered fields."""
    return {field: row.get(field) for field in _COVERED_FIELDS}


def _from_meta(meta: Any) -> dict[str, Any]:
    """Project a ``McpToolMeta`` onto the covered fields, in the wire's shape."""
    tags = getattr(meta, "tags", None)
    return {
        "name": getattr(meta, "name", None),
        "title": getattr(meta, "title", None),
        "description": getattr(meta, "description", None),
        "inputSchema": getattr(meta, "input_schema", None),
        "outputSchema": getattr(meta, "output_schema", None),
        "annotations": _annotations_of(getattr(meta, "annotations", None)),
        "tags": sorted(tags) if tags else None,
    }


def _annotations_of(annotations: Any) -> Any:
    """Annotations as a plain dict, or ``None`` when there are none."""
    if annotations is None:
        return None
    if hasattr(annotations, "to_dict"):
        return annotations.to_dict()
    return annotations


def compute_toolset_digest(tools: Iterable[Any]) -> str:
    """``sha256:<64 hex>`` over the canonical form of *tools*.

    Accepts either ``McpToolMeta`` objects (server side) or ``tools/list`` entries
    (client side, and the ``_meta`` of a notification).  Sorting by name makes
    registration order irrelevant; sorted keys and fixed separators make both sides
    serialise identically.
    """
    rows = [_from_wire(tool) if isinstance(tool, Mapping) else _from_meta(tool) for tool in tools]
    rows.sort(key=lambda row: str(row.get("name") or ""))
    blob = json.dumps(
        rows, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(blob).hexdigest()
