"""Unit tests for the per-request ``_meta`` envelope parser and dispatcher wiring."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from lauren_mcp._era import META_REVISION_KEY, ProtocolEra
from lauren_mcp._mcp_version import LEGACY_REVISIONS, MODERN
from lauren_mcp._server._dispatcher import McpDispatcher
from lauren_mcp._server._meta_envelope import (
    EMPTY_META,
    META_CLIENT_CAPABILITIES,
    META_CLIENT_INFO,
    META_LOG_LEVEL,
    RequestMetaError,
    current_request_meta,
    parse_request_meta,
)
from lauren_mcp._types import JsonRpcRequest, JsonRpcResponse


def _req(method: str, meta: Any, id_: int = 1) -> JsonRpcRequest:
    return JsonRpcRequest(id=id_, method=method, params={"_meta": meta})


def test_no_params_yields_empty_meta() -> None:
    assert parse_request_meta(None) is EMPTY_META


def test_no_meta_key_yields_empty_meta() -> None:
    assert parse_request_meta({"name": "x"}) is EMPTY_META


def test_legacy_meta_is_untouched() -> None:
    meta = parse_request_meta({"_meta": {"progressToken": 7}})
    assert meta.protocol_version is None
    assert not meta.has_modern_keys
    assert meta.raw == {"progressToken": 7}


def test_non_object_meta_is_left_alone_for_legacy_compat() -> None:
    assert parse_request_meta({"_meta": "x"}) is EMPTY_META


def test_modern_envelope_parsed() -> None:
    meta = parse_request_meta(
        {
            "_meta": {
                META_REVISION_KEY: MODERN,
                META_CLIENT_INFO: {"name": "c", "version": "1"},
                META_CLIENT_CAPABILITIES: {"sampling": {}},
                META_LOG_LEVEL: "info",
                "vendor/x": 1,
            }
        }
    )
    assert meta.protocol_version == MODERN
    assert meta.era is ProtocolEra.MODERN
    assert meta.client_info is not None and meta.client_info.name == "c"
    assert meta.client_capabilities is not None and meta.client_capabilities.sampling == {}
    assert meta.log_level == "info"
    assert meta.raw["vendor/x"] == 1


@pytest.mark.parametrize(
    ("meta", "field"),
    [
        ({META_REVISION_KEY: 20260728}, "protocolVersion"),
        ({META_CLIENT_INFO: [1]}, "clientInfo"),
        ({META_CLIENT_INFO: {"name": "c"}}, "clientInfo"),
        ({META_CLIENT_CAPABILITIES: "x"}, "clientCapabilities"),
        ({META_LOG_LEVEL: 3}, "logLevel"),
    ],
)
def test_malformed_field_names_field_and_not_value(meta: dict[str, Any], field: str) -> None:
    with pytest.raises(RequestMetaError, match=field):
        parse_request_meta({"_meta": meta})


def test_unknown_version_kept_verbatim_legacy_era() -> None:
    meta = parse_request_meta({"_meta": {META_REVISION_KEY: "2099-01-01"}})
    assert meta.protocol_version == "2099-01-01"
    assert meta.era is ProtocolEra.LEGACY


def test_contextvar_default_is_empty() -> None:
    assert current_request_meta() is EMPTY_META


# ---- dispatcher wiring ----


async def _seen(params: dict[str, Any] | None) -> dict[str, Any]:
    m = current_request_meta()
    await asyncio.sleep(0)
    return {"v": m.protocol_version}


def _dispatcher() -> McpDispatcher:
    d = McpDispatcher()
    d.register("probe", _seen)
    d.register("server/discover", _seen)
    return d


async def test_malformed_envelope_returns_invalid_params_and_skips_handler() -> None:
    d = _dispatcher()
    resp = await d.dispatch(_req("probe", {META_REVISION_KEY: 5}))
    assert resp.to_json().count("-32602") == 1  # type: ignore[union-attr]
    assert "protocolVersion" in resp.error.message  # type: ignore[union-attr]
    assert "5" not in resp.error.message  # type: ignore[union-attr]


async def test_dispatch_sets_and_resets_contextvar() -> None:
    d = _dispatcher()
    resp = await d.dispatch(_req("probe", {META_REVISION_KEY: MODERN}))
    assert isinstance(resp, JsonRpcResponse) and resp.result == {
        "v": MODERN,
        "resultType": "complete",
    }
    assert current_request_meta() is EMPTY_META


async def test_concurrent_requests_do_not_share_meta() -> None:
    d = _dispatcher()
    other = sorted(LEGACY_REVISIONS)[0]
    a, b = await asyncio.gather(
        d.dispatch(_req("probe", {META_REVISION_KEY: MODERN}, 1)),
        d.dispatch(_req("probe", {META_REVISION_KEY: other}, 2)),
    )
    assert a.result == {"v": MODERN, "resultType": "complete"}  # type: ignore[union-attr]
    assert b.result == {"v": other}  # type: ignore[union-attr]


async def test_unserved_revision_is_rejected_with_supported_list() -> None:
    d = _dispatcher()
    d.served_revisions = frozenset(LEGACY_REVISIONS)
    resp = await d.dispatch(_req("probe", {META_REVISION_KEY: MODERN}))
    assert resp.error.code == -32022  # type: ignore[union-attr]
    assert MODERN not in resp.error.data["supported"]  # type: ignore[union-attr]


async def test_discover_exempt_from_version_check() -> None:
    d = _dispatcher()
    d.served_revisions = frozenset(LEGACY_REVISIONS)
    resp = await d.dispatch(_req("server/discover", {META_REVISION_KEY: "2099-01-01"}))
    assert isinstance(resp, JsonRpcResponse)


async def test_missing_version_with_other_modern_keys_is_rejected() -> None:
    d = _dispatcher()
    resp = await d.dispatch(_req("probe", {META_CLIENT_INFO: {"name": "c", "version": "1"}}))
    assert resp.error.code == -32602  # type: ignore[union-attr]
    assert "protocolVersion" in resp.error.message  # type: ignore[union-attr]


async def test_missing_version_ok_when_header_established_modern_era() -> None:
    d = _dispatcher()
    resp = await d.dispatch(
        _req("probe", {META_CLIENT_INFO: {"name": "c", "version": "1"}}), era=ProtocolEra.MODERN
    )
    assert isinstance(resp, JsonRpcResponse)


async def test_legacy_request_unchanged() -> None:
    d = _dispatcher()
    resp = await d.dispatch(
        JsonRpcRequest(id=1, method="probe", params={"_meta": {"progressToken": 1}})
    )
    assert isinstance(resp, JsonRpcResponse) and resp.result == {"v": None}
