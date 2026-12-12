"""Pure routing: which Streamable HTTP requests are sessionless (no HTTP layer)."""

from __future__ import annotations

from typing import Any

import pytest

from lauren_mcp._era import META_REVISION_KEY, ProtocolEra
from lauren_mcp._mcp_version import LEGACY_REVISIONS, MODERN, SUPPORTED
from lauren_mcp._server._streamable import check_protocol_header, route_request
from lauren_mcp._types import JsonRpcNotification, JsonRpcRequest

_HDR = "mcp-protocol-version"


def _req(method: str = "tools/list", **params: Any) -> JsonRpcRequest:
    return JsonRpcRequest(method=method, id=1, params=params or None)


def _modern(method: str = "tools/list") -> JsonRpcRequest:
    return _req(method, _meta={META_REVISION_KEY: MODERN})


class TestRouteRequest:
    def test_no_meta_is_legacy_and_session_bound(self) -> None:
        route = route_request(_req(), {})
        assert route.era is ProtocolEra.LEGACY
        assert route.sessionless is False
        assert route.reason == "session"

    def test_legacy_revision_in_the_envelope_is_still_sessionless(self) -> None:
        # Any io.modelcontextprotocol/* key means the peer speaks the envelope, and an
        # envelope peer has no session; the era stays legacy, so no result stamping.
        msg = _req(_meta={META_REVISION_KEY: "2025-11-25"})
        route = route_request(msg, {})
        assert route.sessionless and route.reason == "modern-envelope"
        assert route.era is ProtocolEra.LEGACY

    def test_plain_meta_without_envelope_keys_is_session_bound(self) -> None:
        msg = _req(_meta={"progressToken": "p1"})
        assert route_request(msg, {}).sessionless is False

    def test_modern_meta_is_sessionless(self) -> None:
        route = route_request(_modern(), {})
        assert (route.era, route.sessionless, route.reason) == (
            ProtocolEra.MODERN,
            True,
            "modern-era",
        )

    def test_modern_header_alone_is_sessionless(self) -> None:
        route = route_request(_req(), {_HDR: MODERN})
        assert route.era is ProtocolEra.MODERN and route.sessionless

    def test_session_header_does_not_make_a_modern_request_legacy(self) -> None:
        route = route_request(_modern(), {"mcp-session-id": "abc"})
        assert route.sessionless and route.era is ProtocolEra.MODERN

    def test_discover_is_sessionless_in_every_era(self) -> None:
        route = route_request(_req("server/discover"), {})
        assert route.sessionless and route.reason == "discover"
        assert route.era is ProtocolEra.LEGACY

    def test_malformed_modern_envelope_is_sessionless(self) -> None:
        msg = _req(_meta={"io.modelcontextprotocol/clientInfo": {}})
        route = route_request(msg, {})
        assert route.sessionless and route.reason == "modern-envelope"

    def test_stateless_server_serves_every_era_sessionless(self) -> None:
        legacy = route_request(_req("initialize"), {}, stateless=True)
        assert legacy.sessionless and legacy.era is ProtocolEra.LEGACY
        assert route_request(_modern(), {}, stateless=True).era is ProtocolEra.MODERN

    def test_modern_revision_not_served_is_legacy(self) -> None:
        route = route_request(_modern(), {_HDR: MODERN}, served=frozenset(LEGACY_REVISIONS))
        assert route.era is ProtocolEra.LEGACY

    def test_get_and_delete_have_no_body(self) -> None:
        assert route_request(None, {}).sessionless is False
        assert route_request(None, {_HDR: "2025-11-25"}).sessionless is False
        assert route_request(None, {_HDR: MODERN}).sessionless is True
        assert route_request(None, {}, stateless=True).sessionless is True

    def test_notification_and_non_request_messages(self) -> None:
        note = JsonRpcNotification(method="notifications/cancelled", params={"requestId": 1})
        assert route_request(note, {}).sessionless is False
        assert route_request(note, {_HDR: MODERN}).sessionless is True


class TestCheckProtocolHeader:
    def test_absent_header_is_fine(self) -> None:
        assert check_protocol_header(_modern(), {}) is None

    @pytest.mark.parametrize("revision", sorted(SUPPORTED))
    def test_every_served_revision_is_accepted(self, revision: str) -> None:
        assert check_protocol_header(_req(), {_HDR: revision}) is None

    def test_unserved_revision_is_unsupported_version_listing_served(self) -> None:
        err = check_protocol_header(_req(), {_HDR: "1999-01-01"})
        assert err is not None
        assert err.error.code == -32022  # UNSUPPORTED_PROTOCOL_VERSION
        assert err.id == 1
        assert MODERN in err.error.data["supported"]

    def test_header_mismatch_uses_the_spec_code(self) -> None:
        err = check_protocol_header(_modern(), {_HDR: "2025-11-25"})
        assert err is not None and err.error.code == -32020  # HEADER_MISMATCH
        assert "does not match" in err.error.message

    def test_matching_header_and_meta_is_fine(self) -> None:
        assert check_protocol_header(_modern(), {_HDR: MODERN}) is None

    def test_initialize_and_discover_are_exempt(self) -> None:
        assert check_protocol_header(_req("initialize"), {_HDR: "1999-01-01"}) is None
        assert check_protocol_header(_req("server/discover"), {_HDR: "1999-01-01"}) is None

    def test_narrowed_server_rejects_the_modern_header(self) -> None:
        err = check_protocol_header(_req(), {_HDR: MODERN}, served=frozenset(LEGACY_REVISIONS))
        assert err is not None and MODERN not in err.error.data["supported"]

    def test_notification_gets_a_null_id(self) -> None:
        note = JsonRpcNotification(method="notifications/cancelled", params={})
        err = check_protocol_header(note, {_HDR: "1999-01-01"})
        assert err is not None and err.id is None
