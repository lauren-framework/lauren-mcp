"""Unit tests for the client-side OTel span + operation-duration metric."""

from __future__ import annotations

import pytest

from lauren_mcp._client._otel_client import (
    METRIC_NAME,
    METRIC_UNIT,
    client_span,
    inject_trace_context,
    instrument_send_raw,
    record_duration,
)
from lauren_mcp._server._otel import is_otel_available

pytestmark = pytest.mark.skipif(
    not is_otel_available(), reason="opentelemetry-api not installed"
)


@pytest.fixture()
def sdk(monkeypatch):
    """Install a test tracer/meter provider; return (span_exporter, metric_reader)."""
    from opentelemetry import metrics, trace
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))

    reader = InMemoryMetricReader()
    meter_provider = MeterProvider(metric_readers=[reader])

    monkeypatch.setattr(trace, "get_tracer", provider.get_tracer)
    monkeypatch.setattr(metrics, "get_meter", meter_provider.get_meter)

    # The histogram is cached module-wide; reset it between tests.
    import lauren_mcp._client._otel_client as oc

    monkeypatch.setattr(oc, "_HISTOGRAM", None)
    return exporter, reader


def _histogram_points(reader):
    data = reader.get_metrics_data()
    points = []
    for resource_metrics in data.resource_metrics:
        for scope_metrics in resource_metrics.scope_metrics:
            for metric in scope_metrics.metrics:
                if metric.name == METRIC_NAME:
                    points.extend(metric.data.data_points)
    return points


async def test_client_span_kind_is_client(sdk) -> None:
    from opentelemetry.trace import SpanKind

    exporter, _ = sdk
    with client_span("tools/call", {"name": "get_weather"}, protocol_version="2025-11-25"):
        pass
    (span,) = exporter.get_finished_spans()
    assert span.kind is SpanKind.CLIENT
    assert span.name == "tools/call get_weather"
    assert span.attributes["mcp.method.name"] == "tools/call"
    assert span.attributes["mcp.tool.name"] == "get_weather"


async def test_duration_histogram_recorded_once(sdk) -> None:
    _, reader = sdk
    with client_span("tools/list", {}, protocol_version="2025-11-25"):
        pass
    points = _histogram_points(reader)
    assert len(points) == 1
    assert points[0].count == 1
    # Unit seconds, within a sane wall-time bound for the no-op body.
    assert 0.0 <= points[0].sum < 5.0

    data = reader.get_metrics_data()
    units = [
        metric.unit
        for rm in data.resource_metrics
        for sm in rm.scope_metrics
        for metric in sm.metrics
        if metric.name == METRIC_NAME
    ]
    assert units == [METRIC_UNIT]


async def test_metric_attributes_are_allowlisted(sdk) -> None:
    _, reader = sdk
    polluted = {
        "mcp.method.name": "tools/call",
        "lauren_mcp.request.id": "secret-id",
        "mcp.session.id": "sess-1",
        "mcp.resource.uri": "file:///tmp/leak",
        "error.message": "internal detail",
        "client.address": "10.0.0.1",
        "mcp.tool.name": "get_weather",
    }
    record_duration(0.01, polluted)
    points = _histogram_points(reader)
    assert len(points) == 1
    assert set(points[0].attributes) == {"mcp.method.name", "mcp.tool.name"}


def test_inject_trace_context_adds_meta(sdk) -> None:
    from opentelemetry import trace

    tracer = trace.get_tracer("test")
    with tracer.start_as_current_span("caller"):
        obj = inject_trace_context({"jsonrpc": "2.0", "method": "tools/call", "id": 1})
    meta = obj["params"]["_meta"]
    assert meta["traceparent"].startswith("00-")


def test_inject_trace_context_no_active_span_is_noop(sdk) -> None:
    obj = {"jsonrpc": "2.0", "method": "tools/list", "id": 1}
    assert inject_trace_context(obj) == {"jsonrpc": "2.0", "method": "tools/list", "id": 1}


async def test_stdio_client_injects_meta(sdk) -> None:
    """The stdio client's outbound request carries traceparent in params._meta."""
    from opentelemetry import trace

    from lauren_mcp._client._stdio import McpStdioClient

    sent: list[dict] = []

    class _Client(McpStdioClient):
        async def _send_raw(self, obj):  # type: ignore[override]
            sent.append(obj)

    client = _Client(["python", "-c", "pass"])
    # The base __init__ wraps _send_raw; call the original wrapper explicitly
    # by driving _request without awaiting the response future.
    tracer = trace.get_tracer("test")
    task = None
    with tracer.start_as_current_span("caller"):
        import asyncio

        async def _drive():
            nonlocal task
            task = asyncio.create_task(client._request("tools/call", {"name": "x"}))
            await asyncio.sleep(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        await _drive()

    assert sent, "no frame was sent"
    assert sent[0]["params"]["_meta"]["traceparent"].startswith("00-")


async def test_instrument_send_raw_is_idempotent(sdk) -> None:
    class _C:
        async def _send_raw(self, obj):
            return None

    c = _C()
    instrument_send_raw(c)
    first = c._send_raw
    instrument_send_raw(c)
    assert c._send_raw is first


async def test_client_span_records_error(sdk) -> None:
    exporter, reader = sdk
    with pytest.raises(RuntimeError, match="boom"):
        with client_span("tools/call", {"name": "x"}, protocol_version="2025-11-25"):
            raise RuntimeError("boom")
    (span,) = exporter.get_finished_spans()
    assert span.attributes["error.type"] == "RuntimeError"
    points = _histogram_points(reader)
    assert points and points[0].attributes["error.type"] == "RuntimeError"
