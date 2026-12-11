"""Server-side bearer-token validation: audience binding, issuer, expiry, scope.

Implements the resource side of RFC 8707 (resource indicators): the client asks for a
token *for* a resource, and this module checks that a presented token *names* this
server.  Without that check a token minted for server A is a valid credential at
server B (the confused-deputy / cross-resource replay class).

The module is opt-in and stdlib-only.  A Streamable HTTP server enforces nothing
unless its ``oauth_settings`` carries *both* a :class:`TokenVerifier` (signature) and
a :class:`ResourcePolicy` (claims); see :func:`resolve_enforcement`.

Security properties:

* the audience comparison is exact after canonicalisation (:func:`canonicalize_resource`),
  with no prefix or substring matching;
* a token that carries an audience naming *another* resource is rejected even when
  ``require_audience`` is ``False``; that flag only decides what happens to a token
  with no audience at all;
* ``HmacTokenVerifier`` accepts HS256 only, never ``alg: none``, compares signatures
  in constant time, and checks the signature before it parses the payload;
* a token, a secret or a claim value is never logged and never echoed in a response.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import inspect
import json
import logging
import math
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlparse

from lauren_mcp._resource import canonicalize_resource

__all__ = [
    "AuthDecision",
    "HmacTokenVerifier",
    "JwksTokenVerifier",
    "TokenVerifierChain",
    "OAuthSettings",
    "ResourcePolicy",
    "TokenRejected",
    "TokenVerifier",
    "authenticate_bearer",
    "build_challenge",
    "canonicalize_resource",
    "check_claims",
    "resolve_enforcement",
]

_logger = logging.getLogger(__name__)

#: Longest bearer token we will even look at (bytes).  Bounds the work an
#: unauthenticated caller can make the verifier do.
_MAX_TOKEN_LEN = 16 * 1024
_TOKEN68 = re.compile(r"[A-Za-z0-9\-._~+/]+=*\Z")
_B64URL = re.compile(r"[A-Za-z0-9_-]*\Z")
#: RFC 6750 section 3: the characters allowed in error-description / scope values.
_UNSAFE_QUOTED = re.compile(r"[^\x20\x21\x23-\x5b\x5d-\x7e]")
#: HS256 needs a key at least as long as the hash output (RFC 7518 section 3.2).
_MIN_HMAC_KEY_LEN = 32


class TokenRejected(Exception):
    """Raised by a :class:`TokenVerifier` when a token must not be accepted.

    *detail* becomes the response's ``error_description``: keep it a short fixed
    phrase and never put the token, a secret or a claim value in it.
    """

    def __init__(self, detail: str = "token verification failed") -> None:
        super().__init__(detail)
        self.detail = detail


@runtime_checkable
class TokenVerifier(Protocol):
    """Checks a bearer token's authenticity and returns its claims.

    ``verify`` may be a plain method or a coroutine function.  It must raise
    :class:`TokenRejected` for any token it does not trust, and must *only* establish
    authenticity (signature, or an introspection round-trip): audience, issuer,
    expiry and scope are checked afterwards by :func:`check_claims` against the
    server's :class:`ResourcePolicy`, so a verifier cannot forget them.
    """

    def verify(self, token: str) -> Mapping[str, Any] | Any:
        """Return the token's claims, or raise :class:`TokenRejected`."""
        ...


@dataclass(frozen=True)
class ResourcePolicy:
    """What a presented token must say about *this* server.

    Parameters
    ----------
    canonical_uri:
        The canonical URI of this MCP server, e.g. ``"https://tools-a.example.com/mcp"``.
        A token's ``aud`` (or RFC 8707 ``resource``) must name exactly this URI.
    issuer:
        Required ``iss`` value (SEP-2468), compared exactly.  ``None`` means the issuer
        is not checked.  When set, a token with no ``iss`` is rejected.
    require_audience:
        ``True`` (default): a token with no ``aud``/``resource`` claim is rejected.
        ``False``: such a token is accepted, but a token that *does* carry an audience
        must still name this server.
    require_expiry:
        ``True`` (default): a token with no ``exp`` claim is rejected, so a leaked
        token cannot live forever (RFC 9068 requires ``exp``).
    required_scopes:
        Scopes the token must grant (all of them), read from ``scope`` or ``scp``.
    clock_skew_s:
        Tolerance applied to ``exp`` and ``nbf``.
    metadata_url:
        Absolute URL of this server's RFC 9728 protected-resource metadata, advertised
        as ``resource_metadata`` in ``WWW-Authenticate``.  It comes from the operator,
        never from an inbound request.
    require_subject:
        ``True``: a token with no ``sub`` is rejected.  ``False`` (default): no check
        on the presence of a subject.
    subject_binding:
        Optional ``(claim, expected)``: a callable mapping the authenticated subject to
        the value that claim must equal for *this* request (for example the tenant id
        resolved from the request path).  ``None`` (default) binds nothing.  A token
        that names a different tenant is rejected even when everything else is valid.
    """

    canonical_uri: str
    issuer: str | None = None
    require_audience: bool = True
    require_expiry: bool = True
    required_scopes: tuple[str, ...] = ()
    clock_skew_s: int = 60
    metadata_url: str | None = None
    require_subject: bool = False
    subject_binding: tuple[str, Callable[[str], str | None]] | None = None

    def __post_init__(self) -> None:
        # Fail in the operator's constructor, not on the first request.
        canonicalize_resource(self.canonical_uri)
        if self.clock_skew_s < 0:
            raise ValueError("clock_skew_s must be >= 0")


@dataclass(frozen=True)
class AuthDecision:
    """Outcome of validating one request's credentials."""

    allowed: bool
    claims: Mapping[str, Any] | None = field(default=None, repr=False)
    #: RFC 6750 error code: ``invalid_token`` or ``insufficient_scope``; ``None``
    #: when no credentials were presented at all (RFC 6750 section 3.1).
    error: str | None = None
    detail: str | None = None

    @property
    def status(self) -> int:
        """HTTP status for a rejection: ``403`` for insufficient scope, else ``401``."""
        return 403 if self.error == "insufficient_scope" else 401


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _is_number(value: Any) -> bool:
    # NaN compares False to everything, so it would silently pass an expiry check.
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _granted_scopes(claims: Mapping[str, Any]) -> set[str]:
    granted: set[str] = set()
    for key in ("scope", "scp"):
        for item in _as_list(claims.get(key)):
            if isinstance(item, str):
                granted.update(item.split())
    return granted


def check_claims(
    claims: Mapping[str, Any], policy: ResourcePolicy, now: float | None = None
) -> AuthDecision:
    """Check already-authenticated *claims* against *policy*.

    ``aud`` may be a string or a list, and an RFC 8707 ``resource`` echo (RFC 9068) is
    honoured alongside it.  Entries that are not valid resource URIs (a bare client id,
    say) never match: they are treated as naming some other audience.
    """

    def deny(detail: str, error: str = "invalid_token") -> AuthDecision:
        return AuthDecision(False, error=error, detail=detail)

    current = time.time() if now is None else now
    skew = policy.clock_skew_s

    audiences: set[str] = set()
    present = False
    for key in ("aud", "resource"):
        for entry in _as_list(claims.get(key)):
            present = True
            if isinstance(entry, str):
                try:
                    audiences.add(canonicalize_resource(entry))
                except ValueError:
                    continue
    if present:
        # A token bound to another resource is never ours, whatever the flag says.
        if canonicalize_resource(policy.canonical_uri) not in audiences:
            return deny("audience does not name this resource")
    elif policy.require_audience:
        return deny("token has no audience")

    if policy.issuer is not None:
        iss = claims.get("iss")
        if not isinstance(iss, str) or iss != policy.issuer:
            return deny("issuer mismatch")

    subject = claims.get("sub")
    if policy.require_subject and not (isinstance(subject, str) and subject):
        return deny("token has no subject")
    if policy.subject_binding is not None:
        claim_name, expected_for = policy.subject_binding
        if not (isinstance(subject, str) and subject):
            return deny("token has no subject")
        expected = expected_for(subject)
        if expected is None or claims.get(claim_name) != expected:
            return deny(f"token is not bound to this request's {claim_name}")

    exp = claims.get("exp")
    if exp is None:
        if policy.require_expiry:
            return deny("token has no expiry")
    elif not _is_number(exp) or current > exp + skew:
        return deny("token expired")
    nbf = claims.get("nbf")
    if nbf is not None and (not _is_number(nbf) or current + skew < nbf):
        return deny("token not yet valid")

    if policy.required_scopes:
        granted = _granted_scopes(claims)
        if not set(policy.required_scopes) <= granted:
            return deny("insufficient scope", error="insufficient_scope")

    return AuthDecision(True, claims=claims)


def _b64url_decode(segment: str) -> bytes:
    if not _B64URL.match(segment):
        raise TokenRejected("malformed token")
    try:
        return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))
    except (binascii.Error, ValueError) as exc:
        raise TokenRejected("malformed token") from exc


class HmacTokenVerifier:
    """Verify HS256 JWTs signed with a shared secret, using only the standard library.

    This is the default, dependency-free verifier.  It accepts the ``HS256`` algorithm
    and nothing else: ``alg: none`` and every other algorithm (including ``RS256``) are
    rejected.  For asymmetric (JWKS) tokens either verify at a gateway in front of the
    server, or supply your own :class:`TokenVerifier`: signature verification of
    asymmetric tokens is not shipped here, to keep the runtime dependencies unchanged.

    The signature is checked, in constant time, *before* the payload is parsed.

    Parameters
    ----------
    secret:
        The shared HMAC key, at least 32 bytes (RFC 7518 section 3.2).
    """

    def __init__(self, secret: str | bytes) -> None:
        key = secret.encode() if isinstance(secret, str) else bytes(secret)
        if len(key) < _MIN_HMAC_KEY_LEN:
            raise ValueError(
                f"HMAC secret must be at least {_MIN_HMAC_KEY_LEN} bytes (RFC 7518 section 3.2)"
            )
        self._key = key

    def __repr__(self) -> str:  # never reveal the key
        return "HmacTokenVerifier(secret=<redacted>)"

    def verify(self, token: str) -> dict[str, Any]:
        if len(token) > _MAX_TOKEN_LEN:
            raise TokenRejected("malformed token")
        parts = token.split(".")
        if len(parts) != 3:
            raise TokenRejected("malformed token")
        header_b64, payload_b64, sig_b64 = parts
        try:
            header = json.loads(_b64url_decode(header_b64))
        except (ValueError, UnicodeDecodeError) as exc:
            raise TokenRejected("malformed token") from exc
        if not isinstance(header, dict):
            raise TokenRejected("malformed token")
        if header.get("alg") != "HS256":
            raise TokenRejected(
                "unsupported signing algorithm: only HS256 is accepted by HmacTokenVerifier"
            )
        if "crit" in header:
            raise TokenRejected("unsupported critical header")
        expected = hmac.new(
            self._key, f"{header_b64}.{payload_b64}".encode("ascii"), hashlib.sha256
        ).digest()
        if not hmac.compare_digest(expected, _b64url_decode(sig_b64)):
            raise TokenRejected("invalid signature")
        try:
            claims = json.loads(_b64url_decode(payload_b64))
        except (ValueError, UnicodeDecodeError) as exc:
            raise TokenRejected("malformed token") from exc
        if not isinstance(claims, dict):
            raise TokenRejected("malformed token")
        return claims


class JwksTokenVerifier:
    """Verify RS256/ES256 JWTs against a JWKS document, in-process.

    The asymmetric counterpart of :class:`HmacTokenVerifier`.  It is **optional**:
    signature verification needs ``cryptography``, so this class raises
    :class:`ImportError` from its constructor unless the ``[jwt]`` extra is
    installed.  Nothing else in lauren-mcp depends on it, and the runtime
    dependencies stay ``lauren``/``anyio``/``jsonschema``.

    Security properties, in the same spirit as the HMAC verifier:

    * only ``RS256`` (RSA/2048 minimum) and ``ES256`` (P-256) are accepted;
      ``alg: none``, HS* and every other algorithm are rejected;
    * the key is selected by ``kid`` when the token carries one, and a token with an
      unknown ``kid`` is rejected rather than tried against every key;
    * the signature is verified *before* the payload is parsed;
    * ``jwks_uri`` must be https, and the document is fetched once and cached for
      ``max_age`` seconds (no per-request network call).

    Parameters
    ----------
    jwks_uri:
        The authorization server's ``jwks_uri`` (https only).
    max_age:
        Seconds the fetched key set may be reused before refetching.
    issuer:
        Optional ``iss`` to require.  Audience/expiry stay in
        :func:`check_claims` with the :class:`ResourcePolicy`.
    """

    _ALGORITHMS = {"RS256": "RSA", "ES256": "EC"}
    _MIN_RSA_BITS = 2048

    def __init__(
        self,
        jwks_uri: str,
        *,
        max_age: float = 3600.0,
        issuer: str | None = None,
        fetcher: Any | None = None,
    ) -> None:
        try:
            from cryptography.hazmat.primitives import hashes, serialization  # noqa: F401, PLC0415
            from cryptography.hazmat.primitives.asymmetric import (  # noqa: F401, PLC0415
                ec,
                padding,
                rsa,
            )
        except ImportError as exc:  # pragma: no cover - optional extra
            raise ImportError(
                "JWKS verification needs the 'jwt' extra: pip install 'lauren-mcp[jwt]'"
            ) from exc
        parsed = urlparse(jwks_uri)
        if parsed.scheme != "https":
            raise ValueError("jwks_uri must be https")
        self._jwks_uri = jwks_uri
        self._max_age = max_age
        self._issuer = issuer
        self._fetcher = fetcher or _fetch_json
        self._keys: dict[str, Any] = {}
        self._fetched_at = 0.0

    def __repr__(self) -> str:
        return f"JwksTokenVerifier(jwks_uri={self._jwks_uri!r})"

    def _key_set(self) -> dict[str, Any]:
        now = time.monotonic()
        if self._keys and now - self._fetched_at < self._max_age:
            return self._keys
        document = self._fetcher(self._jwks_uri)
        if not isinstance(document, Mapping):
            raise TokenRejected("jwks document is not an object")
        keys: dict[str, Any] = {}
        for entry in document.get("keys", []):
            if not isinstance(entry, Mapping):
                continue
            kid = entry.get("kid")
            if isinstance(kid, str):
                keys[kid] = entry
        self._keys, self._fetched_at = keys, now
        return keys

    def verify(self, token: str) -> dict[str, Any]:
        if len(token) > _MAX_TOKEN_LEN:
            raise TokenRejected("malformed token")
        parts = token.split(".")
        if len(parts) != 3:
            raise TokenRejected("malformed token")
        header_b64, payload_b64, sig_b64 = parts
        try:
            header = json.loads(_b64url_decode(header_b64))
        except (ValueError, UnicodeDecodeError) as exc:
            raise TokenRejected("malformed token") from exc
        if not isinstance(header, dict):
            raise TokenRejected("malformed token")
        alg = header.get("alg")
        if alg not in self._ALGORITHMS:
            raise TokenRejected(f"unsupported signing algorithm: {alg!r}")
        if "crit" in header:
            raise TokenRejected("unsupported critical header")
        kid = header.get("kid")
        key_set = self._key_set()
        if isinstance(kid, str):
            jwk = key_set.get(kid)
            if jwk is None:
                raise TokenRejected("no key for this token's kid")
        elif len(key_set) == 1:
            jwk = next(iter(key_set.values()))
        else:
            raise TokenRejected("token carries no kid and the key set has several keys")
        public_key = _jwk_to_public_key(jwk, alg)
        if not _verify_signature(
            public_key, alg, f"{header_b64}.{payload_b64}".encode("ascii"), _b64url_decode(sig_b64)
        ):
            raise TokenRejected("invalid signature")
        try:
            claims = json.loads(_b64url_decode(payload_b64))
        except (ValueError, UnicodeDecodeError) as exc:
            raise TokenRejected("malformed token") from exc
        if not isinstance(claims, dict):
            raise TokenRejected("malformed token")
        if self._issuer is not None and claims.get("iss") != self._issuer:
            raise TokenRejected("wrong issuer")
        return claims


def _jwk_to_public_key(jwk: Mapping[str, Any], alg: str) -> Any:
    """Build a public key from one JWK entry, or reject it."""
    from cryptography.hazmat.primitives.asymmetric import ec, rsa  # noqa: PLC0415

    kty = jwk.get("kty")
    if alg == "RS256" and kty == "RSA":
        n = int.from_bytes(_b64url_decode(str(jwk.get("n", ""))), "big")
        e = int.from_bytes(_b64url_decode(str(jwk.get("e", ""))), "big")
        key = rsa.RSAPublicNumbers(e, n).public_key()
        if key.key_size < JwksTokenVerifier._MIN_RSA_BITS:
            raise TokenRejected("RSA key too small")
        return key
    if alg == "ES256" and kty == "EC":
        if jwk.get("crv") != "P-256":
            raise TokenRejected("unsupported EC curve")
        x = int.from_bytes(_b64url_decode(str(jwk.get("x", ""))), "big")
        y = int.from_bytes(_b64url_decode(str(jwk.get("y", ""))), "big")
        return ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key()
    raise TokenRejected("key type does not match the token's algorithm")


def _verify_signature(public_key: Any, alg: str, signing_input: bytes, signature: bytes) -> bool:
    from cryptography.exceptions import InvalidSignature  # noqa: PLC0415
    from cryptography.hazmat.primitives import hashes  # noqa: PLC0415
    from cryptography.hazmat.primitives.asymmetric import ec, padding  # noqa: PLC0415
    from cryptography.hazmat.primitives.asymmetric.utils import (  # noqa: PLC0415
        encode_dss_signature,
    )

    try:
        if alg == "RS256":
            public_key.verify(signature, signing_input, padding.PKCS1v15(), hashes.SHA256())
            return True
        if len(signature) == 64:  # JWS ES256 is raw r||s, not DER
            signature = encode_dss_signature(
                int.from_bytes(signature[:32], "big"), int.from_bytes(signature[32:], "big")
            )
        public_key.verify(signature, signing_input, ec.ECDSA(hashes.SHA256()))
        return True
    except InvalidSignature:
        return False


def _fetch_json(url: str) -> Any:
    """Fetch and decode a JSON document over https (stdlib, bounded)."""
    import urllib.request  # noqa: PLC0415

    with urllib.request.urlopen(url, timeout=10.0) as response:  # noqa: S310 - https checked
        raw = response.read(_MAX_TOKEN_LEN * 64)
    return json.loads(raw)


class TokenVerifierChain:
    """Try several verifiers in order; the first that authenticates wins.

    A real deployment rotates issuers (an old HS256 key while moving to JWKS, or two
    authorization servers during a migration). Each verifier still raises
    :class:`TokenRejected` for a token it does not trust; a verifier that raises
    anything else is treated as unavailable for that token and the chain moves on, so
    one broken backend cannot make every request succeed and cannot make one fail
    either.
    """

    def __init__(self, verifiers: Sequence[Any]) -> None:
        chain = [v for v in verifiers if callable(getattr(v, "verify", None))]
        if not chain:
            raise ValueError("TokenVerifierChain needs at least one verifier with verify()")
        self._chain = tuple(chain)

    def __repr__(self) -> str:
        return f"TokenVerifierChain({len(self._chain)} verifiers)"

    async def verify(self, token: str) -> Mapping[str, Any]:
        """Return the first verifier's claims, or raise :class:`TokenRejected`."""
        for verifier in self._chain:
            try:
                result = verifier.verify(token)
                if inspect.isawaitable(result):
                    result = await result
            except TokenRejected:
                continue  # this verifier does not own this token; try the next
            except Exception:  # noqa: BLE001 - one broken backend must not decide
                continue
            if isinstance(result, Mapping):
                return result
        raise TokenRejected("no verifier accepted this token")


@dataclass(frozen=True)
class OAuthSettings:
    """Value for ``mcp_streamable_http_controller(oauth_settings=...)`` and
    ``McpServerModule.for_root(oauth_settings=...)``.

    ``authorization_server_metadata`` and ``protected_resource_metadata`` are objects
    with ``to_dict()``, published at the two ``.well-known`` endpoints (RFC 8414 and
    RFC 9728).  ``verifier`` and ``resource_policy`` turn on token enforcement and
    must be given together; leave both ``None`` for the metadata-only behaviour.
    """

    authorization_server_metadata: Any | None = None
    protected_resource_metadata: Any | None = None
    verifier: TokenVerifier | None = None
    resource_policy: ResourcePolicy | None = None

    def __post_init__(self) -> None:
        resolve_enforcement(self)


def resolve_enforcement(oauth_settings: Any | None) -> tuple[TokenVerifier, ResourcePolicy] | None:
    """Read ``verifier`` / ``resource_policy`` from *oauth_settings*.

    Returns ``None`` when neither is set (no enforcement, exactly the behaviour before
    this feature).  Setting only one is refused: a verifier without a policy would
    accept any validly signed token whatever its audience, and a policy without a
    verifier would trust unsigned claims.
    """
    verifier = getattr(oauth_settings, "verifier", None)
    policy = getattr(oauth_settings, "resource_policy", None)
    if verifier is None and policy is None:
        return None
    if verifier is None or policy is None:
        raise ValueError(
            "oauth_settings needs both `verifier` and `resource_policy` to enforce tokens: "
            "a verifier alone ignores the audience, a policy alone trusts unsigned claims"
        )
    if not isinstance(policy, ResourcePolicy):
        raise TypeError("oauth_settings.resource_policy must be a ResourcePolicy")
    if not callable(getattr(verifier, "verify", None)):
        raise TypeError("oauth_settings.verifier must have a verify(token) method")
    return verifier, policy


def _bearer_token(authorization: str | None) -> str | None:
    """Extract the token from an ``Authorization`` header value, or ``None``."""
    if not authorization:
        return None
    scheme, sep, rest = authorization.partition(" ")
    if not sep or scheme.lower() != "bearer":
        return None
    return rest


async def authenticate_bearer(
    authorization: str | None,
    verifier: TokenVerifier,
    policy: ResourcePolicy,
    now: float | None = None,
) -> AuthDecision:
    """Validate an ``Authorization`` header value; never raises, always fails closed."""
    token = _bearer_token(authorization)
    if token is None:
        # RFC 6750 section 3.1: no credentials presented -> no error code.
        return AuthDecision(False, detail="authentication required")
    if not token or len(token) > _MAX_TOKEN_LEN or not _TOKEN68.match(token):
        return AuthDecision(False, error="invalid_token", detail="malformed bearer token")
    try:
        result = verifier.verify(token)
        if inspect.isawaitable(result):
            result = await result
    except TokenRejected as exc:
        return AuthDecision(False, error="invalid_token", detail=exc.detail)
    except Exception as exc:  # noqa: BLE001 - fail closed on a buggy/unavailable verifier
        # Log the type only: a custom verifier's message might contain the token.
        _logger.warning("token verifier raised %s; request rejected", type(exc).__name__)
        return AuthDecision(False, error="invalid_token", detail="token verification failed")
    if not isinstance(result, Mapping):
        _logger.warning("token verifier returned %s, not a mapping", type(result).__name__)
        return AuthDecision(False, error="invalid_token", detail="token verification failed")
    return check_claims(result, policy, now=now)


def _quote(value: str) -> str:
    """A safe RFC 6750 ``quoted-string`` body: unsafe characters are dropped."""
    return _UNSAFE_QUOTED.sub("", value)


def build_challenge(decision: AuthDecision, policy: ResourcePolicy) -> str:
    """The ``WWW-Authenticate`` value for a rejected request (RFC 6750 section 3).

    ``resource_metadata`` comes from *policy* (the operator), never from the request,
    so an attacker's header cannot steer a client to a hostile metadata document.
    """
    params: list[str] = []
    if decision.error is not None:
        params.append(f'error="{_quote(decision.error)}"')
    if decision.detail and decision.error is not None:
        params.append(f'error_description="{_quote(decision.detail)}"')
    if decision.error == "insufficient_scope" and policy.required_scopes:
        params.append(f'scope="{_quote(" ".join(policy.required_scopes))}"')
    if policy.metadata_url:
        params.append(f'resource_metadata="{_quote(policy.metadata_url)}"')
    return "Bearer " + ", ".join(params) if params else "Bearer"
