"""Every code example in docs/guides/authorization.md, run for real."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

import pytest
from lauren import LaurenFactory, module
from lauren.testing import TestClient

from lauren_mcp import (
    ClientCredentialsProvider,
    HmacTokenVerifier,
    McpServer,
    McpServerModule,
    OAuthSettings,
    ResourcePolicy,
    TokenRejected,
    mcp_server,
    mcp_tool,
)

SECRET = "s" * 40
URI = "https://tools-a.example.com/mcp"


def _jwt(**claims: object) -> str:
    def b64(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    body = {"aud": URI, "iss": "https://auth.example.com", "exp": time.time() + 60, **claims}
    h, p = b64(b'{"alg":"HS256"}'), b64(json.dumps(body).encode())
    sig = hmac.new(SECRET.encode(), f"{h}.{p}".encode(), hashlib.sha256).digest()
    return f"{h}.{p}.{b64(sig)}"


@mcp_server("/mcp", transport="streamable")
class ToolsA:
    @mcp_tool()
    async def ping(self) -> str:
        """Ping."""
        return "pong"


def test_client_example_binds_the_resource() -> None:
    pytest.importorskip("httpx")
    auth = ClientCredentialsProvider(
        token_endpoint="https://auth.example.com/oauth/token",
        client_id="https://client.example.com/client.json",
        client_secret="...",
        scopes=["mcp.read"],
    )
    McpServer.streamable_http(URI, auth=auth, resource=URI)
    assert auth.resources == (URI,)


def test_server_example_enforces_the_audience() -> None:
    settings = OAuthSettings(
        verifier=HmacTokenVerifier(SECRET),
        resource_policy=ResourcePolicy(
            canonical_uri=URI,
            issuer="https://auth.example.com",
            metadata_url="https://tools-a.example.com/.well-known/oauth-protected-resource",
        ),
    )

    @module(
        imports=[McpServerModule.for_root(ToolsA, transport="streamable", oauth_settings=settings)]
    )
    class App:
        pass

    app = LaurenFactory.create(App)
    TestClient(app)
    client = TestClient(app, base_url="http://localhost")
    init = json.dumps(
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

    def post(token: str | None):
        headers = {"content-type": "application/json"}
        if token:
            headers["authorization"] = f"Bearer {token}"
        return client.post("/mcp/", content=init, headers=headers)

    assert post(_jwt()).status_code == 200
    assert post(_jwt(aud="https://tools-b.example.com/mcp")).status_code == 401
    assert post(None).status_code == 401


async def test_custom_verifier_example() -> None:
    class JwksVerifier:
        async def verify(self, token: str) -> dict:
            if token != "good":
                raise TokenRejected("invalid signature")
            return {"aud": URI, "exp": time.time() + 60}

    from lauren_mcp._server._auth import authenticate_bearer

    policy = ResourcePolicy(URI)
    assert (await authenticate_bearer("Bearer good", JwksVerifier(), policy)).allowed
    assert not (await authenticate_bearer("Bearer bad", JwksVerifier(), policy)).allowed


async def test_cimd_example(monkeypatch: pytest.MonkeyPatch) -> None:
    httpx = pytest.importorskip("httpx")
    from lauren_mcp import fetch_client_metadata

    from ..unit._fake_http import FakeHttp, install

    url = "https://client.example.com/oauth/client.json"
    fake = FakeHttp()
    fake.on(
        "GET",
        url,
        httpx.Response(
            200,
            json={"client_id": url, "redirect_uris": ["https://client.example.com/cb"]},
        ),
    )
    install(monkeypatch, fake)
    doc = await fetch_client_metadata(url, ttl=0)
    assert (doc.client_id, doc.token_endpoint_auth_method) == (url, "none")
