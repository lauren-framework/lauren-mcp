"""Unit tests for era classification and per-request era in the dispatcher."""

from __future__ import annotations

import asyncio

import pytest

from lauren_mcp._era import (
    META_REVISION_KEY,
    ProtocolEra,
    era_for_revision,
    era_from_header,
    era_from_meta,
    resolve_era,
)
from lauren_mcp._mcp_version import (
    LATEST,
    LEGACY_LATEST,
    LEGACY_REVISIONS,
    MODERN,
    MODERN_REVISIONS,
    STABLE,
    SUPPORTED,
)
from lauren_mcp._server._dispatcher import McpDispatcher, current_era
from lauren_mcp._server._handshake import negotiate_version
from lauren_mcp._types import JsonRpcRequest, JsonRpcResponse

_MODERN_META = {"_meta": {META_REVISION_KEY: MODERN}}


def test_version_constants() -> None:
    assert MODERN in SUPPORTED
    assert {MODERN} == MODERN_REVISIONS
    assert SUPPORTED - {MODERN} == LEGACY_REVISIONS
    # The modern era is fully served, so LATEST is now the modern revision;
    # LEGACY_LATEST is what a legacy peer is offered.
    assert LATEST == MODERN
    assert LEGACY_LATEST in LEGACY_REVISIONS


@pytest.mark.parametrize("rev", [MODERN])
def test_modern_revision(rev: str) -> None:
    assert era_for_revision(rev) is ProtocolEra.MODERN


@pytest.mark.parametrize(
    "rev", ["2025-06-18", "2024-11-05", None, "", "not-a-version", "2027-01-01"]
)
def test_legacy_revisions(rev: str | None) -> None:
    assert era_for_revision(rev) is ProtocolEra.LEGACY


def test_era_from_meta() -> None:
    assert era_from_meta(_MODERN_META) is ProtocolEra.MODERN
    assert era_from_meta({}) is ProtocolEra.LEGACY
    assert era_from_meta(None) is ProtocolEra.LEGACY
    assert era_from_meta({"_meta": "nope"}) is ProtocolEra.LEGACY
    assert era_from_meta({"_meta": {META_REVISION_KEY: 5}}) is ProtocolEra.LEGACY


def test_era_from_header() -> None:
    assert era_from_header(MODERN) is ProtocolEra.MODERN
    assert era_from_header(None) is ProtocolEra.LEGACY


def test_resolve_era_header_and_served() -> None:
    assert resolve_era(None, MODERN) is ProtocolEra.MODERN
    assert resolve_era(_MODERN_META, None) is ProtocolEra.MODERN
    assert resolve_era(_MODERN_META, MODERN, served=LEGACY_REVISIONS) is ProtocolEra.LEGACY


def test_negotiate_version() -> None:
    assert negotiate_version(MODERN) == MODERN
    # Never guesses modern for an unknown peer; falls back to the legacy LATEST.
    assert negotiate_version("2019-01-01") == LEGACY_LATEST
    assert negotiate_version(MODERN, LEGACY_REVISIONS) == LEGACY_LATEST
    assert negotiate_version(STABLE) == STABLE


async def _dispatcher() -> McpDispatcher:
    d = McpDispatcher()
    d._register_builtins()

    async def _probe(params):  # type: ignore[no-untyped-def]
        await asyncio.sleep(0)
        return {"era": current_era().value}

    d.register("probe", _probe)
    return d


async def _era_of(d: McpDispatcher, params, **kw) -> str:  # type: ignore[no-untyped-def]
    resp = await d.dispatch(JsonRpcRequest(id=1, method="probe", params=params), **kw)
    assert isinstance(resp, JsonRpcResponse)
    return resp.result["era"]


async def test_dispatcher_exposes_current_era() -> None:
    d = await _dispatcher()
    assert await _era_of(d, None) == "legacy"
    assert await _era_of(d, _MODERN_META) == "modern"
    assert await _era_of(d, None, era=ProtocolEra.MODERN) == "modern"
    assert current_era() is ProtocolEra.LEGACY  # reset after the request


async def test_interleaved_requests_do_not_leak_era() -> None:
    d = await _dispatcher()
    got = await asyncio.gather(*[_era_of(d, _MODERN_META if i % 2 else None) for i in range(20)])
    assert got == ["modern" if i % 2 else "legacy" for i in range(20)]


async def test_removed_methods_are_not_found_for_modern_only() -> None:
    d = await _dispatcher()
    legacy = await d.dispatch(JsonRpcRequest(id=1, method="ping", params=None))
    assert isinstance(legacy, JsonRpcResponse) and legacy.result == {}
    modern = await d.dispatch(JsonRpcRequest(id=2, method="ping", params=_MODERN_META))
    assert modern.to_json().count("-32601") == 1


async def test_narrowed_served_revisions_disable_modern() -> None:
    d = await _dispatcher()
    d.served_revisions = frozenset(LEGACY_REVISIONS)
    # Era classification is unchanged (a narrowed server never treats a peer as modern)...
    assert d.resolve_era(_MODERN_META) is ProtocolEra.LEGACY
    # ...and a peer that explicitly declares an unserved revision gets a precise error
    # (server/discover, PRD #2) instead of being silently served as a legacy peer.
    resp = await d.dispatch(JsonRpcRequest(id=1, method="probe", params=_MODERN_META))
    assert resp.to_json().count("-32022") == 1  # UNSUPPORTED_PROTOCOL_VERSION
