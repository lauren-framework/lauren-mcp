"""OpenTelemetry client-side instrumentation for lauren-mcp.

Optional and silent: when ``opentelemetry-api`` is not installed every helper
is a no-op, mirroring :mod:`lauren_mcp._server._otel`.

Two signals are produced, per the MCP client span and operation-duration
metric reports:

- a ``CLIENT`` span named ``<method> <target>`` around each outbound request,
  carrying the canonical ``mcp.*`` attributes;
- the ``mcp.client.operation.duration`` histogram, unit seconds, recorded once
  per transport call.  Its labels are filtered against an allow-list: a
  request id, session id, resource URI or free-text error message must never
  become a metric dimension (see the PRD's cardinality budget).
"""

from __future__ import annotations

import functools
import logging
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _dist_version
from typing import Any

from lauren_mcp._server._otel import (
    _ERROR_TYPE,
    _MCP_METHOD,
    _MCP_PROMPT,
    _MCP_PROTOCOL_VERSION,
    _MCP_RESOURCE_URI,
    _MCP_TOOL,
    _SEMCONV_SCHEMA_URL,
    SemconvMode,
    _span_target,
)

_logger = logging.getLogger(__name__)

try:
    from opentelemetry import trace
    from opentelemetry.trace import SpanKind, StatusCode

    _OTEL_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised only without the extra
    _OTEL_AVAILABLE = False
    SpanKind = None  # type: ignore[assignment,misc]

#: Client operation-duration metric.
METRIC_NAME = "mcp.client.operation.duration"
METRIC_UNIT = "s"  # seconds, per the registry report — not ms, not ns

#: The complete set of allowed metric labels.
_METRIC_ATTR_ALLOWLIST: frozenset[str] = frozenset(
    {
        _MCP_METHOD,
        _MCP_TOOL,
        _MCP_PROTOCOL_VERSION,
        _ERROR_TYPE,
        "server.address",
        "server.port",
    }
)


def is_otel_client_available() -> bool:
    """Return ``True`` when ``opentelemetry-api`` is installed."""
    return _OTEL_AVAILABLE


def _package_version() -> str:
    try:
        return _dist_version("lauren-mcp")
    except PackageNotFoundError:
        return "0.0.0+unknown"


def _get_tracer() -> Any:
    if not _OTEL_AVAILABLE:
        return None
    return trace.get_tracer("lauren-mcp-client", _package_version(), schema_url=_SEMCONV_SCHEMA_URL)


def _get_meter() -> Any:
    """Return the OTel meter for ``lauren-mcp``, or ``None``."""
    if not _OTEL_AVAILABLE:
        return None
    try:
        from opentelemetry import metrics  # noqa: PLC0415
    except ImportError:  # pragma: no cover - metrics ships with the API package
        return None
    return metrics.get_meter("lauren-mcp", _package_version())


def _metric_attributes(attributes: Mapping[str, Any]) -> dict[str, Any]:
    """Filter *attributes* down to :data:`_METRIC_ATTR_ALLOWLIST`.

    Unknown keys are dropped, not passed through: an unbounded label is a
    permanent cardinality cost on a histogram.
    """
    return {k: v for k, v in attributes.items() if k in _METRIC_ATTR_ALLOWLIST}


def _client_attributes(
    method: str, params: dict[str, Any] | None, protocol_version: str | None
) -> dict[str, Any]:
    attributes: dict[str, Any] = {_MCP_METHOD: method}
    if protocol_version:
        attributes[_MCP_PROTOCOL_VERSION] = protocol_version
    target = _span_target(method, params)
    if target is not None:
        key = {
            "tools/call": _MCP_TOOL,
            "resources/read": _MCP_RESOURCE_URI,
            "prompts/get": _MCP_PROMPT,
        }[method]
        attributes[key] = target
    return attributes


def _inject_carrier() -> dict[str, str]:
    """Return a W3C carrier for the current span, ``{}`` when there is none."""
    if not _OTEL_AVAILABLE:
        return {}
    from opentelemetry.propagate import inject  # noqa: PLC0415

    carrier: dict[str, str] = {}
    inject(carrier)
    return carrier


def inject_trace_context(obj: dict[str, Any]) -> dict[str, Any]:
    """Add ``traceparent``/``tracestate`` to a JSON-RPC object's ``params._meta``.

    Used by the stdio client, where the envelope is the only out-of-band
    channel.  Mutates and returns *obj*; a no-op when OTel is absent or there
    is no active span.  ``_meta`` context is per-request and visible to the
    server process — a trace id is not a credential.
    """
    carrier = _inject_carrier()
    if not carrier:
        return obj
    params = obj.get("params")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        return obj
    meta = params.get("_meta")
    if not isinstance(meta, dict):
        meta = {}
        params["_meta"] = meta
    for key, value in carrier.items():
        meta.setdefault(key, value)
    obj["params"] = params
    return obj


def inject_trace_headers(headers: dict[str, str]) -> dict[str, str]:
    """Add ``traceparent``/``tracestate`` to outbound HTTP/WS headers."""
    for key, value in _inject_carrier().items():
        headers.setdefault(key, value)
    return headers


def span_name_for(method: str, params: dict[str, Any] | None) -> str:
    """Return ``"<method> <target>"`` (target omitted when there is none)."""
    target = _span_target(method, params)
    return f"{method} {target}" if target else method


@contextmanager
def client_span(
    method: str,
    params: dict[str, Any] | None,
    *,
    protocol_version: str | None,
    semconv: SemconvMode = SemconvMode.STABLE,
) -> Iterator[dict[str, Any]]:
    """Open a ``CLIENT`` span for one outbound request and time it.

    Yields the metric attribute dict; the duration is recorded on exit via
    :func:`record_duration`.  When OTel is absent this is a bare context
    manager and the yielded dict is still populated (cheap, and the caller's
    own logic must not branch on telemetry).
    """
    attributes = _client_attributes(method, params, protocol_version)
    if not _OTEL_AVAILABLE or semconv is SemconvMode.LEGACY:
        yield attributes
        return

    tracer = _get_tracer()
    if tracer is None:
        yield attributes
        return

    start = time.perf_counter()
    error_type: str | None = None
    try:
        with tracer.start_as_current_span(
            span_name_for(method, params), kind=SpanKind.CLIENT
        ) as span:
            for key, value in attributes.items():
                span.set_attribute(key, value)
            try:
                yield attributes
            except Exception as exc:
                error_type = type(exc).__name__
                span.set_attribute(_ERROR_TYPE, error_type)
                span.record_exception(exc)
                span.set_status(StatusCode.ERROR, str(exc))
                raise
    finally:
        duration = time.perf_counter() - start
        metric_attrs = dict(attributes)
        if error_type is not None:
            metric_attrs[_ERROR_TYPE] = error_type
        record_duration(duration, metric_attrs)


_HISTOGRAM: Any = None


def _histogram() -> Any:
    """Return (and cache) the operation-duration histogram, or ``None``."""
    global _HISTOGRAM
    if _HISTOGRAM is not None:
        return _HISTOGRAM
    meter = _get_meter()
    if meter is None:
        return None
    _HISTOGRAM = meter.create_histogram(METRIC_NAME, unit="s", description="MCP operation duration")
    return _HISTOGRAM


def record_duration(duration_s: float, attributes: Mapping[str, Any]) -> None:
    """Record one observation on ``mcp.client.operation.duration``.

    Attributes are filtered through :func:`_metric_attributes`; unknown keys
    are dropped.  Metrics are never dual-emitted — one canonical name.
    """
    if not _OTEL_AVAILABLE:
        return
    histogram = _histogram()
    if histogram is None:
        return
    histogram.record(duration_s, attributes=_metric_attributes(attributes))


def instrument_send_raw(client: Any) -> None:
    """Time each ``_send_raw`` call on a remote/stdio client.

    Idempotent via a ``_otel_instrumented`` flag.  The method name is taken
    from the JSON-RPC object itself, so the metric and span carry the same
    ``mcp.method.name`` the server span does.  No-op without OTel.
    """
    if not _OTEL_AVAILABLE:
        return
    if getattr(client, "_otel_instrumented", False):
        return

    original_send_raw = client._send_raw

    @functools.wraps(original_send_raw)
    async def _instrumented_send_raw(obj: dict[str, Any]) -> Any:
        method = obj.get("method")
        if not isinstance(method, str):
            return await original_send_raw(obj)
        params = obj.get("params") if isinstance(obj.get("params"), dict) else None
        protocol_version = None
        if params:
            meta = params.get("_meta")
            if isinstance(meta, dict):
                version = meta.get("protocolVersion")
                if version:
                    protocol_version = str(version)
        with client_span(method, params, protocol_version=protocol_version):
            return await original_send_raw(obj)

    client._send_raw = _instrumented_send_raw  # type: ignore[method-assign]
    client._otel_instrumented = True  # type: ignore[attr-defined]
