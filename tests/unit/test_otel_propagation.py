"""Unit tests for inbound W3C trace context propagation."""

from __future__ import annotations

import pytest

from lauren_mcp._server._otel import (
    carrier_from_headers,
    carrier_from_meta,
    instrument_dispatcher,
    is_otel_available,
    use_carrier,
)

pytestmark = pytest.mark.skipif(
    not is_otel_available(), reason="opentelemetry-api not installed"
)

TRACEPARENT = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
TRACE_ID = int("4bf92f3577b34da6a3ce929d0e0e4736", 16)
PARENT_SPAN_ID = int("00f067aa0ba902b7", 16)


class _Req:
    def __init__(self, method="tools/list", params=None, req_id=1):
        self.method = method
        self.params = params
        self.id = req_id


class _D:
    async def dispatch(self, request):
        return object()


@pytest.fixture()
def exporter(monkeypatch):
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    exp = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exp))
    monkeypatch.setattr(trace, "get_tracer", provider.get_tracer)
    return exp


def _headers(traceparent=TRACEPARENT):
    return {"traceparent": traceparent}


async def test_server_extracts_from_http_headers(exporter) -> None:
    d = _D()
    instrument_dispatcher(d)
    with use_carrier(carrier_from_headers(_headers())):
        await d.dispatch(_Req())
    (span,) = exporter.get_finished_spans()
    assert span.context.trace_id == TRACE_ID
    assert span.parent is not None
    assert span.parent.span_id == PARENT_SPAN_ID


async def test_server_extracts_from_meta_fallback(exporter) -> None:
    d = _D()
    instrument_dispatcher(d)
    await d.dispatch(_Req(params={"_meta": {"traceparent": TRACEPARENT}}))
    (span,) = exporter.get_finished_spans()
    assert span.context.trace_id == TRACE_ID
    assert span.parent is not None
    assert span.parent.span_id == PARENT_SPAN_ID


async def test_meta_wins_over_carrier(exporter) -> None:
    d = _D()
    instrument_dispatcher(d)
    other = "00-11111111111111111111111111111111-2222222222222222-01"
    with use_carrier({"traceparent": other}):
        await d.dispatch(_Req(params={"_meta": {"traceparent": TRACEPARENT}}))
    (span,) = exporter.get_finished_spans()
    assert span.context.trace_id == TRACE_ID


async def test_no_context_yields_root_span(exporter) -> None:
    d = _D()
    instrument_dispatcher(d)
    await d.dispatch(_Req())
    (span,) = exporter.get_finished_spans()
    assert span.parent is None


def test_streamable_transport_extracts_from_headers() -> None:
    """A POST carrying traceparent makes the dispatch span its child."""
    import json

    from lauren import LaurenFactory, module
    from lauren.testing import TestClient

    from lauren_mcp import McpServerModule, mcp_server, mcp_tool

    local = pytest.importorskip("opentelemetry.sdk.trace")
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    exporter = InMemorySpanExporter()
    provider = local.TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))

    import opentelemetry.trace as trace

    original = trace.get_tracer
    trace.get_tracer = provider.get_tracer  # type: ignore[assignment]
    try:

        @mcp_server("/mcp", transport="streamable")
        class S:
            @mcp_tool()
            async def ping(self) -> str:
                """Ping."""
                return "pong"

        @module(imports=[McpServerModule.for_root(S, transport="streamable", instrument_otel=True)])
        class App:
            pass

        app = LaurenFactory.create(App)
        TestClient(app)
        client = TestClient(app, base_url="http://localhost")
        body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "t", "version": "0"},
                },
            }
        ).encode()
        resp = client.post(
            "/mcp/",
            content=body,
            headers={
                "content-type": "application/json",
                "accept": "application/json",
                "traceparent": TRACEPARENT,
            },
        )
        assert resp.status_code == 200
    finally:
        trace.get_tracer = original  # type: ignore[assignment]

    (span,) = exporter.get_finished_spans()
    assert span.kind is not None
    assert span.context.trace_id == TRACE_ID
    assert span.parent is not None
    assert span.parent.span_id == PARENT_SPAN_ID


def test_carrier_from_headers_without_traceparent_is_none() -> None:
    assert carrier_from_headers({"accept": "application/json"}) is None
    assert carrier_from_headers(None) is None


def test_carrier_from_meta_includes_tracestate() -> None:
    carrier = carrier_from_meta({"traceparent": TRACEPARENT, "tracestate": "v=1"})
    assert carrier == {"traceparent": TRACEPARENT, "tracestate": "v=1"}


def test_carrier_from_meta_without_traceparent_is_none() -> None:
    assert carrier_from_meta({"tracestate": "v=1"}) is None
    assert carrier_from_meta(None) is None
