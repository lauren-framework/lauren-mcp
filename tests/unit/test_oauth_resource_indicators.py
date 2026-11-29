"""RFC 8707 resource indicators: canonicalisation, claim checks, verifier, challenges."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import time
from typing import Any

import pytest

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

RES_A = "https://tools-a.example.com/mcp"
RES_B = "https://tools-b.example.com/mcp"
SECRET = "k" * 40
NOW = 1_800_000_000.0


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
