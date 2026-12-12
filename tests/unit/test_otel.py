"""Unit tests for OTel instrumentation helpers."""

from __future__ import annotations

import pytest

from lauren_mcp._server._otel import instrument_dispatcher, is_otel_available

pytestmark = pytest.mark.skipif(
    not is_otel_available(), reason="opentelemetry-api not installed"
)


class _FakeDispatcher:
    """Minimal dispatcher stub for OTel tests."""

    def __init__(self) -> None:
        self.dispatch_calls: list[str] = []

    async def dispatch(self, request):
        self.dispatch_calls.append(request.method)
        return object()  # fake response


class _Req:
    def __init__(self, method, params=None, req_id=1):
        self.method = method
        self.params = params
        self.id = req_id


def _tracer_provider() -> tuple[object, object]:
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider, exporter


@pytest.fixture()
def spans(monkeypatch):
    """Install a test tracer provider and return the finished-span exporter."""
    from opentelemetry import trace

    provider, exporter = _tracer_provider()
    monkeypatch.setattr(trace, "get_tracer", provider.get_tracer)
    return exporter


def _attrs(span) -> dict[str, object]:
    return dict(span.attributes)


def test_is_otel_available_returns_bool() -> None:
    assert isinstance(is_otel_available(), bool)


def test_resolve_semconv_mode_reads_env(monkeypatch) -> None:
    from lauren_mcp._server._otel import SEMCONV_ENV_VAR, SemconvMode, resolve_semconv_mode

    monkeypatch.delenv(SEMCONV_ENV_VAR, raising=False)
    assert resolve_semconv_mode(None) is SemconvMode.DUAL
    monkeypatch.setenv(SEMCONV_ENV_VAR, "stable")
    assert resolve_semconv_mode(None) is SemconvMode.STABLE
    # The explicit kwarg wins over the environment.
    assert resolve_semconv_mode("legacy") is SemconvMode.LEGACY


def test_resolve_semconv_mode_rejects_unknown() -> None:
    from lauren_mcp._server._otel import resolve_semconv_mode

    with pytest.raises(ValueError):
        resolve_semconv_mode("fancy")


def test_for_root_forwards_otel_semconv(monkeypatch) -> None:
    """for_root passes otel_semconv to the dispatcher instrumentation."""
    from lauren_mcp import McpServerModule, mcp_server
    from lauren_mcp._server import _otel as otel_mod

    captured: dict[str, object] = {}
    real_instrument = otel_mod.instrument_dispatcher

    def _spy(dispatcher, **kwargs):
        captured.update(kwargs)
        return real_instrument(dispatcher, **kwargs)

    monkeypatch.setattr(otel_mod, "instrument_dispatcher", _spy)

    @mcp_server("/mcp")
    class S:
        pass

    module_cls = McpServerModule.for_root(S, instrument_otel=True, otel_semconv="stable")
    # Building the app runs the registrar's @post_construct hook.
    from lauren import LaurenFactory
    from lauren.testing import TestClient

    TestClient(LaurenFactory.create(module_cls))
    assert captured.get("semconv") == otel_mod.SemconvMode.STABLE


def test_instrument_dispatcher_when_otel_absent_is_noop() -> None:
    """When OTel is not installed, instrument_dispatcher should be a no-op."""
    import lauren_mcp._server._otel as otel_mod

    original_flag = otel_mod._OTEL_AVAILABLE
    try:
        otel_mod._OTEL_AVAILABLE = False
        d = _FakeDispatcher()
        dispatch_before = d.__dict__.get("dispatch")
        instrument_dispatcher(d)
        dispatch_after = d.__dict__.get("dispatch")
        assert dispatch_before is None
        assert dispatch_after is None
        assert not getattr(d, "_otel_instrumented", False)
    finally:
        otel_mod._OTEL_AVAILABLE = original_flag


def test_instrument_dispatcher_idempotent() -> None:
    d = _FakeDispatcher()
    instrument_dispatcher(d)
    first_patched = d.dispatch
    instrument_dispatcher(d)
    assert d.dispatch is first_patched


async def test_instrument_dispatcher_wraps_dispatch() -> None:
    d = _FakeDispatcher()
    original = d.dispatch
    instrument_dispatcher(d)
    assert d.dispatch is not original
    assert getattr(d, "_otel_instrumented", False) is True


async def test_kind_is_server(spans) -> None:
    from opentelemetry.trace import SpanKind

    d = _FakeDispatcher()
    instrument_dispatcher(d)
    await d.dispatch(_Req("tools/list", params={}))
    (span,) = spans.get_finished_spans()
    assert span.kind is SpanKind.SERVER


async def test_span_name_includes_tool_target(spans) -> None:
    d = _FakeDispatcher()
    instrument_dispatcher(d)
    await d.dispatch(_Req("tools/call", params={"name": "get_weather"}))
    (span,) = spans.get_finished_spans()
    assert span.name == "tools/call get_weather"


async def test_span_name_without_target_is_method_only(spans) -> None:
    d = _FakeDispatcher()
    instrument_dispatcher(d)
    await d.dispatch(_Req("tools/call", params={}))
    (span,) = spans.get_finished_spans()
    assert span.name == "tools/call"


async def test_dual_mode_emits_both_name_sets(spans) -> None:
    from lauren_mcp._server._otel import SemconvMode

    d = _FakeDispatcher()
    instrument_dispatcher(d, semconv=SemconvMode.DUAL)
    await d.dispatch(_Req("tools/call", params={"name": "get_weather"}, req_id=7))
    (span,) = spans.get_finished_spans()
    attrs = _attrs(span)
    assert attrs["mcp.method.name"] == "tools/call"
    assert attrs["mcp.tool.name"] == "get_weather"
    assert attrs["mcp.protocol.version"]
    assert attrs["lauren_mcp.request.id"] == "7"
    # Legacy spellings are also present.
    assert attrs["mcp.method"] == "tools/call"
    assert attrs["mcp.tool_name"] == "get_weather"
    assert attrs["mcp.request_id"] == "7"


async def test_stable_mode_emits_only_canonical_names(spans) -> None:
    d = _FakeDispatcher()
    instrument_dispatcher(d, semconv="stable")
    await d.dispatch(_Req("tools/call", params={"name": "get_weather"}, req_id=7))
    (span,) = spans.get_finished_spans()
    attrs = _attrs(span)
    assert set(attrs) == {
        "mcp.method.name",
        "mcp.protocol.version",
        "mcp.tool.name",
        "lauren_mcp.request.id",
    }


async def test_legacy_mode_emits_only_old_names(spans) -> None:
    d = _FakeDispatcher()
    instrument_dispatcher(d, semconv="legacy")
    await d.dispatch(_Req("tools/call", params={"name": "get_weather"}, req_id=7))
    (span,) = spans.get_finished_spans()
    assert span.name == "mcp.tools/call"
    attrs = _attrs(span)
    assert set(attrs) == {"mcp.method", "mcp.tool_name", "mcp.request_id"}


async def test_resource_read_sets_resource_uri(spans) -> None:
    d = _FakeDispatcher()
    instrument_dispatcher(d, semconv="stable")
    await d.dispatch(_Req("resources/read", params={"uri": "file:///tmp/a"}))
    (span,) = spans.get_finished_spans()
    assert span.name == "resources/read file:///tmp/a"
    assert _attrs(span)["mcp.resource.uri"] == "file:///tmp/a"


async def test_no_session_attribute_ever(spans) -> None:
    d = _FakeDispatcher()
    instrument_dispatcher(d)
    await d.dispatch(_Req("tools/call", params={"name": "x"}, req_id=1))
    (span,) = spans.get_finished_spans()
    assert not [k for k in span.attributes if "session" in k]


def test_scope_has_schema_url(monkeypatch) -> None:
    from opentelemetry import trace

    from lauren_mcp._server._otel import _SEMCONV_SCHEMA_URL, _get_tracer

    captured: dict[str, object] = {}

    def _fake_get_tracer(name, version=None, schema_url=None):
        captured.update(name=name, version=version, schema_url=schema_url)
        return object()

    monkeypatch.setattr(trace, "get_tracer", _fake_get_tracer)
    _get_tracer()
    assert captured["schema_url"] == _SEMCONV_SCHEMA_URL
    # The library version, not the protocol version, is the reported version.
    assert captured["version"] != "2025-11-25"


async def test_internal_error_sets_error_type(spans) -> None:
    from lauren_mcp._types import JsonRpcError, JsonRpcErrorResponse, McpErrorCode

    class _ErrDispatcher:
        async def dispatch(self, request):
            return JsonRpcErrorResponse(
                id=1,
                error=JsonRpcError(code=McpErrorCode.INTERNAL_ERROR, message="boom"),
            )

    d = _ErrDispatcher()
    instrument_dispatcher(d, semconv="stable")
    await d.dispatch(_Req("tools/call", params={}))
    (span,) = spans.get_finished_spans()
    assert _attrs(span)["error.type"] == "INTERNAL_ERROR"
