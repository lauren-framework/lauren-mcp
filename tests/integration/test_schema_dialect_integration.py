"""``tools/list`` and elicitation carry the 2020-12 dialect end to end."""

from __future__ import annotations

import dataclasses
import json
from typing import Any

import pytest
from lauren import LaurenFactory, module
from lauren.testing import TestClient

from lauren_mcp import McpServerModule, mcp_server, mcp_tool
from lauren_mcp._era import META_REVISION_KEY
from lauren_mcp._mcp_version import MODERN
from lauren_mcp._server._context import build_elicitation_schema
from lauren_mcp.server._dialect import JSON_SCHEMA_DIALECT, SchemaDialectError

_META = {"_meta": {META_REVISION_KEY: MODERN}}

pydantic = pytest.importorskip("pydantic", reason="requires pydantic")


class Node(pydantic.BaseModel):
    value: int
    children: list[Node] = []


Node.model_rebuild()


@dataclasses.dataclass
class Point:
    x: int
    y: int = 0


@mcp_server("/mcp")
class _Server:
    @mcp_tool()
    async def add(self, a: int, b: int = 1) -> int:
        """Add."""
        return a + b

    @mcp_tool()
    async def walk(self, root: Node) -> Node:
        """Walk a tree."""
        return root

    @mcp_tool()
    async def where(self, p: Point) -> Point:
        """Point."""
        return p

    @mcp_tool(structured_output=True)
    async def blob(self, data: bytes) -> bytes:
        """Bytes."""
        return data

    @mcp_tool(output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}})
    async def declared(self) -> dict[str, Any]:
        """Declared dict."""
        return {"ok": True}


def _list_tools(server: type) -> list[dict[str, Any]]:
    @module(imports=[McpServerModule.for_root(server, transport="streamable")])
    class _App:
        pass

    client = TestClient(LaurenFactory.create(_App))
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": _META}
    r = client.post(
        "/mcp/",
        content=json.dumps(body).encode(),
        headers={"content-type": "application/json"},
    )
    assert r.status_code == 200
    tools: list[dict[str, Any]] = r.json()["result"]["tools"]
    return tools


def test_every_listed_schema_declares_the_dialect() -> None:
    tools = _list_tools(_Server)
    assert {t["name"] for t in tools} == {"add", "walk", "where", "blob", "declared"}
    for tool in tools:
        for key in ("inputSchema", "outputSchema"):
            if key in tool:
                schema = json.loads(json.dumps(tool[key]))
                assert schema["$schema"] == JSON_SCHEMA_DIALECT, (tool["name"], key)
                for entry in schema.get("$defs", {}).values():
                    assert "$schema" not in entry


def test_listed_schemas_are_valid_2020_12() -> None:
    validators = pytest.importorskip("jsonschema").validators
    for tool in _list_tools(_Server):
        for key in ("inputSchema", "outputSchema"):
            if key in tool:
                validators.Draft202012Validator.check_schema(tool[key])


def test_recursive_tool_lists_real_definition() -> None:
    walk = next(t for t in _list_tools(_Server) if t["name"] == "walk")
    node = walk["inputSchema"]["$defs"]["Node"]
    assert node["properties"]["children"]["items"] == {"$ref": "#/$defs/Node"}


def test_elicitation_schema_declares_dialect() -> None:
    @dataclasses.dataclass
    class Form:
        name: str
        age: int = 0

    scalar = build_elicitation_schema(str)
    form = build_elicitation_schema(Form)
    assert scalar is not None and form is not None
    assert scalar["$schema"] == form["$schema"] == JSON_SCHEMA_DIALECT
    assert form["required"] == ["name"]


def test_strict_validation_does_not_fire_on_own_schemas(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LAUREN_MCP_SCHEMA_VALIDATION", "strict")
    assert len(_list_tools(_Server)) == 5


def test_strict_validation_refuses_invalid_schema() -> None:
    @mcp_server("/mcp", schema_validation="strict")
    class Bad:
        @mcp_tool(output_schema={"type": "object", "properties": {"a": {"type": "string"}}})
        async def t(self) -> dict[str, Any]:
            return {}

    # Break the advertised schema after decoration, as a user mutating metadata would.
    from lauren_mcp.server._meta import MCP_TOOL_META

    getattr(Bad.t, MCP_TOOL_META).input_schema["properties"] = {"a": {"type": "nonsense"}}
    with pytest.raises(SchemaDialectError, match="not a valid JSON Schema"):
        McpServerModule.for_root(Bad)


def test_strict_refs_refuse_dangling_output_ref_at_decoration() -> None:
    with pytest.raises(SchemaDialectError):

        class Dangling:
            @mcp_tool(output_schema={"properties": {"a": {"$ref": "#/$defs/Nope"}}})
            async def t(self) -> dict[str, Any]:
                return {}
