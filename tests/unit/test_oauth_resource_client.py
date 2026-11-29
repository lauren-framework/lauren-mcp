"""Client side of RFC 8707: the `resource` token-request parameter, binding, secrets."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import parse_qsl

import pytest

pytest.importorskip("httpx")

from lauren_mcp._client._oauth import ClientCredentialsProvider  # noqa: E402

from ._fake_http import FakeHttp, install  # noqa: E402

RES_A = "https://tools-a.example.com/mcp"
RES_B = "https://tools-b.example.com/mcp"


@pytest.fixture
def fake_http(monkeypatch):
    """The fake HTTP layer (name kept short in the tests below)."""
    pytest.importorskip("httpx")
    fake = FakeHttp()
    install(monkeypatch, fake)
    return fake


def _provider(**kw: Any) -> ClientCredentialsProvider:
    return ClientCredentialsProvider(
        token_endpoint="https://auth.example.com/token",
        client_id="https://client.example.com/client.json",
        client_secret="s3cr3t",
        **kw,
    )


def _capture(fake_http: Any) -> list[bytes]:
    import httpx

    bodies: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(request.content)
        return httpx.Response(200, json={"access_token": "tkn", "expires_in": 3600})

    fake_http.on("POST", "https://auth.example.com/token", handler)
    return bodies


# ---------------------------------------------------------------------------
# Client: the resource parameter on the wire
# ---------------------------------------------------------------------------


class TestResourceOnTheWire:
    async def test_single_resource_posted_once(self, fake_http):
        bodies = _capture(fake_http)
        await _provider(resource=RES_A).get_token()
        fields = parse_qsl(bodies[0].decode())
        assert [v for k, v in fields if k == "resource"] == [RES_A]
        assert ("grant_type", "client_credentials") in fields

    async def test_exact_form_encoding(self, fake_http):
        bodies = _capture(fake_http)
        await _provider(resource=RES_A, scopes=["a", "b"]).get_token()
        assert bodies[0] == (
            b"grant_type=client_credentials"
            b"&client_id=https%3A%2F%2Fclient.example.com%2Fclient.json"
            b"&client_secret=s3cr3t&scope=a+b"
            b"&resource=https%3A%2F%2Ftools-a.example.com%2Fmcp"
        )

    async def test_multiple_resources_repeat_in_order_never_joined(self, fake_http):
        bodies = _capture(fake_http)
        await _provider(resource=[RES_B, RES_A]).get_token()
        fields = parse_qsl(bodies[0].decode())
        assert [v for k, v in fields if k == "resource"] == [RES_B, RES_A]
        assert not any(" " in v for k, v in fields if k == "resource")

    async def test_no_resource_form_identical_to_v1(self, fake_http):
        bodies = _capture(fake_http)
        await _provider(extra_params={"audience": "https://api.example.com"}).get_token()
        assert bodies[0] == (
            b"grant_type=client_credentials"
            b"&client_id=https%3A%2F%2Fclient.example.com%2Fclient.json"
            b"&client_secret=s3cr3t&audience=https%3A%2F%2Fapi.example.com"
        )
        assert b"resource" not in bodies[0]

    async def test_resource_is_canonicalised_before_sending(self, fake_http):
        bodies = _capture(fake_http)
        await _provider(resource="HTTPS://Tools-A.Example.com:443/mcp").get_token()
        assert [v for k, v in parse_qsl(bodies[0].decode()) if k == "resource"] == [RES_A]

    async def test_duplicate_resources_collapse(self, fake_http):
        bodies = _capture(fake_http)
        await _provider(resource=[RES_A, "https://TOOLS-A.example.com:443/mcp"]).get_token()
        assert bodies[0].count(b"resource=") == 1

    async def test_retry_after_401_keeps_the_resource(self, fake_http):
        import httpx

        bodies = _capture(fake_http)
        provider = _provider(resource=RES_A)

        class _Req:
            headers: dict[str, str] = {}

        flow = provider.async_auth_flow(_Req())
        await flow.__anext__()
        await flow.asend(httpx.Response(401))
        assert len(bodies) == 2
        assert all(b"resource=https%3A%2F%2Ftools-a.example.com%2Fmcp" in b for b in bodies)

    def test_resource_in_extra_params_is_refused(self):
        with pytest.raises(ValueError, match="resource"):
            _provider(resource=RES_A, extra_params={"resource": RES_B})

    @pytest.mark.parametrize(
        "bad",
        ["https://a.example.com/mcp#frag", "https://a.example.com/mcp?x=1", "/relative", "mcp"],
    )
    def test_bad_resource_fails_in_the_constructor(self, bad):
        with pytest.raises(ValueError):
            _provider(resource=bad)


class TestWithResource:
    def test_binds_once(self):
        p = _provider().with_resource(RES_A)
        assert p.resources == (RES_A,)
        with pytest.raises(ValueError, match="already bound"):
            p.with_resource(RES_B)

    def test_constructor_bound_provider_cannot_rebind(self):
        with pytest.raises(ValueError, match="already bound"):
            _provider(resource=RES_A).with_resource(RES_B)

    async def test_cannot_bind_after_a_token_was_requested(self, fake_http):
        _capture(fake_http)
        p = _provider()
        await p.get_token()
        with pytest.raises(ValueError, match="after a token"):
            p.with_resource(RES_A)


class TestFactory:
    def test_factory_binds_resource(self):
        from lauren_mcp import McpServer

        p = _provider()
        McpServer.streamable_http("https://tools-a.example.com/mcp", auth=p, resource=RES_A)
        assert p.resources == (RES_A,)

    def test_factory_http_binds_resource(self):
        from lauren_mcp import McpServer

        p = _provider()
        McpServer.http("https://tools-a.example.com/mcp", auth=p, resource=RES_A)
        assert p.resources == (RES_A,)

    def test_factory_rejects_resource_without_a_provider(self):
        from lauren_mcp import McpServer

        with pytest.raises(ValueError, match="ClientCredentialsProvider"):
            McpServer.streamable_http("https://x.example.com/mcp", resource=RES_A)
        with pytest.raises(ValueError, match="ClientCredentialsProvider"):
            McpServer.streamable_http("https://x.example.com/mcp", auth=object(), resource=RES_A)

    def test_factory_cannot_rebind_a_bound_provider(self):
        from lauren_mcp import McpServer

        with pytest.raises(ValueError, match="already bound"):
            McpServer.streamable_http(
                "https://x/mcp", auth=_provider(resource=RES_A), resource=RES_B
            )

    def test_unbound_token_logs_info(self, caplog):
        from lauren_mcp import McpServer

        with caplog.at_level(logging.INFO, logger="lauren_mcp._client._factory"):
            McpServer.streamable_http("https://x.example.com/mcp", auth=_provider())
        assert any("not bound to a resource" in r.getMessage() for r in caplog.records)

    def test_no_auth_no_resource_is_silent(self, caplog):
        from lauren_mcp import McpServer

        with caplog.at_level(logging.INFO, logger="lauren_mcp._client._factory"):
            McpServer.streamable_http("https://x.example.com/mcp")
        assert not caplog.records

    def test_stdio_has_no_auth_or_resource(self):
        import inspect

        from lauren_mcp import McpServer

        params = inspect.signature(McpServer.stdio).parameters
        assert "auth" not in params and "resource" not in params


class TestClientIdWarning:
    def test_url_less_client_id_warns_exactly_once(self, caplog):
        with caplog.at_level(logging.WARNING, logger="lauren_mcp._client._oauth"):
            ClientCredentialsProvider("https://auth.example.com/token", "lauren-prod", "s")
        msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
        assert len(msgs) == 1
        assert "not a URL" in msgs[0] and "Client ID Metadata Document" in msgs[0]

    def test_url_client_id_does_not_warn(self, caplog):
        with caplog.at_level(logging.WARNING, logger="lauren_mcp._client._oauth"):
            _provider()
        assert not caplog.records

    async def test_warning_is_not_repeated_per_request(self, fake_http, caplog):
        _capture(fake_http)
        p = ClientCredentialsProvider("https://auth.example.com/token", "opaque-id", "s")
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="lauren_mcp._client._oauth"):
            await p.get_token()
        assert not caplog.records

    def test_cleartext_token_endpoint_warns(self, caplog):
        with caplog.at_level(logging.WARNING, logger="lauren_mcp._client._oauth"):
            ClientCredentialsProvider("http://auth.example.com/token", "https://c.example/c", "s")
        assert any("clear text" in r.getMessage() for r in caplog.records)

    def test_loopback_cleartext_token_endpoint_is_quiet(self, caplog):
        with caplog.at_level(logging.WARNING, logger="lauren_mcp._client._oauth"):
            ClientCredentialsProvider("http://127.0.0.1:9/token", "https://c.example/c", "s")
        assert not caplog.records


# ---------------------------------------------------------------------------
# Client: secrets and redirects (negative tests)
# ---------------------------------------------------------------------------


class TestSecretHandling:
    def test_repr_hides_the_secret(self):
        assert "s3cr3t" not in repr(_provider())

    async def test_token_and_secret_never_logged(self, fake_http, caplog):
        _capture(fake_http)
        with caplog.at_level(logging.DEBUG):
            await _provider(resource=RES_A).get_token()
        text = " ".join(r.getMessage() for r in caplog.records)
        assert "s3cr3t" not in text and "tkn" not in text

    async def test_token_endpoint_redirect_is_an_error_and_secret_is_not_forwarded(self, fake_http):
        import httpx

        fake_http.on(
            "POST",
            "https://auth.example.com/token",
            httpx.Response(302, headers={"location": "https://evil.example/steal"}),
        )
        fake_http.on(
            "POST", "https://evil.example/steal", httpx.Response(200, json={"access_token": "x"})
        )
        with pytest.raises(httpx.HTTPStatusError):
            await _provider(resource=RES_A).get_token()
        assert fake_http.hosts() == {"auth.example.com"}  # never reached the redirect target
