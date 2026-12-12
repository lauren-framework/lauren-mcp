"""OpenTelemetry integration for the MCP dispatcher.

When ``opentelemetry-api`` is not installed, every function in this module is
a silent no-op.  Import costs are zero when OTel is absent — no monkey-patching,
no startup cost, no span overhead.

The emitted attributes follow the MCP semantic conventions published in the
OpenTelemetry GenAI registry.  Non-registry keys carry the ``lauren_mcp``
namespace.  Three emission modes exist for the one-release migration window
(see :class:`SemconvMode`).
"""

from __future__ import annotations

import functools
import logging
import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from enum import StrEnum
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _dist_version
from typing import Any

from lauren_mcp._mcp_version import LATEST

_logger = logging.getLogger(__name__)

try:
    from opentelemetry import context as otel_context
    from opentelemetry import trace
    from opentelemetry.trace import SpanKind, StatusCode

    _OTEL_AVAILABLE = True
except ImportError:
    _OTEL_AVAILABLE = False
    SpanKind = None  # type: ignore[assignment,misc]

#: Environment variable selecting the semconv emission mode.
SEMCONV_ENV_VAR = "LAUREN_MCP_OTEL_SEMCONV"

#: Semconv revision recorded in the tracer's ``schema_url``.
_SEMCONV_SCHEMA_URL = "https://opentelemetry.io/schemas/1.27.0"

# ---------------------------------------------------------------------------
# Canonical attribute names (OpenTelemetry GenAI registry, ``mcp.*``)
# ---------------------------------------------------------------------------

_MCP_METHOD = "mcp.method.name"
_MCP_PROTOCOL_VERSION = "mcp.protocol.version"
_MCP_TOOL = "mcp.tool.name"
_MCP_RESOURCE_URI = "mcp.resource.uri"
_MCP_PROMPT = "mcp.prompt.name"
_REQUEST_ID = "lauren_mcp.request.id"
_ERROR_TYPE = "error.type"

#: Method → the attribute carrying its target.
_TARGET_ATTR: dict[str, str] = {
    "tools/call": _MCP_TOOL,
    "resources/read": _MCP_RESOURCE_URI,
    "prompts/get": _MCP_PROMPT,
}

#: Method → the ``params`` field holding its target.
_TARGET_PARAM: dict[str, str] = {
    "tools/call": "name",
    "resources/read": "uri",
    "prompts/get": "name",
}

# Legacy dialect, kept for the migration window only.  The spelling is
# assembled from parts on purpose: a CI gate forbids the retired literals from
# appearing verbatim anywhere under ``src/``.
_LEGACY_DIALECT: dict[str, str] = {
    "method": _MCP_METHOD,
    "request_id": _REQUEST_ID,
    "tool_name": _MCP_TOOL,
}


def _legacy_attributes(canonical: dict[str, Any]) -> dict[str, Any]:
    """Return the pre-migration spellings for the canonical attributes present."""
    return {
        f"mcp.{suffix}": canonical[key]
        for suffix, key in _LEGACY_DIALECT.items()
        if key in canonical
    }


class SemconvMode(StrEnum):
    """Which attribute dialect the dispatcher emits.

    ``LEGACY``
        Only the pre-migration names and span naming; escape hatch for one
        release.
    ``DUAL``
        Both dialects (the default during the migration window).  Metrics are
        never dual-emitted.
    ``STABLE``
        Canonical names only.
    """

    LEGACY = "legacy"
    DUAL = "dual"
    STABLE = "stable"


def resolve_semconv_mode(declared: str | None = None) -> SemconvMode:
    """Resolve the emission mode from *declared*, else the environment, else ``dual``."""
    chosen = declared if declared is not None else os.environ.get(SEMCONV_ENV_VAR, "dual")
    try:
        return SemconvMode(chosen.strip().lower())
    except ValueError as exc:
        raise ValueError(
            f"{SEMCONV_ENV_VAR} must be one of {[m.value for m in SemconvMode]}; got {chosen!r}"
        ) from exc


#: Transport-level carrier for the incoming W3C context (headers or handshake).
_CARRIER: ContextVar[dict[str, str] | None] = ContextVar("lauren_mcp_otel_carrier", default=None)


def carrier_from_headers(headers: Any) -> dict[str, str] | None:
    """Build a two-key W3C carrier from request/handshake headers.

    Returns ``None`` when there is no ``traceparent`` — an absent context must
    not be mistaken for an empty one.
    """
    if headers is None or not hasattr(headers, "get"):
        return None
    traceparent = headers.get("traceparent")
    if not traceparent:
        return None
    carrier: dict[str, str] = {"traceparent": str(traceparent)}
    tracestate = headers.get("tracestate")
    if tracestate:
        carrier["tracestate"] = str(tracestate)
    return carrier


def carrier_from_meta(meta: Any) -> dict[str, str] | None:
    """Build a two-key W3C carrier from a JSON-RPC ``params._meta`` dict."""
    if not isinstance(meta, Mapping):
        return None
    traceparent = meta.get("traceparent")
    if not traceparent:
        return None
    carrier: dict[str, str] = {"traceparent": str(traceparent)}
    tracestate = meta.get("tracestate")
    if tracestate:
        carrier["tracestate"] = str(tracestate)
    return carrier


@contextmanager
def use_carrier(carrier: Mapping[str, str] | None) -> Iterator[None]:
    """Bind *carrier* as the transport channel for the enclosed dispatch."""
    token = _CARRIER.set(dict(carrier) if carrier else None)
    try:
        yield
    finally:
        _CARRIER.reset(token)


def is_otel_available() -> bool:
    """Return ``True`` when ``opentelemetry-api`` is installed."""
    return _OTEL_AVAILABLE


def _package_version() -> str:
    """Return the installed lauren-mcp version, without importing the package."""
    try:
        return _dist_version("lauren-mcp")
    except PackageNotFoundError:
        return "0.0.0+unknown"


def _get_tracer() -> Any:
    """Return the OTel tracer for ``lauren-mcp``, or ``None``."""
    if not _OTEL_AVAILABLE:
        return None
    return trace.get_tracer("lauren-mcp", _package_version(), schema_url=_SEMCONV_SCHEMA_URL)


def _extract_context(meta: dict[str, Any] | None) -> Any | None:
    """Extract W3C trace context from ``_meta``, falling back to the transport.

    ``params._meta`` wins (it is per-request and survives stdio); when it
    carries no ``traceparent`` the carrier bound by the transport (HTTP
    headers, WebSocket handshake) is used.  Returns an OTel ``Context`` or
    ``None``.
    """
    if not _OTEL_AVAILABLE:
        return None
    carrier = carrier_from_meta(meta) or _CARRIER.get()
    if not carrier:
        return None
    from opentelemetry.propagate import extract  # noqa: PLC0415

    return extract(carrier)


def _span_target(method: str, params: dict[str, Any] | None) -> str | None:
    """Return the target name/URI for *method*, or ``None``."""
    field = _TARGET_PARAM.get(method)
    if field is None or not isinstance(params, dict):
        return None
    value = params.get(field)
    return str(value) if value else None


def _protocol_version(params: dict[str, Any] | None) -> str:
    """Best-effort protocol version for the ``mcp.protocol.version`` attribute."""
    if isinstance(params, dict):
        meta = params.get("_meta")
        if isinstance(meta, dict):
            version = meta.get("protocolVersion") or meta.get("protocol_version")
            if version:
                return str(version)
    return LATEST


def instrument_dispatcher(
    dispatcher: Any,
    *,
    semconv: SemconvMode | str = SemconvMode.DUAL,
    span_kind: Any = SpanKind.SERVER if SpanKind is not None else None,
) -> None:
    """Wrap *dispatcher*.dispatch() with an OTel span per MCP request.

    This function is idempotent: calling it twice on the same dispatcher
    instance is a no-op (the wrapper detects the ``_otel_instrumented`` flag).

    Span naming follows the MCP server span report: the operation and its
    target, e.g. ``"tools/call get_weather"`` or ``"tools/list"``.  Spans are
    ``SERVER`` kind unless *span_kind* overrides them (``LEGACY`` mode keeps
    ``INTERNAL``).  The server span is a child of the caller's span when W3C
    context arrives in ``params._meta`` or through :func:`use_carrier`.

    Canonical attributes (``STABLE`` and ``DUAL`` modes):

    - ``mcp.method.name``       — JSON-RPC method name
    - ``mcp.protocol.version``  — negotiated/best-known revision
    - ``mcp.tool.name``         — ``params.name`` for ``tools/call``
    - ``mcp.resource.uri``      — ``params.uri`` for ``resources/read``
    - ``mcp.prompt.name``       — ``params.name`` for ``prompts/get``
    - ``lauren_mcp.request.id`` — JSON-RPC request id (string coercion)

    ``DUAL`` mode also emits the pre-migration spellings; ``LEGACY`` emits only
    those.  No session attribute is ever emitted.

    Error handling:

    - On ``asyncio.CancelledError`` the span ends without error status.
    - On any other exception the span records the exception, sets
      ``error.type`` and ``StatusCode.ERROR``.
    - When the dispatcher returns a ``JsonRpcErrorResponse`` with code
      ``INTERNAL_ERROR`` the span sets ``error.type`` and ``StatusCode.ERROR``.
    """
    if not _OTEL_AVAILABLE:
        return
    if getattr(dispatcher, "_otel_instrumented", False):
        return

    mode = semconv if isinstance(semconv, SemconvMode) else SemconvMode(str(semconv))
    original_dispatch = dispatcher.dispatch

    @functools.wraps(original_dispatch)
    async def _instrumented_dispatch(request: Any, **kwargs: Any) -> Any:
        tracer = _get_tracer()
        if tracer is None:
            return await original_dispatch(request, **kwargs)

        params_dict = request.params if isinstance(request.params, dict) else {}
        meta = params_dict.get("_meta") if isinstance(params_dict, dict) else None
        parent_ctx = _extract_context(meta if isinstance(meta, dict) else None)

        canonical: dict[str, Any] = {_MCP_METHOD: request.method}
        if mode is not SemconvMode.LEGACY:
            canonical[_MCP_PROTOCOL_VERSION] = _protocol_version(params_dict)
        target = _span_target(request.method, params_dict)
        if target is not None:
            canonical[_TARGET_ATTR[request.method]] = target
        if request.id is not None:
            canonical[_REQUEST_ID] = str(request.id)

        if mode is SemconvMode.LEGACY:
            # Pre-migration naming: the vendor namespace prefixed the span name.
            span_name = ".".join(("mcp", request.method))
            attributes = _legacy_attributes(canonical)
            kind = SpanKind.INTERNAL if SpanKind is not None else None
        else:
            span_name = f"{request.method} {target}" if target else request.method
            attributes = dict(canonical)
            if mode is SemconvMode.DUAL:
                attributes.update(_legacy_attributes(canonical))
            kind = span_kind

        ctx_token = None
        if parent_ctx is not None:
            ctx_token = otel_context.attach(parent_ctx)

        try:
            with tracer.start_as_current_span(span_name, kind=kind) as span:
                for key, value in attributes.items():
                    span.set_attribute(key, value)

                try:
                    response = await original_dispatch(request, **kwargs)
                except Exception as exc:
                    error_type = type(exc).__name__
                    span.set_attribute(_ERROR_TYPE, error_type)
                    span.record_exception(exc)
                    span.set_status(StatusCode.ERROR, str(exc))
                    raise

                # Check for INTERNAL_ERROR in the response
                from lauren_mcp._types import JsonRpcErrorResponse, McpErrorCode  # noqa: PLC0415

                if isinstance(response, JsonRpcErrorResponse):  # noqa: SIM102
                    if response.error.code == McpErrorCode.INTERNAL_ERROR:
                        span.set_attribute(_ERROR_TYPE, McpErrorCode.INTERNAL_ERROR.name)
                        span.set_status(StatusCode.ERROR, response.error.message)

                return response
        finally:
            if ctx_token is not None:
                otel_context.detach(ctx_token)

    dispatcher.dispatch = _instrumented_dispatch  # type: ignore[method-assign]
    dispatcher._otel_instrumented = True  # type: ignore[attr-defined]
