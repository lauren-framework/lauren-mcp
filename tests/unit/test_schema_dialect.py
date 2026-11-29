"""JSON Schema 2020-12 dialect declaration, policy and $ref bounds (PRD #13)."""

from __future__ import annotations

import copy
import dataclasses
import json
import logging
from typing import Annotated, TypedDict

import pytest

from lauren_mcp import McpToolContext, mcp_server, mcp_tool
from lauren_mcp.schema import (
    DEFAULT_POLICY,
    JSON_SCHEMA_DIALECT,
    LEGACY_POLICY,
    SchemaDialectError,
    SchemaPolicy,
    array_schema,
    binary_schema,
    object_schema,
)
from lauren_mcp.server._decorators import _auto_output_schema, _build_schema, _resolve_output_schema
from lauren_mcp.server._dialect import (
    check_ref_depth,
    check_ref_targets,
    finalize_object_schema,
    normalize_defs,
    resolve_policy,
)
from lauren_mcp.server._meta import MCP_SERVER_META, MCP_TOOL_META
from lauren_mcp.server._schema import SchemaBuilder

pydantic = pytest.importorskip("pydantic", reason="requires pydantic")
BaseModel = pydantic.BaseModel
Field = pydantic.Field


async def _noop(a: int, b: str = "x") -> None: ...


def _input(fn, policy=None):
    return _build_schema(fn, policy)[2]


def _strip(node):
    """Collect every ``$schema`` key path in *node* (root excluded)."""
    found = []

    def walk(n, path):
        if isinstance(n, dict):
            for k, v in n.items():
                if k == "$schema" and path:
                    found.append(path)
                walk(v, (*path, k))
        elif isinstance(n, list):
            for i, v in enumerate(n):
                walk(v, (*path, i))

    walk(node, ())
    return found


class Node(BaseModel):
    value: int
    children: list[Node] = []


Node.model_rebuild()


class A(BaseModel):
    b: B | None = None


class B(BaseModel):
    a: A | None = None


A.model_rebuild()
B.model_rebuild()


@dataclasses.dataclass
class Point:
    x: int
    y: int = 0


class Movie(TypedDict):
    title: str


def test_dialect_constant() -> None:
    assert JSON_SCHEMA_DIALECT == "https://json-schema.org/draft/2020-12/schema"
    assert DEFAULT_POLICY.dialect == JSON_SCHEMA_DIALECT
    assert LEGACY_POLICY.dialect is None


def test_inputschema_declares_dialect() -> None:
    schema = _input(_noop)
    assert schema["$schema"] == JSON_SCHEMA_DIALECT
    assert list(schema)[0] == "$schema"


def test_defs_entries_have_no_schema_key() -> None:
    async def tool(p: Point, n: Node, m: Movie) -> None: ...

    schema = _input(tool)
    assert {"Point", "Node", "Movie"} <= set(schema["$defs"])
    assert _strip(schema) == []


def test_legacy_policy_reproduces_undeclared_dialect() -> None:
    schema = _input(_noop, LEGACY_POLICY)
    assert "$schema" not in schema


def test_env_selects_legacy_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LAUREN_MCP_SCHEMA_POLICY", "legacy")
    assert resolve_policy() is LEGACY_POLICY
    assert "$schema" not in _input(_noop)
    assert resolve_policy(DEFAULT_POLICY) is DEFAULT_POLICY
    monkeypatch.delenv("LAUREN_MCP_SCHEMA_POLICY")
    assert resolve_policy() is DEFAULT_POLICY


def test_finalize_does_not_mutate_input() -> None:
    src = {"type": "object", "properties": {"a": {"type": "string"}}}
    before = copy.deepcopy(src)
    out = finalize_object_schema(src)
    assert src == before and out is not src


def test_finalize_is_idempotent() -> None:
    once = finalize_object_schema({"type": "object", "properties": {}})
    assert finalize_object_schema(once) == once


# ---- recursion -------------------------------------------------------------


def test_recursive_pydantic_model_terminates() -> None:
    builder = SchemaBuilder()
    assert builder.build(Node) == {"$ref": "#/$defs/Node"}
    node = builder.defs["Node"]
    assert "properties" in node
    assert node["properties"]["children"]["items"] == {"$ref": "#/$defs/Node"}
    assert node != {"$ref": "#/$defs/Node"}


def test_recursive_model_inputschema_passes_ref_checks() -> None:
    async def tool(root: Node) -> None: ...

    schema = _input(tool)
    check_ref_targets(schema)
    check_ref_depth(schema)
    assert schema["$defs"]["Node"]["properties"]["value"]["type"] == "integer"


def test_mutually_recursive_pair() -> None:
    async def tool(a: A) -> None: ...

    schema = _input(tool)
    assert "properties" in schema["$defs"]["A"]
    assert "properties" in schema["$defs"]["B"]
    assert not any(set(v) == {"$ref"} for v in schema["$defs"].values())


@dataclasses.dataclass
class Tree:
    left: Tree | None = None


def test_dataclass_recursion_unchanged() -> None:
    async def tool(t: Tree) -> None: ...

    schema = _input(tool)
    left = schema["$defs"]["Tree"]["properties"]["left"]
    assert left["$ref"] == "#/$defs/Tree"
    assert schema["$defs"]["Tree"]["properties"] != {}


# ---- bytes / path / nullable ----------------------------------------------


def test_bytes_uses_content_encoding() -> None:
    assert SchemaBuilder().build(bytes) == {
        "type": "string",
        "contentEncoding": "base64",
        "contentMediaType": "application/octet-stream",
    }
    assert SchemaBuilder(LEGACY_POLICY).build(bytes) == {"type": "string", "format": "byte"}
    assert binary_schema("image/png")["contentMediaType"] == "image/png"


def test_path_format_survives_as_annotation() -> None:
    import pathlib

    assert SchemaBuilder().build(pathlib.Path) == {"type": "string", "format": "path"}


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("omit", {"type": "string"}),
        ("type-null", {"type": ["string", "null"]}),
        ("anyof", {"anyOf": [{"type": "string"}, {"type": "null"}]}),
    ],
)
def test_nullable_policies(mode: str, expected: dict) -> None:
    policy = SchemaPolicy(nullable=mode)  # type: ignore[arg-type]

    async def tool(name: str | None = None) -> None: ...

    prop = _input(tool, policy)["properties"]["name"]
    assert {k: v for k, v in prop.items() if k != "default"} == expected

    @dataclasses.dataclass
    class Rec:
        name: str | None = None

    async def tool2(r: Rec) -> None: ...

    tool2.__annotations__["r"] = Rec
    inner = _input(tool2, policy)["$defs"]["Rec"]["properties"]["name"]
    assert {k: v for k, v in inner.items() if k != "default"} == expected


def test_type_null_falls_back_to_anyof_for_refs() -> None:
    policy = SchemaPolicy(nullable="type-null")

    async def tool(p: Point | None = None) -> None: ...

    prop = _input(tool, policy)["properties"]["p"]
    assert prop["anyOf"] == [{"$ref": "#/$defs/Point"}, {"type": "null"}]


def test_invalid_policy_values_rejected() -> None:
    with pytest.raises(ValueError):
        SchemaPolicy(nullable="maybe")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        SchemaPolicy(binary="b64")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        SchemaPolicy(max_ref_depth=0)


# ---- definitions / refs ---------------------------------------------------


def test_definitions_are_rewritten() -> None:
    legacy_key = "".join(("def", "initions"))
    schema = {
        "type": "object",
        "properties": {"p": {"$ref": f"#/{legacy_key}/P"}},
        legacy_key: {"P": {"type": "string"}},
    }
    out = finalize_object_schema(schema)
    assert legacy_key not in out
    assert out["$defs"] == {"P": {"type": "string"}}
    assert out["properties"]["p"] == {"$ref": "#/$defs/P"}
    normalize_defs(schema)  # also usable directly, in place
    assert legacy_key not in schema


def test_ref_sibling_moved_into_allof() -> None:
    schema = {
        "type": "object",
        "properties": {
            "addr": {
                "$ref": "#/$defs/Address",
                "properties": {"zip": {"type": "string"}},
                "required": ["zip"],
                "description": "kept beside the ref",
            }
        },
        "$defs": {"Address": {"type": "object", "properties": {"street": {"type": "string"}}}},
    }
    addr = finalize_object_schema(schema)["properties"]["addr"]
    assert addr == {
        "allOf": [{"$ref": "#/$defs/Address"}],
        "properties": {"zip": {"type": "string"}},
        "required": ["zip"],
        "description": "kept beside the ref",
    }


def test_ref_annotation_siblings_untouched() -> None:
    schema = {
        "type": "object",
        "properties": {"a": {"$ref": "#/$defs/X", "description": "d", "default": None}},
        "$defs": {"X": {"type": "string"}},
    }
    assert finalize_object_schema(schema)["properties"]["a"] == {
        "$ref": "#/$defs/X",
        "description": "d",
        "default": None,
    }


def test_ref_sibling_merges_existing_allof() -> None:
    schema = {
        "properties": {"a": {"$ref": "#/$defs/X", "allOf": [{"minLength": 1}]}},
        "$defs": {"X": {"type": "string"}},
    }
    got = finalize_object_schema(schema)["properties"]["a"]
    assert got == {"allOf": [{"$ref": "#/$defs/X"}, {"minLength": 1}]}


def test_ref_cycle_rejected() -> None:
    schema = {
        "type": "object",
        "properties": {"root": {"$ref": "#/$defs/Node"}},
        "$defs": {"Node": {"$ref": "#/$defs/Node"}},
    }
    with pytest.raises(SchemaDialectError, match="no lexical content"):
        finalize_object_schema(schema)
    two = {
        "properties": {"r": {"$ref": "#/$defs/A"}},
        "$defs": {"A": {"$ref": "#/$defs/B"}, "B": {"$ref": "#/$defs/A"}},
    }
    with pytest.raises(SchemaDialectError, match="no lexical content"):
        finalize_object_schema(two)


def test_genuine_recursion_allowed() -> None:
    schema = {
        "properties": {"r": {"$ref": "#/$defs/N"}},
        "$defs": {"N": {"type": "object", "properties": {"n": {"$ref": "#/$defs/N"}}}},
    }
    finalize_object_schema(schema)


def test_dangling_ref_rejected() -> None:
    with pytest.raises(SchemaDialectError, match="does not resolve"):
        finalize_object_schema({"properties": {"a": {"$ref": "#/$defs/Missing"}}})


def test_other_ref_forms() -> None:
    ok = {
        "properties": {
            "a": {"$ref": "#/properties/b"},
            "b": {"type": "string"},
            "c": {"$ref": "#"},
            "d": {"$ref": "https://example.com/other.json"},
            "e": {"$ref": "#frag"},
            "f": {"$anchor": "frag", "type": "integer"},
        }
    }
    finalize_object_schema(ok)
    with pytest.raises(SchemaDialectError, match="names no"):
        finalize_object_schema({"properties": {"e": {"$ref": "#nope"}}})


def _chain(n: int) -> dict:
    defs = {f"D{i}": {"$ref": f"#/$defs/D{i + 1}"} for i in range(n - 1)}
    defs[f"D{n - 1}"] = {"type": "string"}
    return {"type": "object", "properties": {"r": {"$ref": "#/$defs/D0"}}, "$defs": defs}


def test_ref_depth_cap() -> None:
    finalize_object_schema(_chain(60))
    with pytest.raises(SchemaDialectError, match="max_ref_depth"):
        finalize_object_schema(_chain(70))
    finalize_object_schema(_chain(70), SchemaPolicy(max_ref_depth=100))
    finalize_object_schema(_chain(70), SchemaPolicy(strict_refs=False))


def test_non_strict_refs_skip_checks() -> None:
    bad = {"properties": {"a": {"$ref": "#/$defs/Missing", "type": "string"}}}
    out = finalize_object_schema(bad, SchemaPolicy(strict_refs=False))
    assert out["properties"]["a"]["type"] == "string"


def test_enum_and_default_data_are_not_walked() -> None:
    schema = {
        "properties": {"a": {"enum": [{"$ref": "#/nowhere"}], "default": {"$ref": "#/nowhere"}}}
    }
    finalize_object_schema(schema)


# ---- closure ---------------------------------------------------------------


def test_close_objects() -> None:
    policy = SchemaPolicy(close_objects=True)

    async def tool(p: Point, d: dict[str, int], t: tuple[int, str]) -> None: ...

    schema = _input(tool, policy)
    assert schema["additionalProperties"] is False
    assert schema["$defs"]["Point"]["additionalProperties"] is False
    assert schema["properties"]["d"]["additionalProperties"] == {"type": "integer"}
    assert schema["properties"]["t"]["items"] is False
    assert "additionalProperties" not in _input(tool)


def test_close_objects_uses_unevaluated_beside_composition() -> None:
    schema = {
        "type": "object",
        "allOf": [{"$ref": "#/$defs/Base"}],
        "properties": {"extra": {"type": "string"}},
        "$defs": {"Base": {"type": "object", "properties": {"id": {"type": "integer"}}}},
    }
    out = finalize_object_schema(schema, SchemaPolicy(close_objects=True))
    assert out["unevaluatedProperties"] is False
    assert "additionalProperties" not in out
    assert out["$defs"]["Base"]["additionalProperties"] is False


# ---- passthrough and helpers ----------------------------------------------


def test_dependent_required_passthrough() -> None:
    async def tool(
        card: Annotated[
            str | None, Field(json_schema_extra={"dependentRequired": {"card": ["cvv"]}})
        ] = None,
    ) -> None: ...

    prop = _input(tool)["properties"]["card"]
    assert prop["dependentRequired"] == {"card": ["cvv"]}


def test_object_schema_helper() -> None:
    schema = object_schema(
        {"kind": {"type": "string"}, "other": {"type": "string"}},
        required=["kind"],
        dependent_required={"other": ["kind"]},
        dependent_schemas={"kind": {"required": ["other"]}},
        additional_properties=False,
        defs={"X": {"type": "string"}},
        title="T",
        description="D",
    )
    assert schema["$schema"] == JSON_SCHEMA_DIALECT
    assert schema["dependentRequired"] == {"other": ["kind"]}
    assert schema["dependentSchemas"] == {"kind": {"required": ["other"]}}
    assert schema["additionalProperties"] is False
    assert "$schema" not in object_schema({"a": {}}, root=False)
    assert object_schema(None, additional_properties={"type": "integer"})[
        "additionalProperties"
    ] == {"type": "integer"}
    with pytest.raises(ValueError, match="undeclared"):
        object_schema({"a": {}}, required=["zzz"])
    with pytest.raises(ValueError, match="undeclared"):
        object_schema({"a": {}}, dependent_required={"a": ["zzz"]})
    with pytest.raises(SchemaDialectError):
        object_schema({"a": {"$ref": "#/$defs/Nope"}})


def test_array_schema_helper() -> None:
    assert array_schema({"type": "string"}, min_items=1, max_items=3, unique_items=True) == {
        "type": "array",
        "items": {"type": "string"},
        "minItems": 1,
        "maxItems": 3,
        "uniqueItems": True,
    }
    assert array_schema(prefix_items=[{"type": "integer"}], closed=True) == {
        "type": "array",
        "prefixItems": [{"type": "integer"}],
        "items": False,
    }
    with pytest.raises(ValueError):
        array_schema({"type": "string"}, closed=True)


# ---- output schema routes ---------------------------------------------------


def test_foreign_user_dialect_preserved() -> None:
    draft7 = {"$schema": "http://json-schema.org/draft-07/schema#", "type": "object"}
    out = _resolve_output_schema(draft7)
    assert out == draft7 and out is not draft7
    out2 = _resolve_output_schema(draft7, SchemaPolicy(honor_user_dialect=False))
    assert out2["$schema"] == "http://json-schema.org/draft-07/schema#"  # setdefault keeps it


def test_bare_user_dict_is_stamped() -> None:
    out = _resolve_output_schema({"type": "object", "properties": {"a": {"type": "string"}}})
    assert out["$schema"] == JSON_SCHEMA_DIALECT


def test_dataclass_and_typeddict_outputs_are_stamped() -> None:
    for target in (Point, Movie, Node):
        out = _resolve_output_schema(target)
        assert out["$schema"] == JSON_SCHEMA_DIALECT
        assert _strip(out) == []


def test_primitive_wrapper_is_stamped() -> None:
    out = _auto_output_schema(int, True)
    assert out == {
        "$schema": JSON_SCHEMA_DIALECT,
        "type": "object",
        "properties": {"result": {"type": "integer"}},
        "required": ["result"],
    }
    assert _auto_output_schema(bytes, True)["properties"]["result"]["contentEncoding"] == "base64"
    assert "$schema" not in _auto_output_schema(int, True, LEGACY_POLICY)


def test_structured_output_false_does_not_suppress_explicit_schema() -> None:
    class Svc:
        @mcp_tool(output_schema={"type": "object"}, structured_output=False)
        async def t(self) -> dict: ...

        @mcp_tool(structured_output=False)
        async def u(self) -> Point: ...

    assert getattr(Svc.t, MCP_TOOL_META).output_schema["$schema"] == JSON_SCHEMA_DIALECT
    assert getattr(Svc.u, MCP_TOOL_META).output_schema is None


def test_recursive_pydantic_output_schema() -> None:
    out = _resolve_output_schema(Node)
    assert out["$defs"]["Node"]["properties"]["value"]["type"] == "integer"
    assert out["$defs"]["Node"] != {"$ref": "#/$defs/Node"}


def test_dangling_user_output_ref_fails_at_decoration() -> None:
    with pytest.raises(SchemaDialectError):
        mcp_tool(output_schema={"type": "object", "properties": {"a": {"$ref": "#/$defs/Z"}}})(
            _noop_method
        )


async def _noop_method(self) -> dict: ...


# ---- decorator convention --------------------------------------------------


def test_schema_policy_decorator_convention() -> None:
    async def fn(self, ctx: McpToolContext) -> dict: ...

    assert mcp_tool()(fn) is fn
    assert mcp_tool(schema_policy=LEGACY_POLICY)(fn) is fn
    meta = getattr(fn, MCP_TOOL_META)
    assert meta.schema_policy is LEGACY_POLICY
    assert "$schema" not in meta.input_schema
    with pytest.raises(TypeError, match=r"@mcp_tool\(\)"):
        mcp_tool(fn)  # type: ignore[call-overload]

    class Svc: ...

    assert mcp_server("/m", schema_validation="strict")(Svc) is Svc
    assert getattr(Svc, MCP_SERVER_META).schema_validation == "strict"
    with pytest.raises(ValueError, match="schema_validation"):
        mcp_server("/m", schema_validation="sometimes")
    with pytest.raises(TypeError, match=r"@mcp_server"):
        mcp_server(Svc)  # type: ignore[arg-type]


def test_wire_round_trip() -> None:
    schema = _input(_noop)
    assert json.loads(json.dumps(schema)) == schema


def test_logger_name_stable() -> None:
    assert logging.getLogger("lauren_mcp.server._validate").name.endswith("_validate")
