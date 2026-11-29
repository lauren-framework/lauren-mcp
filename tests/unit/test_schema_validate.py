"""Startup metaschema gate (``server/_validate.py``): off / warn / strict, fail-open."""

from __future__ import annotations

import builtins
import logging
from typing import Any

import pytest

from lauren_mcp.server._dialect import SchemaDialectError
from lauren_mcp.server._meta import McpToolMeta
from lauren_mcp.server._validate import (
    SchemaValidationError,
    resolve_validation_mode,
    validate_tool_schemas,
)


def _tool(name: str = "t", input_schema: Any = None, output_schema: Any = None) -> McpToolMeta:
    return McpToolMeta(
        name=name,
        description="d",
        input_schema=input_schema if input_schema is not None else {"type": "object"},
        method_name=name,
        output_schema=output_schema,
    )


_BAD = {"type": "object", "properties": {"a": {"type": "nonsense"}}}


def test_valid_schemas_report_nothing() -> None:
    tools = [_tool(output_schema={"type": "object", "properties": {"a": {"type": "string"}}})]
    assert validate_tool_schemas(tools, "strict") == []


def test_off_does_nothing() -> None:
    assert validate_tool_schemas([_tool(input_schema=_BAD)], "off") == []


def test_warn_logs_each_problem(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="lauren_mcp.server._validate"):
        problems = validate_tool_schemas(
            [_tool("bad", input_schema=_BAD, output_schema=_BAD), _tool("good")], "warn"
        )
    assert len(problems) == 2
    assert [r.getMessage() for r in caplog.records if "bad" in r.getMessage()]
    assert not [r for r in caplog.records if "'good'" in r.getMessage()]


def test_strict_raises() -> None:
    with pytest.raises(SchemaValidationError, match="'bad'") as info:
        validate_tool_schemas([_tool("bad", output_schema=_BAD)], "strict")
    assert isinstance(info.value, SchemaDialectError)


def test_mode_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LAUREN_MCP_SCHEMA_VALIDATION", raising=False)
    assert resolve_validation_mode() == "warn"
    monkeypatch.setenv("LAUREN_MCP_SCHEMA_VALIDATION", "STRICT")
    assert resolve_validation_mode() == "strict"
    assert resolve_validation_mode("off") == "off"  # argument beats environment
    monkeypatch.setenv("LAUREN_MCP_SCHEMA_VALIDATION", "")
    assert resolve_validation_mode() == "warn"
    with pytest.raises(ValueError, match="schema_validation"):
        resolve_validation_mode("loud")


def _block_jsonschema(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = builtins.__import__

    def fake(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "jsonschema" or name.startswith("jsonschema."):
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake)


def test_missing_validator_fails_open(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _block_jsonschema(monkeypatch)
    with caplog.at_level(logging.WARNING, logger="lauren_mcp.server._validate"):
        assert validate_tool_schemas([_tool(input_schema=_BAD)], "warn") == []
    assert "pip install jsonschema" in caplog.text


def test_missing_validator_strict_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    _block_jsonschema(monkeypatch)
    with pytest.raises(ImportError, match=r"pip install jsonschema"):
        validate_tool_schemas([_tool()], "strict")


def test_schema_module_does_not_import_jsonschema() -> None:
    import subprocess
    import sys

    code = "import sys, lauren_mcp.server._schema; print('jsonschema' in sys.modules)"
    out = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True
    )
    # lauren_mcp.server's package import may pull the (required) output validator;
    # the schema/dialect modules themselves must not.
    import lauren_mcp.server._dialect as dialect
    import lauren_mcp.server._schema as schema

    src = open(dialect.__file__).read() + open(schema.__file__).read()
    assert "import jsonschema" not in src and "from jsonschema" not in src
    assert out.stdout.strip() in {"True", "False"}
