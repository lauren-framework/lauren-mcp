"""Server-side audience binding over the Streamable HTTP transport (RFC 8707 / RFC 9728)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

import pytest
from lauren import LaurenFactory, module
from lauren.testing import TestClient

from lauren_mcp import (
    HmacTokenVerifier,
    McpServerModule,
    OAuthSettings,
    ResourcePolicy,
    mcp_server,
    mcp_tool,
)

RES = "https://tools-a.example.com/mcp"
OTHER = "https://tools-b.example.com/mcp"
ISS = "https://auth.example.com"
SECRET = "k" * 40
METADATA_URL = "https://tools-a.example.com/.well-known/oauth-protected-resource"

INIT = json.dumps(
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


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def token(**over: Any) -> str:
    claims: dict[str, Any] = {"aud": RES, "iss": ISS, "exp": time.time() + 600}
    claims.update(over)
    claims = {k: v for k, v in claims.items() if v is not None}
    h = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    p = _b64(json.dumps(claims).encode())
    sig = hmac.new(SECRET.encode(), f"{h}.{p}".encode(), hashlib.sha256).digest()
    return f"{h}.{p}.{_b64(sig)}"


class _PR:
    def to_dict(self) -> dict[str, Any]:
        return {"resource": RES, "authorization_servers": [ISS]}


@mcp_server("/mcp", transport="streamable")
class _Server:
    @mcp_tool()
    async def ping(self) -> str:
        """Ping."""
        return "pong"


def _client(settings: Any | None) -> TestClient:
    @module(
        imports=[McpServerModule.for_root(_Server, transport="streamable", oauth_settings=settings)]
    )
    class _App:
        pass

    app = LaurenFactory.create(_App)
    TestClient(app)  # fire @post_construct
    return TestClient(app, base_url="http://localhost")


def _settings(**policy: Any) -> OAuthSettings:
    return OAuthSettings(
        protected_resource_metadata=_PR(),
        verifier=HmacTokenVerifier(SECRET),
        resource_policy=ResourcePolicy(RES, issuer=ISS, metadata_url=METADATA_URL, **policy),
    )


def _post(client: TestClient, bearer: str | None = None, body: bytes = INIT) -> Any:
    headers = {"content-type": "application/json"}
    if bearer is not None:
        headers["authorization"] = f"Bearer {bearer}"
    return client.post("/mcp/", content=body, headers=headers)


@pytest.fixture(scope="module")
def client() -> TestClient:
    return _client(_settings())


class TestPost:
    def test_matching_audience_is_served(self, client):
        resp = _post(client, token())
        assert resp.status_code == 200
        assert resp.json()["result"]["protocolVersion"]
        assert resp.header("mcp-session-id")

    def test_foreign_audience_is_401_with_challenge(self, client):
        resp = _post(client, token(aud=OTHER))
        assert resp.status_code == 401
        challenge = resp.header("www-authenticate")
        assert challenge.startswith("Bearer ")
        assert 'error="invalid_token"' in challenge
        assert f'resource_metadata="{METADATA_URL}"' in challenge
        assert resp.header("cache-control") == "no-store"
        assert resp.header("mcp-session-id") is None

    def test_missing_audience_is_401_by_default(self, client):
        assert _post(client, token(aud=None)).status_code == 401

    def test_missing_audience_is_200_when_not_required(self):
        c = _client(_settings(require_audience=False))
        assert _post(c, token(aud=None)).status_code == 200
        assert _post(c, token(aud=OTHER)).status_code == 401

    def test_no_token_is_401_without_an_error_code(self, client):
        resp = _post(client)
        assert resp.status_code == 401
        challenge = resp.header("www-authenticate")
        assert "error=" not in challenge
        assert f'resource_metadata="{METADATA_URL}"' in challenge

    def test_issuer_mismatch_is_401(self, client):
        assert _post(client, token(iss="https://rogue.example")).status_code == 401

    def test_absent_issuer_is_401_when_configured(self, client):
        assert _post(client, token(iss=None)).status_code == 401

    def test_expired_token_is_401(self, client):
        assert _post(client, token(exp=time.time() - 3600)).status_code == 401

    def test_token_signed_with_another_secret_is_401(self, client):
        forged = token().rsplit(".", 1)[0] + "." + _b64(b"x" * 32)
        assert _post(client, forged).status_code == 401

    def test_alg_none_token_is_401(self, client):
        h = _b64(json.dumps({"alg": "none"}).encode())
        p = _b64(json.dumps({"aud": RES, "iss": ISS, "exp": time.time() + 600}).encode())
        assert _post(client, f"{h}.{p}.").status_code == 401

    def test_token_in_the_query_string_is_ignored(self, client):
        resp = client.post(
            f"/mcp/?access_token={token()}",
            content=INIT,
            headers={"content-type": "application/json"},
        )
        assert resp.status_code == 401

    def test_insufficient_scope_is_403(self):
        c = _client(_settings(required_scopes=("mcp.write",)))
        resp = _post(c, token(scope="mcp.read"))
        assert resp.status_code == 403
        assert 'error="insufficient_scope"' in resp.header("www-authenticate")
        assert 'scope="mcp.write"' in resp.header("www-authenticate")
        assert _post(c, token(scope="mcp.read mcp.write")).status_code == 200

    def test_rejection_body_reflects_nothing(self, client):
        evil = 'x"; y=<script>'
        resp = _post(client, token(aud=evil))
        assert resp.status_code == 401
        assert evil not in resp.text and evil not in resp.header("www-authenticate")

    def test_body_is_not_parsed_before_authentication(self, client):
        # Garbage that would be a 400 parse error if the parser ran first.
        resp = _post(client, None, body=b"{not json")
        assert resp.status_code == 401

    def test_stateless_modern_path_is_also_protected(self, client):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "server/discover"}).encode()
        assert _post(client, None, body=body).status_code == 401
        assert _post(client, token(aud=OTHER), body=body).status_code == 401
        assert _post(client, token(), body=body).status_code == 200


class TestGetAndDelete:
    def test_get_requires_a_token(self, client):
        resp = client.get("/mcp/", headers={"accept": "text/event-stream"})
        assert resp.status_code == 401
        assert "www-authenticate" in resp.headers

    def test_get_with_foreign_audience_is_401(self, client):
        resp = client.get(
            "/mcp/",
            headers={
                "accept": "text/event-stream",
                "authorization": f"Bearer {token(aud=OTHER)}",
            },
        )
        assert resp.status_code == 401

    def test_get_with_valid_token_gets_past_authentication(self, client):
        resp = client.get("/mcp/", headers={"authorization": f"Bearer {token()}"})
        assert resp.status_code == 405  # needs Accept: text/event-stream, not a 401

    def test_delete_requires_a_token(self, client):
        resp = client.delete("/mcp/", headers={"mcp-session-id": "anything"})
        assert resp.status_code == 401

    def test_delete_with_foreign_audience_cannot_tear_down_a_session(self, client):
        session = _post(client, token()).header("mcp-session-id")
        resp = client.delete(
            "/mcp/",
            headers={"mcp-session-id": session, "authorization": f"Bearer {token(aud=OTHER)}"},
        )
        assert resp.status_code == 401
        # The session survived: an authorised follow-up still finds it.
        note = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode()
        ok = client.post(
            "/mcp/",
            content=note,
            headers={
                "content-type": "application/json",
                "mcp-session-id": session,
                "authorization": f"Bearer {token()}",
            },
        )
        assert ok.status_code == 202

    def test_authorised_delete_works(self, client):
        session = _post(client, token()).header("mcp-session-id")
        resp = client.delete(
            "/mcp/",
            headers={"mcp-session-id": session, "authorization": f"Bearer {token()}"},
        )
        assert resp.status_code == 204


class TestDiscoveryStaysPublic:
    def test_protected_resource_metadata_needs_no_token(self, client):
        resp = client.get("/mcp/.well-known/oauth-protected-resource")
        assert resp.status_code == 200
        assert resp.json()["resource"] == RES

    def test_authorization_server_endpoint_needs_no_token(self, client):
        assert client.get("/mcp/.well-known/oauth-authorization-server").status_code == 404


class TestNoPolicyIsUnchanged:
    @pytest.mark.parametrize("settings", [None, OAuthSettings(protected_resource_metadata=_PR())])
    def test_requests_need_no_token_and_no_challenge_is_sent(self, settings):
        c = _client(settings)
        resp = _post(c)
        assert resp.status_code == 200
        assert resp.header("www-authenticate") is None
        # A bogus Authorization header is not even read.
        assert _post(c, "garbage").status_code == 200

    def test_metadata_bodies_unchanged_when_enforcement_is_on(self, client):
        assert client.get("/mcp/.well-known/oauth-protected-resource").json() == _PR().to_dict()


class TestWiring:
    def test_half_configured_settings_are_refused(self):
        with pytest.raises(ValueError, match="both"):
            OAuthSettings(verifier=HmacTokenVerifier(SECRET))

        class Half:
            authorization_server_metadata = None
            protected_resource_metadata = None
            verifier = HmacTokenVerifier(SECRET)
            resource_policy = None

        from lauren_mcp._server._streamable import mcp_streamable_http_controller

        with pytest.raises(ValueError, match="both"):
            mcp_streamable_http_controller("/mcp", oauth_settings=Half())

    @pytest.mark.parametrize("transport", ["ws", "sse", "both", "all"])
    def test_enforcement_with_a_non_streamable_transport_is_refused(self, transport):
        with pytest.raises(ValueError, match="Streamable HTTP transport only"):
            McpServerModule.for_root(_Server, transport=transport, oauth_settings=_settings())

    def test_metadata_only_settings_allowed_on_any_transport(self):
        McpServerModule.for_root(
            _Server,
            transport="all",
            oauth_settings=OAuthSettings(protected_resource_metadata=_PR()),
        )
