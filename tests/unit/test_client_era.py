"""Client era selection: ``era=``, ``server/discover`` fallback and ``McpEraMismatch``."""

from __future__ import annotations

import inspect
from typing import Any

import pytest

from lauren_mcp import McpEraMismatch
from lauren_mcp._client._features import _ClientFeaturesMixin
from lauren_mcp._mcp_version import LEGACY_LATEST, MODERN


class _Features(_ClientFeaturesMixin):
    """Just the mixin, with a scripted ``discover``."""

    def __init__(self, answer: dict[str, Any] | None, **kw: Any) -> None:
        self._answer = answer
        self._init_features(**kw)

    async def discover(self, *, timeout: float | None = None) -> dict[str, Any] | None:
        return self._answer


async def _settle(client: _Features) -> str:
    return await client._settle_era(lambda: client.discover())


def test_era_defaults_to_legacy_and_sends_todays_frame() -> None:
    client = _Features({})
    assert client.era == "legacy"
    assert client._requested_protocol_version == LEGACY_LATEST


async def test_legacy_never_probes() -> None:
    client = _Features(None, era="legacy")
    assert await _settle(client) == "legacy"
    assert client.negotiated_era == "legacy"


async def test_auto_falls_back_to_legacy_when_discovery_is_refused() -> None:
    client = _Features(None, era="auto")
    assert await _settle(client) == "legacy"
    assert client.negotiated_era == "legacy"


async def test_auto_settles_modern_on_a_discovery_answer() -> None:
    client = _Features(
        {
            "supportedVersions": [MODERN],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "s", "version": "1"},
        },
        era="auto",
    )
    assert await _settle(client) == "modern"
    assert client.negotiated_era == "modern"
    assert client.protocol_version == MODERN
    assert client.capabilities == {"tools": {}}


async def test_modern_raises_when_the_server_is_legacy() -> None:
    client = _Features(None, era="modern")
    with pytest.raises(McpEraMismatch) as info:
        await _settle(client)
    assert info.value.requested == "modern"
    assert info.value.observed is None


async def test_modern_requests_the_modern_revision() -> None:
    client = _Features({}, era="modern")
    assert client._requested_protocol_version == MODERN


def test_unsupported_protocol_version_is_rejected() -> None:
    with pytest.raises(ValueError, match="unsupported protocol_version"):
        _Features({}, protocol_version="2027-13-01")


def test_unknown_era_is_rejected() -> None:
    with pytest.raises(ValueError, match="era must be"):
        _Features({}, era="future")  # type: ignore[arg-type]


async def test_discovery_answer_without_versions_is_not_trusted() -> None:
    """A server that answers something else must still get the legacy handshake."""
    client = _Features({"detail": "nope"}, era="auto")
    assert await _settle(client) == "legacy"


def test_protocol_exposes_era_surface() -> None:
    from lauren_mcp import McpClientProtocol

    assert isinstance(McpClientProtocol.era, property)
    assert isinstance(McpClientProtocol.negotiated_era, property)
    assert inspect.iscoroutinefunction(McpClientProtocol.discover)


async def test_auto_does_not_settle_modern_on_a_legacy_only_discovery() -> None:
    """``server/discover`` can be registered by a server that serves only legacy revisions."""
    client = _Features(
        {"supportedVersions": ["2025-11-25"], "capabilities": {}, "serverInfo": {"name": "s"}},
        era="auto",
    )
    assert await _settle(client) == "legacy"
    assert client.negotiated_era == "legacy"
