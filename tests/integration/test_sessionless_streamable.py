"""Sessionless Streamable HTTP (PRD #9): modern requests and ``stateless_http=True``."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import pytest
from lauren import LaurenFactory, module
from lauren.testing import TestClient

from lauren_mcp import (
    InMemoryEventStore,
    McpServerModule,
    McpToolContext,
    mcp_server,
    mcp_tool,
)
from lauren_mcp._era import META_REVISION_KEY
from lauren_mcp._mcp_version import LEGACY_REVISIONS, MODERN
from lauren_mcp._server._streamable import StreamableSessionStore

_SESSION = "mcp-session-id"
_PROTO = "mcp-protocol-version"
_META = {"_meta": {META_REVISION_KEY: MODERN}}
_ELICIT_META = {
    "_meta": {
        META_REVISION_KEY: MODERN,
        "io.modelcontextprotocol/clientCapabilities": {"elicitation": {}},
    }
}
_INIT = {
    "protocolVersion": "2025-11-25",
    "capabilities": {"elicitation": {}},
    "clientInfo": {"name": "t", "version": "0"},
}


@mcp_server("/mcp")
class _Srv:
    @mcp_tool()
    async def add(self, a: int, b: int) -> int:
        """Add."""
        return a + b

    @mcp_tool()
    async def ask(self, ctx: McpToolContext) -> str:
        """Ask the user (server-to-client request in the legacy era)."""
        await ctx.request_input(
            key="who",
            message="Who?",
            schema={"type": "object", "properties": {"n": {"type": "string"}}},
        )
        return "asked"


def _app(**kw: Any) -> Any:
    kw.setdefault("transport", "streamable")

    @module(imports=[McpServerModule.for_root(_Srv, **kw)])
    class _App:
        pass

    app = LaurenFactory.create(_App)
    TestClient(app)
    return app


def _sessions(app: Any) -> StreamableSessionStore:
    return asyncio.run(app.container.resolve(StreamableSessionStore))  # type: ignore[no-any-return]


def _rpc(client: TestClient, body: dict[str, Any], **headers: str) -> Any:
    return client.post(
        "/mcp/",
        content=json.dumps(body).encode(),
        headers={"content-type": "application/json", **headers},
    )


def _req(id_: int, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}}


# --------------------------------------------------------------------------- modern


class TestModernSessionless:
    def test_tools_list_without_a_session_header(self) -> None:
        app = _app()
        r = _rpc(TestClient(app), _req(1, "tools/list", _META))
        assert r.status_code == 200
        assert [t["name"] for t in r.json()["result"]["tools"]] == ["add", "ask"]
        assert _SESSION not in r.headers
        assert _sessions(app)._sessions == {}

    def test_initialize_is_not_a_modern_method(self) -> None:
        app = _app()
        client = TestClient(app)
        for params in ({**_META, "protocolVersion": MODERN}, {}):
            headers = {} if params else {_PROTO: MODERN}
            r = _rpc(client, _req(1, "initialize", params), **headers)
            assert r.json()["error"]["code"] == -32601
            assert _SESSION not in r.headers
        assert _sessions(app)._sessions == {}

    def test_legacy_initialize_still_mints_a_session(self) -> None:
        r = _rpc(TestClient(_app()), _req(1, "initialize", _INIT))
        assert r.json()["result"]["protocolVersion"] == "2025-11-25"
        assert r.headers[_SESSION]

    def test_get_is_405_naming_subscriptions_listen(self) -> None:
        r = TestClient(_app()).get("/mcp/", headers={"accept": "text/event-stream", _PROTO: MODERN})
        assert r.status_code == 405
        assert r.headers["allow"] == "POST"
        assert "subscriptions/listen" in r.json()["error"]

    def test_delete_is_405(self) -> None:
        r = TestClient(_app()).delete("/mcp/", headers={_PROTO: MODERN})
        assert r.status_code == 405
        assert r.headers["allow"] == "POST"

    def test_session_header_is_ignored_and_logged_once(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        from lauren_mcp._server import _streamable  # noqa: PLC0415

        _streamable._session_with_modern_warned = False
        client = TestClient(_app())
        with caplog.at_level(logging.WARNING, logger=_streamable.__name__):
            for i in (1, 2):
                r = _rpc(client, _req(i, "tools/list", _META), **{_SESSION: "stale"})
                assert r.status_code == 200 and "result" in r.json()
        warned = [m for m in caplog.messages if "carried mcp-session-id" in m]
        assert len(warned) == 1

    def test_sse_response_carries_no_event_ids(self) -> None:
        r = _rpc(
            TestClient(_app()),
            _req(1, "tools/call", {"name": "add", "arguments": {"a": 1, "b": 2}, **_META}),
            accept="application/json, text/event-stream",
        )
        assert r.status_code == 200
        assert "data:" in r.text
        assert not any(line.startswith("id:") for line in r.text.splitlines())

    def test_modern_and_legacy_calls_interleave_without_leaking_sessions(self) -> None:
        app = _app()
        client = TestClient(app)
        sid = _rpc(client, _req(0, "initialize", _INIT)).headers[_SESSION]
        for i in range(1, 7):
            modern = i % 2 == 0
            params: dict[str, Any] = {"name": "add", "arguments": {"a": i, "b": 1}}
            if modern:
                params.update(_META)
            r = _rpc(client, _req(i, "tools/call", params), **({} if modern else {_SESSION: sid}))
            assert r.status_code == 200 and "result" in r.json()
        assert set(_sessions(app)._sessions) == {sid}


class TestFourXx:
    def test_unserved_protocol_header_is_400_listing_served(self) -> None:
        r = _rpc(TestClient(_app()), _req(1, "tools/list", _META), **{_PROTO: "1999-01-01"})
        assert r.status_code == 400
        assert r.json()["id"] == 1
        assert MODERN in r.json()["error"]["data"]["supported"]

    def test_header_disagreeing_with_meta_is_400(self) -> None:
        r = _rpc(TestClient(_app()), _req(1, "tools/list", _META), **{_PROTO: "2025-11-25"})
        assert r.status_code == 400
        assert r.json()["error"]["code"] == -32020  # HEADER_MISMATCH

    def test_discover_ignores_the_header_check(self) -> None:
        r = _rpc(TestClient(_app()), _req(1, "server/discover", _META), **{_PROTO: "1999-01-01"})
        assert r.status_code == 200
        assert r.json()["result"]["supportedVersions"][0] == MODERN

    def test_narrowed_to_legacy_rejects_the_modern_header(self) -> None:
        client = TestClient(_app(protocol_eras=frozenset(LEGACY_REVISIONS)))
        r = _rpc(client, _req(1, "tools/list", _META), **{_PROTO: MODERN})
        assert r.status_code == 400
        assert MODERN not in r.json()["error"]["data"]["supported"]

    def test_legacy_session_errors_are_unchanged(self) -> None:
        client = TestClient(_app())
        missing = _rpc(client, _req(1, "tools/list"))
        assert missing.status_code == 400
        assert missing.json() == {"error": "Missing 'mcp-session-id' header"}
        unknown = _rpc(client, _req(2, "tools/list"), **{_SESSION: "nope"})
        assert unknown.status_code == 404
        # A bad version header on a sessioned (legacy) request is not validated: unchanged.
        sid = _rpc(client, _req(3, "initialize", _INIT)).headers[_SESSION]
        ok = _rpc(client, _req(4, "tools/list"), **{_SESSION: sid, _PROTO: "1999-01-01"})
        assert ok.status_code == 200

    def test_legacy_flow_unchanged(self) -> None:
        client = TestClient(_app())
        init = _rpc(client, _req(0, "initialize", _INIT))
        sid = init.headers[_SESSION]
        assert init.headers[_PROTO] == "2025-11-25"
        assert _rpc(client, _req(1, "tools/list"), **{_SESSION: sid}).status_code == 200
        assert client.delete("/mcp/", headers={_SESSION: sid}).status_code == 204
        assert _rpc(client, _req(2, "tools/list"), **{_SESSION: sid}).status_code == 404


# ------------------------------------------------------------------ stateless_http=True


class TestStatelessHttp:
    def test_legacy_flow_needs_no_session(self) -> None:
        app = _app(stateless_http=True)
        client = TestClient(app)
        init = _rpc(client, _req(0, "initialize", _INIT))
        assert init.status_code == 200
        assert init.json()["result"]["protocolVersion"] == "2025-11-25"
        assert _SESSION not in init.headers
        note = _rpc(client, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        assert note.status_code == 202
        r = _rpc(
            client,
            _req(1, "tools/call", {"name": "add", "arguments": {"a": 2, "b": 3}}),
            **{_PROTO: "2025-11-25"},
        )
        assert r.status_code == 200
        assert r.json()["result"]["content"][0]["text"] == "5"
        assert _sessions(app)._sessions == {}

    def test_a_stale_session_header_is_ignored_not_404(self) -> None:
        r = _rpc(TestClient(_app(stateless_http=True)), _req(1, "tools/list"), **{_SESSION: "old"})
        assert r.status_code == 200

    def test_get_and_delete_are_405(self) -> None:
        client = TestClient(_app(stateless_http=True))
        get = client.get("/mcp/", headers={"accept": "text/event-stream"})
        assert get.status_code == 405 and get.headers["allow"] == "POST"
        assert "stateless" in get.json()["error"]
        assert client.delete("/mcp/", headers={_SESSION: "x"}).status_code == 405

    def test_modern_request_still_works(self) -> None:
        r = _rpc(TestClient(_app(stateless_http=True)), _req(1, "tools/list", _META))
        assert r.status_code == 200 and "result" in r.json()

    def test_unserved_protocol_header_is_400(self) -> None:
        client = TestClient(_app(stateless_http=True))
        r = _rpc(client, _req(1, "tools/list"), **{_PROTO: "1999-01-01"})
        assert r.status_code == 400

    def test_server_to_client_request_is_unavailable_not_hung(self) -> None:
        client = TestClient(_app(stateless_http=True))
        r = _rpc(client, _req(1, "tools/call", {"name": "ask", "arguments": {}}))
        assert r.status_code == 200
        # A capability the client never declared is a protocol refusal (-32021), not a
        # tool failure; the point of the test is that it answers rather than hangs.
        error = r.json()["error"]
        assert error["code"] == -32021
        assert error["data"]["requiredCapabilities"] == {"elicitation": {}}

    def test_option_requires_the_streamable_transport(self) -> None:
        with pytest.raises(ValueError, match="stateless_http"):
            McpServerModule.for_root(_Srv, transport="ws", stateless_http=True)
        with pytest.raises(ValueError, match="event_store"):
            McpServerModule.for_root(_Srv, transport="sse", event_store=InMemoryEventStore())
        McpServerModule.for_root(_Srv, transport="all", stateless_http=True)

    def test_default_is_unchanged(self) -> None:
        r = _rpc(TestClient(_app()), _req(1, "tools/list"))
        assert r.status_code == 400  # legacy still needs a session

    def test_warns_when_the_mrtr_secret_is_not_shared(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        from lauren_mcp import MrtrStateCodec  # noqa: PLC0415
        from lauren_mcp.server import _module  # noqa: PLC0415

        monkeypatch.delenv("LAUREN_MCP_MRTR_SECRET", raising=False)
        with caplog.at_level(logging.WARNING, logger=_module.__name__):
            McpServerModule.for_root(_Srv, transport="streamable", stateless_http=True)
        assert any("LAUREN_MCP_MRTR_SECRET" in m for m in caplog.messages)
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger=_module.__name__):
            McpServerModule.for_root(
                _Srv,
                transport="streamable",
                stateless_http=True,
                mrtr_codec=MrtrStateCodec(secret=b"s" * 32),
            )
            monkeypatch.setenv("LAUREN_MCP_MRTR_SECRET", "shared")
            McpServerModule.for_root(_Srv, transport="streamable", stateless_http=True)
        assert not any("LAUREN_MCP_MRTR_SECRET" in m for m in caplog.messages)


# ----------------------------------------------------------------------- event store


class TestEventStoreInterplay:
    def test_for_root_hands_the_store_to_the_streamable_controller(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from lauren_mcp.server import _module  # noqa: PLC0415

        seen: dict[str, Any] = {}
        real = _module.mcp_streamable_http_controller

        def spy(path: str, **kw: Any) -> Any:
            seen.update(kw)
            return real(path, **kw)

        monkeypatch.setattr(_module, "mcp_streamable_http_controller", spy)
        store = InMemoryEventStore()
        McpServerModule.for_root(_Srv, transport="streamable", event_store=store)
        assert seen["event_store"] is store and seen["stateless"] is False

    def test_stateless_with_a_store_logs_a_warning(self, caplog: pytest.LogCaptureFixture) -> None:
        from lauren_mcp._server import _streamable  # noqa: PLC0415

        with caplog.at_level(logging.WARNING, logger=_streamable.__name__):
            McpServerModule.for_root(
                _Srv, transport="streamable", stateless_http=True, event_store=InMemoryEventStore()
            )
        assert any("event_store is ignored" in m for m in caplog.messages)

    def test_modern_traffic_never_touches_the_store(self) -> None:
        class Spy(InMemoryEventStore):
            stored = 0

            async def store_event(self, session_id: str, event_id: str, data: str) -> None:
                type(self).stored += 1
                await super().store_event(session_id, event_id, data)

        client = TestClient(_app(event_store=Spy()))
        for i in range(3):
            assert _rpc(client, _req(i, "tools/list", _META)).status_code == 200
        assert Spy.stored == 0


# ------------------------------------------------------------------- with bearer auth


class TestSessionlessWithAuthorization:
    """Authorization runs before routing: a sessionless endpoint is not an open one."""

    _SECRET = "s" * 40
    _URI = "https://tools.example.com/mcp"

    def _token(self) -> str:
        import base64  # noqa: PLC0415
        import hashlib  # noqa: PLC0415
        import hmac  # noqa: PLC0415
        import time  # noqa: PLC0415

        def b64(raw: bytes) -> str:
            return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

        body = {"aud": self._URI, "iss": "https://auth.example.com", "exp": time.time() + 60}
        h, p = b64(b'{"alg":"HS256"}'), b64(json.dumps(body).encode())
        sig = hmac.new(self._SECRET.encode(), f"{h}.{p}".encode(), hashlib.sha256).digest()
        return f"{h}.{p}.{b64(sig)}"

    def _client(self) -> TestClient:
        from lauren_mcp import HmacTokenVerifier, OAuthSettings, ResourcePolicy  # noqa: PLC0415

        settings = OAuthSettings(
            verifier=HmacTokenVerifier(self._SECRET),
            resource_policy=ResourcePolicy(
                canonical_uri=self._URI,
                issuer="https://auth.example.com",
                metadata_url="https://tools.example.com/.well-known/oauth-protected-resource",
            ),
        )
        app = _app(stateless_http=True, oauth_settings=settings)
        return TestClient(app, base_url="http://localhost")

    def test_unauthenticated_requests_are_challenged_before_any_routing(self) -> None:
        client = self._client()
        post = _rpc(client, _req(1, "tools/list", _META))
        assert post.status_code == 401 and "www-authenticate" in post.headers
        get = client.get("/mcp/", headers={_PROTO: MODERN})
        assert get.status_code == 401
        assert client.delete("/mcp/", headers={_PROTO: MODERN}).status_code == 401

    def test_a_valid_token_reaches_the_sessionless_answers(self) -> None:
        client = self._client()
        auth = {"authorization": f"Bearer {self._token()}"}
        ok = _rpc(client, _req(1, "tools/list", _META), **auth)
        assert ok.status_code == 200 and _SESSION not in ok.headers
        assert client.get("/mcp/", headers={_PROTO: MODERN, **auth}).status_code == 405
