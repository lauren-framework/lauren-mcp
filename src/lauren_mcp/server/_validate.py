"""Startup gate: check emitted tool schemas against the JSON Schema metaschema.

``jsonschema`` is imported lazily, once per gate run, and its absence never
stops a server from starting (except in ``strict`` mode, which cannot honour
its promise without a validator).  The check is O(tools) at startup and costs
nothing per request.

Mode selection, first match wins: the ``schema_validation=`` argument of
``@mcp_server(...)``, the ``LAUREN_MCP_SCHEMA_VALIDATION`` environment variable,
then ``"warn"``.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, Literal

from ._dialect import SchemaDialectError

if TYPE_CHECKING:
    from ._meta import McpToolMeta

_log = logging.getLogger(__name__)

ValidationMode = Literal["off", "warn", "strict"]
VALIDATION_MODES: tuple[str, ...] = ("off", "warn", "strict")
VALIDATION_ENV_VAR = "LAUREN_MCP_SCHEMA_VALIDATION"


class SchemaValidationError(SchemaDialectError):
    """``strict`` validation found an invalid tool schema (or no validator to check with)."""


def resolve_validation_mode(declared: str | None = None) -> ValidationMode:
    """Return the effective mode: *declared*, else the environment, else ``"warn"``."""
    chosen = declared if declared is not None else os.environ.get(VALIDATION_ENV_VAR, "warn")
    chosen = chosen.strip().lower() or "warn"
    if chosen not in VALIDATION_MODES:
        raise ValueError(f"schema_validation must be one of {VALIDATION_MODES}, got {chosen!r}")
    return chosen  # type: ignore[return-value]


def _emit_otel_event(tool: str, kind: str, message: str) -> None:
    try:
        from opentelemetry import trace  # noqa: PLC0415
    except ImportError:
        return
    span = trace.get_current_span()
    if span.is_recording():
        span.add_event(
            "lauren_mcp.schema_invalid",
            {"tool": tool, "schema": kind, "message": message},
        )


def validate_tool_schemas(
    tools: Iterable[McpToolMeta], mode: ValidationMode | None = None
) -> list[str]:
    """Check each tool's ``input_schema`` / ``output_schema`` against the metaschema.

    Returns the problems found (empty when valid, skipped, or ``off``).  In
    ``warn`` mode each problem is logged once and recorded as an OTel span
    event; in ``strict`` mode the first run with problems raises
    :class:`SchemaValidationError`.
    """
    mode = mode if mode is not None else resolve_validation_mode()
    if mode == "off":
        return []
    try:
        from jsonschema import validators  # noqa: PLC0415
        from jsonschema.exceptions import SchemaError  # noqa: PLC0415
    except ImportError:
        if mode == "strict":
            raise ImportError(
                "schema validation is 'strict' but jsonschema is not installed: "
                "pip install jsonschema"
            ) from None
        _log.warning("schema validation skipped: pip install jsonschema")
        return []

    problems: list[str] = []
    for tool in tools:
        pairs: list[tuple[str, Any]] = [
            ("inputSchema", tool.input_schema),
            ("outputSchema", tool.output_schema),
        ]
        for kind, schema in pairs:
            if schema is None:
                continue
            try:
                validators.validator_for(schema).check_schema(schema)
            except SchemaError as exc:
                message = f"tool {tool.name!r} {kind} is not a valid JSON Schema: {exc.message}"
                problems.append(message)
                if mode == "warn":
                    _log.warning(message, extra={"tool": tool.name, "schema": kind})
                    _emit_otel_event(tool.name, kind, exc.message)
    if problems and mode == "strict":
        raise SchemaValidationError("; ".join(problems))
    return problems
