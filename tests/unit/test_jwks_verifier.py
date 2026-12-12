"""JWKS (RS256/ES256) token verification, and the guards around it."""

from __future__ import annotations

import base64
import json
import time

import pytest

from lauren_mcp._server._auth import JwksTokenVerifier, TokenRejected

crypto = pytest.importorskip("cryptography")


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _rsa_key():
    from cryptography.hazmat.primitives.asymmetric import rsa

    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwk(private_key, kid: str = "k1"):
    from cryptography.hazmat.primitives.asymmetric import rsa

    assert isinstance(private_key, rsa.RSAPrivateKey)
    pub = private_key.public_key().public_numbers()
    return {
        "kty": "RSA",
        "kid": kid,
        "n": _b64(pub.n.to_bytes((pub.n.bit_length() + 7) // 8, "big")),
        "e": _b64(pub.e.to_bytes((pub.e.bit_length() + 7) // 8, "big")),
        "alg": "RS256",
        "use": "sig",
    }


def _token(private_key, claims: dict, kid: str = "k1") -> str:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    header = {"alg": "RS256", "typ": "JWT", "kid": kid}
    h = _b64(json.dumps(header).encode())
    p = _b64(json.dumps(claims).encode())
    sig = private_key.sign(f"{h}.{p}".encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{h}.{p}.{_b64(sig)}"


def _verifier(document: dict, **kw) -> JwksTokenVerifier:
    return JwksTokenVerifier(
        "https://auth.example.com/jwks.json", fetcher=lambda _url: document, **kw
    )


def test_valid_rs256_token_is_accepted() -> None:
    key = _rsa_key()
    v = _verifier({"keys": [_jwk(key)]})
    claims = v.verify(_token(key, {"sub": "u1", "iss": "https://auth.example.com"}))
    assert claims["sub"] == "u1"


def test_wrong_key_is_rejected() -> None:
    key, other = _rsa_key(), _rsa_key()
    v = _verifier({"keys": [_jwk(key)]})
    with pytest.raises(TokenRejected, match="signature"):
        v.verify(_token(other, {"sub": "u1"}))


def test_unknown_kid_is_rejected_not_tried_against_every_key() -> None:
    key = _rsa_key()
    v = _verifier({"keys": [_jwk(key, kid="k1")]})
    with pytest.raises(TokenRejected, match="kid"):
        v.verify(_token(key, {"sub": "u1"}, kid="nope"))


def test_alg_none_is_rejected() -> None:
    key = _rsa_key()
    v = _verifier({"keys": [_jwk(key)]})
    header = _b64(json.dumps({"alg": "none", "kid": "k1"}).encode())
    payload = _b64(json.dumps({"sub": "u1"}).encode())
    with pytest.raises(TokenRejected, match="algorithm"):
        v.verify(f"{header}.{payload}.")


def test_hs256_is_rejected_by_the_jwks_verifier() -> None:
    key = _rsa_key()
    v = _verifier({"keys": [_jwk(key)]})
    header = _b64(json.dumps({"alg": "HS256", "kid": "k1"}).encode())
    payload = _b64(json.dumps({"sub": "u1"}).encode())
    with pytest.raises(TokenRejected, match="algorithm"):
        v.verify(f"{header}.{payload}.{_b64(b'x' * 32)}")


def test_wrong_issuer_is_rejected() -> None:
    key = _rsa_key()
    v = _verifier({"keys": [_jwk(key)]}, issuer="https://auth.example.com")
    with pytest.raises(TokenRejected, match="issuer"):
        v.verify(_token(key, {"sub": "u1", "iss": "https://evil.example"}))


def test_http_jwks_uri_is_refused() -> None:
    with pytest.raises(ValueError, match="https"):
        JwksTokenVerifier("http://auth.example.com/jwks.json", fetcher=lambda _u: {})


def test_the_key_set_is_cached() -> None:
    key = _rsa_key()
    calls: list[str] = []

    def fetch(url: str):
        calls.append(url)
        return {"keys": [_jwk(key)]}

    v = JwksTokenVerifier("https://auth.example.com/jwks.json", fetcher=fetch, max_age=60)
    token = _token(key, {"sub": "u1"})
    v.verify(token)
    v.verify(token)
    assert len(calls) == 1


def test_expired_cache_refetches() -> None:
    key = _rsa_key()
    calls: list[str] = []

    def fetch(url: str):
        calls.append(url)
        return {"keys": [_jwk(key)]}

    v = JwksTokenVerifier("https://auth.example.com/jwks.json", fetcher=fetch, max_age=0.0)
    token = _token(key, {"sub": "u1"})
    v.verify(token)
    time.sleep(0.01)
    v.verify(token)
    assert len(calls) == 2


def test_missing_cryptography_raises_importerror(monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins

    real_import = builtins.__import__

    def _fail(name: str, *a, **kw):
        if name.startswith("cryptography"):
            raise ImportError("no cryptography")
        return real_import(name, *a, **kw)

    monkeypatch.setattr(builtins, "__import__", _fail)
    with pytest.raises(ImportError, match="jwt"):
        JwksTokenVerifier("https://auth.example.com/jwks.json")
