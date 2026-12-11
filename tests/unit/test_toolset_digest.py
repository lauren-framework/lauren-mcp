"""Canonical toolset digest: stable, covers the approved surface, same meta/wire result."""

from __future__ import annotations

from typing import Any

from lauren_mcp._toolset_digest import compute_toolset_digest
from lauren_mcp.server._handlers import _tool_list_entry
from lauren_mcp.server._meta import McpToolMeta, ToolAnnotations


def _tool(name: str = "read", **over: Any) -> McpToolMeta:
    values: dict[str, Any] = {
        "name": name,
        "description": "Read a thing",
        "input_schema": {"type": "object", "properties": {"id": {"type": "string"}}},
        "method_name": "read",
    }
    values.update(over)
    return McpToolMeta(**values)


def test_digest_is_independent_of_registration_order() -> None:
    assert compute_toolset_digest([_tool("a"), _tool("b")]) == compute_toolset_digest(
        [_tool("b"), _tool("a")]
    )


def test_digest_changes_when_only_description_changes() -> None:
    assert compute_toolset_digest([_tool(description="before")]) != compute_toolset_digest(
        [_tool(description="after")]
    )


def test_digest_covers_annotations_and_tags() -> None:
    base = _tool()
    annotated = _tool(annotations=ToolAnnotations(readOnlyHint=True))
    tagged = _tool(tags=frozenset({"sensitive"}))
    assert compute_toolset_digest([base]) != compute_toolset_digest([annotated])
    assert compute_toolset_digest([base]) != compute_toolset_digest([tagged])


def test_digest_matches_meta_and_wire_entry() -> None:
    meta = _tool(
        title="Read",
        annotations=ToolAnnotations(readOnlyHint=True),
        tags=frozenset({"safe", "read"}),
        output_schema={"type": "string"},
    )
    assert compute_toolset_digest([meta]) == compute_toolset_digest([_tool_list_entry(meta)])


def test_digest_has_sha256_shape() -> None:
    digest = compute_toolset_digest([])
    assert digest.startswith("sha256:")
    assert len(digest) == len("sha256:") + 64


def test_digest_matches_wire_annotations_and_tags() -> None:
    meta = _tool(
        annotations=ToolAnnotations(readOnlyHint=True), tags=frozenset({"a", "b"})
    )
    assert compute_toolset_digest([meta]) == compute_toolset_digest([_tool_list_entry(meta)])
