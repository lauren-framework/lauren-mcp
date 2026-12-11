"""TokenVerifierChain and subject binding."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

from lauren_mcp import TokenVerifierChain
from lauren_mcp._server._auth import (
    ResourcePolicy,
    TokenRejected,
    authenticate_bearer,
    check_claims,
)

_URI = "https://tools.example.com/mcp"


class _Verifier:
    """Accepts exactly one token value."""

    def __init__(self, token: str, claims: dict[str, Any] | None = None) -> None:
        self._token = token
        self._claims = claims or {"sub": "u1"}
        self.calls = 0

    def verify(self, token: str) -> dict[str, Any]:
        self.calls += 1
        if token != self._token:
            raise TokenRejected("invalid signature")
        return dict(self._claims)


class _AsyncVerifier(_Verifier):
    async def verify(self, token: str) -> dict[str, Any]:  # type: ignore[override]
        self.calls += 1
        if token != self._token:
            raise TokenRejected("invalid signature")
        return dict(self._claims)


class _Broken:
    def verify(self, token: str) -> dict[str, Any]:
        raise RuntimeError("backend down")


def _policy(**kw: Any) -> ResourcePolicy:
    base: dict[str, Any] = {"canonical_uri": _URI, "require_expiry": False}
    base.update(kw)
    return ResourcePolicy(**base)


def _bearer(token: str) -> str:
    return f"Bearer {token}"


async def test_chain_tries_each_verifier_until_one_accepts() -> None:
    first, second = _Verifier("a"), _Verifier("b")
    chain = TokenVerifierChain([first, second])
    assert (await chain.verify("b"))["sub"] == "u1"
    assert first.calls == 1 and second.calls == 1


async def test_chain_rejects_when_none_accept() -> None:
    chain = TokenVerifierChain([_Verifier("a")])
    with pytest.raises(TokenRejected):
        await chain.verify("zzz")


async def test_chain_skips_a_broken_backend() -> None:
    chain = TokenVerifierChain([_Broken(), _Verifier("good")])
    assert (await chain.verify("good"))["sub"] == "u1"


async def test_chain_handles_async_verifiers() -> None:
    chain = TokenVerifierChain([_AsyncVerifier("tok")])
    assert (await chain.verify("tok"))["sub"] == "u1"


def test_chain_needs_at_least_one_verifier() -> None:
    with pytest.raises(ValueError):
        TokenVerifierChain([])


async def test_authenticate_bearer_uses_the_chain() -> None:
    claims = {"sub": "u1", "aud": _URI}
    chain = TokenVerifierChain([_Verifier("a", claims), _Verifier("b", claims)])
    decision = await authenticate_bearer(_bearer("b"), chain, _policy())
    assert decision.allowed


def test_require_subject_rejects_a_subjectless_token() -> None:
    decision = check_claims({"aud": _URI}, _policy(require_subject=True))
    assert not decision.allowed
    assert decision.detail == "token has no subject"


def test_require_subject_accepts_a_token_with_one() -> None:
    assert check_claims({"aud": _URI, "sub": "u1"}, _policy(require_subject=True)).allowed


def test_subject_binding_matches_the_request_tenant() -> None:
    policy = _policy(subject_binding=("tenant", lambda sub: "acme"))
    assert check_claims({"aud": _URI, "sub": "u1", "tenant": "acme"}, policy).allowed


def test_subject_binding_rejects_another_tenant() -> None:
    policy = _policy(subject_binding=("tenant", lambda sub: "acme"))
    decision = check_claims({"aud": _URI, "sub": "u1", "tenant": "evil"}, policy)
    assert not decision.allowed
    assert "tenant" in decision.detail


def test_subject_binding_can_depend_on_the_subject() -> None:
    policy = _policy(subject_binding=("email", lambda sub: {"u1": "a@x"}.get(sub)))
    assert check_claims({"aud": _URI, "sub": "u1", "email": "a@x"}, policy).allowed
    assert not check_claims({"aud": _URI, "sub": "u2", "email": "a@x"}, policy).allowed


def test_subject_binding_rejects_an_unbound_subject() -> None:
    policy = _policy(subject_binding=("tenant", lambda sub: None))
    assert not check_claims({"aud": _URI, "sub": "u1", "tenant": "acme"}, policy).allowed


def test_no_binding_by_default() -> None:
    assert check_claims({"aud": _URI}, _policy()).allowed
