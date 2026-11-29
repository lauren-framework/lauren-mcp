"""RFC 8707 resource indicators: client request, canonicalisation, claim checks, verifier."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import time
from typing import Any
from urllib.parse import parse_qsl

import pytest

from lauren_mcp._client._oauth import ClientCredentialsProvider
from lauren_mcp._resource import canonicalize_resource
from lauren_mcp._server._auth import (
    HmacTokenVerifier,
    OAuthSettings,
    ResourcePolicy,
    TokenRejected,
    authenticate_bearer,
    build_challenge,
    check_claims,
    resolve_enforcement,
)

from ._fake_http import FakeHttp, install

RES_A = "https://tools-a.example.com/mcp"
RES_B = "https://tools-b.example.com/mcp"
SECRET = "k" * 40
NOW = 1_800_000_000.0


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


# ---------------------------------------------------------------------------
# canonicalize_resource
# ---------------------------------------------------------------------------


class TestCanonicalize:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("https://Tools-A.Example.COM/mcp", "https://tools-a.example.com/mcp"),
            ("https://a.example.com:443/mcp", "https://a.example.com/mcp"),
            ("http://a.example.com:80/mcp", "http://a.example.com/mcp"),
            ("https://a.example.com:8443/mcp", "https://a.example.com:8443/mcp"),
            ("https://a.example.com", "https://a.example.com/"),
            ("HTTPS://a.example.com/Mcp", "https://a.example.com/Mcp"),
            ("https://[::1]:8443/mcp", "https://[::1]:8443/mcp"),
        ],
    )
    def test_canonical_forms(self, raw, expected):
        assert canonicalize_resource(raw) == expected

    @pytest.mark.parametrize(
        "bad",
        [
            "",
            "relative/path",
            "/mcp",
            "https://a.example.com/mcp#x",
            "https://a.example.com/mcp#",
            "https://a.example.com/mcp?x=1",
            "https://a.example.com/mcp?",
            "ftp://a.example.com/mcp",
            "https://user:pw@a.example.com/mcp",
            "https://a.example.com@evil.example/mcp",
            "https:///mcp",
            "https://a.example.com:99999/mcp",
            "https://a.example.com:0/mcp",
            "https://a.example.com/m cp",
            "https://a.example.com\\@evil/mcp",
            "https://ä.example.com/mcp",
        ],
    )
    def test_rejected(self, bad):
        with pytest.raises(ValueError):
            canonicalize_resource(bad)

    def test_trailing_slash_is_significant(self):
        assert canonicalize_resource("https://a/mcp") != canonicalize_resource("https://a/mcp/")

    def test_error_message_does_not_echo_the_input(self):
        with pytest.raises(ValueError) as ei:
            canonicalize_resource("https://user:topsecret@a.example.com/mcp")
        assert "topsecret" not in str(ei.value)


# ---------------------------------------------------------------------------
# check_claims
# ---------------------------------------------------------------------------

POLICY = ResourcePolicy(RES_A, issuer="https://auth.example.com")


def _claims(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"aud": RES_A, "iss": "https://auth.example.com", "exp": NOW + 600}
    base.update(over)
    return {k: v for k, v in base.items() if v is not None}


class TestCheckClaims:
    def test_matching_audience_allowed(self):
        assert check_claims(_claims(), POLICY, now=NOW).allowed

    def test_audience_list(self):
        assert check_claims(_claims(aud=[RES_B, RES_A]), POLICY, now=NOW).allowed

    def test_resource_claim_echo(self):
        d = check_claims(_claims(aud=None, resource=RES_A), POLICY, now=NOW)
        assert d.allowed

    def test_audience_is_canonicalised(self):
        assert check_claims(
            _claims(aud="HTTPS://TOOLS-A.example.com:443/mcp"), POLICY, now=NOW
        ).allowed

    def test_foreign_audience_rejected(self):
        d = check_claims(_claims(aud=RES_B), POLICY, now=NOW)
        assert (d.allowed, d.error) == (False, "invalid_token")
        assert "audience" in (d.detail or "")

    def test_foreign_audience_rejected_even_when_audience_not_required(self):
        policy = ResourcePolicy(RES_A, require_audience=False)
        assert not check_claims(_claims(aud=RES_B), policy, now=NOW).allowed

    @pytest.mark.parametrize(
        "aud",
        [
            "my-client-id",  # client-shaped
            "https://tools-a.example.com/mcp/",  # trailing slash differs
            "https://tools-a.example.com/mcp/extra",  # no prefix matching
            "https://tools-a.example.com",  # parent is not the resource
            "https://tools-a.example.com/mcp?x=1",  # not a valid resource at all
            "https://evil.example/https://tools-a.example.com/mcp",
            "",
            42,
            {"u": RES_A},
            [],
        ],
    )
    def test_near_misses_never_match(self, aud):
        assert not check_claims(_claims(aud=aud, resource=None), POLICY, now=NOW).allowed

    def test_missing_audience_rejected_by_default(self):
        d = check_claims(_claims(aud=None), POLICY, now=NOW)
        assert (d.allowed, d.error) == (False, "invalid_token")

    def test_missing_audience_accepted_when_not_required(self):
        policy = ResourcePolicy(RES_A, require_audience=False)
        assert check_claims(_claims(aud=None), policy, now=NOW).allowed

    def test_issuer_mismatch_rejected(self):
        assert not check_claims(_claims(iss="https://rogue.example"), POLICY, now=NOW).allowed

    def test_absent_issuer_rejected_when_configured(self):
        assert not check_claims(_claims(iss=None), POLICY, now=NOW).allowed

    def test_absent_issuer_accepted_when_not_configured(self):
        assert check_claims(_claims(iss=None), ResourcePolicy(RES_A), now=NOW).allowed

    def test_issuer_is_compared_exactly(self):
        assert not check_claims(_claims(iss="https://auth.example.com/"), POLICY, now=NOW).allowed

    def test_expired_rejected(self):
        assert not check_claims(_claims(exp=NOW - 120), POLICY, now=NOW).allowed

    def test_expiry_within_skew_accepted(self):
        assert check_claims(_claims(exp=NOW - 30), POLICY, now=NOW).allowed

    def test_missing_expiry_rejected_by_default(self):
        assert not check_claims(_claims(exp=None), POLICY, now=NOW).allowed
        policy = ResourcePolicy(RES_A, require_expiry=False)
        assert check_claims(_claims(exp=None), policy, now=NOW).allowed

    @pytest.mark.parametrize("exp", ["soon", True, float("nan"), None, [1]])
    def test_malformed_expiry_never_passes(self, exp):
        claims = _claims(exp=exp)
        if exp is None:
            claims["exp"] = None  # explicit null, not absent
        assert not check_claims(claims, POLICY, now=NOW).allowed

    def test_not_before_in_the_future_rejected(self):
        assert not check_claims(_claims(nbf=NOW + 600), POLICY, now=NOW).allowed
        assert check_claims(_claims(nbf=NOW + 30), POLICY, now=NOW).allowed

    def test_insufficient_scope_is_403(self):
        policy = ResourcePolicy(RES_A, required_scopes=("mcp.read", "mcp.write"))
        d = check_claims(_claims(scope="mcp.read"), policy, now=NOW)
        assert (d.allowed, d.error, d.status) == (False, "insufficient_scope", 403)
        assert check_claims(_claims(scope="mcp.write mcp.read"), policy, now=NOW).allowed
        assert check_claims(_claims(scp=["mcp.read", "mcp.write"]), policy, now=NOW).allowed

    def test_invalid_token_is_401(self):
        assert check_claims(_claims(aud=RES_B), POLICY, now=NOW).status == 401

    def test_policy_rejects_a_bad_canonical_uri_at_construction(self):
        with pytest.raises(ValueError):
            ResourcePolicy("https://a.example.com/mcp#frag")


# ---------------------------------------------------------------------------
# HmacTokenVerifier
# ---------------------------------------------------------------------------


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _jwt(claims: dict[str, Any], *, secret: str = SECRET, header: dict[str, Any] | None = None):
    h = _b64(json.dumps(header or {"alg": "HS256", "typ": "JWT"}).encode())
    p = _b64(json.dumps(claims).encode())
    sig = hmac.new(secret.encode(), f"{h}.{p}".encode(), hashlib.sha256).digest()
    return f"{h}.{p}.{_b64(sig)}"


class TestHmacTokenVerifier:
    def test_accepts_valid_hs256(self):
        assert HmacTokenVerifier(SECRET).verify(_jwt({"aud": RES_A}))["aud"] == RES_A

    def test_rejects_tampered_payload(self):
        h, _p, s = _jwt({"aud": RES_B}).split(".")
        forged = f"{h}.{_b64(json.dumps({'aud': RES_A}).encode())}.{s}"
        with pytest.raises(TokenRejected, match="signature"):
            HmacTokenVerifier(SECRET).verify(forged)

    def test_rejects_wrong_secret(self):
        with pytest.raises(TokenRejected):
            HmacTokenVerifier(SECRET).verify(_jwt({"aud": RES_A}, secret="z" * 40))

    @pytest.mark.parametrize("alg", ["none", "None", "NONE", "RS256", "HS512", "hs256", ""])
    def test_rejects_every_other_algorithm(self, alg):
        token = _jwt({"aud": RES_A}, header={"alg": alg})
        with pytest.raises(TokenRejected, match="HS256"):
            HmacTokenVerifier(SECRET).verify(token)

    def test_rejects_alg_none_with_empty_signature(self):
        h = _b64(json.dumps({"alg": "none"}).encode())
        p = _b64(json.dumps({"aud": RES_A}).encode())
        with pytest.raises(TokenRejected):
            HmacTokenVerifier(SECRET).verify(f"{h}.{p}.")

    def test_rejects_missing_alg_and_crit(self):
        with pytest.raises(TokenRejected):
            HmacTokenVerifier(SECRET).verify(_jwt({}, header={"typ": "JWT"}))
        with pytest.raises(TokenRejected, match="critical"):
            HmacTokenVerifier(SECRET).verify(_jwt({}, header={"alg": "HS256", "crit": ["x"]}))

    @pytest.mark.parametrize(
        "token", ["", "a.b", "a.b.c.d", "!!!.!!!.!!!", "e30.e30.", "e30.e30.@@@", "x" * 20000]
    )
    def test_rejects_malformed(self, token):
        with pytest.raises(TokenRejected):
            HmacTokenVerifier(SECRET).verify(token)

    def test_rejects_non_object_payload(self):
        h = _b64(json.dumps({"alg": "HS256"}).encode())
        p = _b64(b"[1,2]")
        sig = hmac.new(SECRET.encode(), f"{h}.{p}".encode(), hashlib.sha256).digest()
        with pytest.raises(TokenRejected):
            HmacTokenVerifier(SECRET).verify(f"{h}.{p}.{_b64(sig)}")

    def test_short_secret_refused(self):
        with pytest.raises(ValueError, match="32 bytes"):
            HmacTokenVerifier("short")

    def test_repr_hides_the_secret(self):
        assert SECRET not in repr(HmacTokenVerifier(SECRET))

    def test_rejection_messages_do_not_contain_the_token(self):
        token = _jwt({"aud": RES_B}, secret="z" * 40)
        with pytest.raises(TokenRejected) as ei:
            HmacTokenVerifier(SECRET).verify(token)
        assert token not in ei.value.detail and SECRET not in ei.value.detail


# ---------------------------------------------------------------------------
# authenticate_bearer / challenge / enforcement wiring
# ---------------------------------------------------------------------------


class TestAuthenticateBearer:
    VERIFIER = HmacTokenVerifier(SECRET)

    async def _auth(self, header: str | None, policy: ResourcePolicy = POLICY):
        return await authenticate_bearer(header, self.VERIFIER, policy, now=NOW)

    async def test_valid_token_allowed(self):
        token = _jwt(_claims())
        assert (await self._auth(f"Bearer {token}")).allowed
        assert (await self._auth(f"bearer {token}")).allowed

    async def test_no_header_has_no_error_code(self):
        d = await self._auth(None)
        assert (d.allowed, d.error, d.status) == (False, None, 401)

    async def test_basic_scheme_is_treated_as_no_credentials(self):
        assert (await self._auth("Basic dXNlcjpwdw==")).error is None

    @pytest.mark.parametrize("header", ["Bearer ", "Bearer  tok", "Bearer a b", "Bearer \x00"])
    async def test_malformed_header_is_invalid_token(self, header):
        d = await self._auth(header)
        assert (d.allowed, d.error) == (False, "invalid_token")

    async def test_foreign_audience_token_rejected(self):
        d = await self._auth(f"Bearer {_jwt(_claims(aud=RES_B))}")
        assert (d.allowed, d.error) == (False, "invalid_token")

    async def test_async_verifier_supported(self):
        class V:
            async def verify(self, token: str) -> dict[str, Any]:
                return _claims()

        assert (await authenticate_bearer("Bearer abc", V(), POLICY, now=NOW)).allowed

    async def test_verifier_crash_fails_closed_and_does_not_log_the_token(self, caplog):
        class V:
            def verify(self, token: str) -> dict[str, Any]:
                raise RuntimeError(f"boom {token}")

        with caplog.at_level(logging.DEBUG):
            d = await authenticate_bearer("Bearer sekrettoken", V(), POLICY, now=NOW)
        assert (d.allowed, d.error) == (False, "invalid_token")
        assert "sekrettoken" not in " ".join(r.getMessage() for r in caplog.records)
        assert "sekrettoken" not in (d.detail or "")

    async def test_verifier_returning_non_mapping_fails_closed(self):
        class V:
            def verify(self, token: str) -> Any:
                return "yes"

        assert not (await authenticate_bearer("Bearer abc", V(), POLICY, now=NOW)).allowed


class TestChallenge:
    def test_shape(self):
        policy = ResourcePolicy(RES_A, metadata_url=f"{RES_A}/.well-known/oauth-protected-resource")
        d = check_claims(_claims(aud=RES_B), policy, now=NOW)
        value = build_challenge(d, policy)
        assert value.startswith("Bearer ")
        assert 'error="invalid_token"' in value
        assert 'error_description="audience does not name this resource"' in value
        assert f'resource_metadata="{RES_A}/.well-known/oauth-protected-resource"' in value

    def test_no_credentials_has_no_error(self):
        from lauren_mcp._server._auth import AuthDecision

        assert build_challenge(AuthDecision(False), ResourcePolicy(RES_A)) == "Bearer"

    def test_insufficient_scope_lists_scope(self):
        policy = ResourcePolicy(RES_A, required_scopes=("a", "b"))
        d = check_claims(_claims(scope="a"), policy, now=NOW)
        assert 'scope="a b"' in build_challenge(d, policy)

    def test_values_cannot_break_out_of_the_quoted_string(self):
        from lauren_mcp._server._auth import AuthDecision

        policy = ResourcePolicy(RES_A)
        d = AuthDecision(False, error="invalid_token", detail='x", resource_metadata="https://evil')
        value = build_challenge(d, policy)
        assert value.count('"') == 4
        assert "\r" not in value and "\n" not in value

    def test_metadata_url_comes_from_policy_only(self):
        from lauren_mcp._server._auth import AuthDecision

        value = build_challenge(AuthDecision(False, error="invalid_token"), ResourcePolicy(RES_A))
        assert "resource_metadata" not in value


class TestEnforcementResolution:
    def test_neither_means_no_enforcement(self):
        assert resolve_enforcement(None) is None
        assert resolve_enforcement(OAuthSettings()) is None

    def test_both_enforce(self):
        v = HmacTokenVerifier(SECRET)
        assert resolve_enforcement(OAuthSettings(verifier=v, resource_policy=POLICY)) == (v, POLICY)

    def test_verifier_without_policy_refused(self):
        with pytest.raises(ValueError, match="both"):
            OAuthSettings(verifier=HmacTokenVerifier(SECRET))

    def test_policy_without_verifier_refused(self):
        with pytest.raises(ValueError, match="both"):
            OAuthSettings(resource_policy=POLICY)

    def test_wrong_types_refused(self):
        with pytest.raises(TypeError):
            OAuthSettings(verifier=HmacTokenVerifier(SECRET), resource_policy="https://a/mcp")  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            OAuthSettings(verifier=object(), resource_policy=POLICY)  # type: ignore[arg-type]

    def test_duck_typed_legacy_settings_still_work(self):
        class Legacy:
            authorization_server_metadata = None
            protected_resource_metadata = None

        assert resolve_enforcement(Legacy()) is None


def test_clock_is_real_by_default():
    claims = _claims(exp=time.time() + 600)
    assert check_claims(claims, POLICY).allowed
