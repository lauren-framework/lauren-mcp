"""OAuth 2.0 client-credentials token provider for MCP HTTP clients.

Implements RFC 8707 resource indicators: pass ``resource=`` and the token request
carries one ``resource`` parameter per resource, so the authorization server can issue
a token bound to that resource instead of one that works everywhere.  The server end
of the binding (checking the token's audience) lives in ``_server/_auth.py``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncGenerator
from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlsplit

from lauren_mcp._resource import canonicalize_resource

_logger = logging.getLogger(__name__)

try:
    import httpx

    _HTTPX_AVAILABLE = True
except ImportError:  # pragma: no cover
    _HTTPX_AVAILABLE = False


@runtime_checkable
class TokenStorage(Protocol):
    """Protocol for token persistence backends."""

    async def get_token(self) -> str | None:
        """Return the current cached token, or ``None`` if absent/expired."""
        ...

    async def set_token(self, token: str, expires_in: int | None = None) -> None:
        """Persist *token*; *expires_in* is seconds from now (``None`` = no expiry)."""
        ...


class InMemoryTokenStorage:
    """Simple in-process token cache with TTL tracking."""

    def __init__(self) -> None:
        self._token: str | None = None
        self._expires_at: float | None = None  # absolute monotonic seconds

    async def get_token(self) -> str | None:
        if self._token is None:
            return None
        if self._expires_at is not None and time.monotonic() >= self._expires_at:
            self._token = None
            self._expires_at = None
            return None
        return self._token

    async def set_token(self, token: str, expires_in: int | None = None) -> None:
        self._token = token
        if expires_in is not None:
            # Subtract a 30-second buffer to refresh before the server rejects it.
            self._expires_at = time.monotonic() + max(expires_in - 30, 1)
        else:
            self._expires_at = None


def _normalize_resources(resource: str | list[str] | tuple[str, ...] | None) -> list[str]:
    """Canonicalise *resource* (RFC 8707) into a de-duplicated, ordered list.

    Raises ``ValueError`` for an unacceptable URI (fragment, query, relative, ...), at
    the caller's construction site rather than on the first token request.
    """
    if resource is None:
        return []
    items = [resource] if isinstance(resource, str) else list(resource)
    out: list[str] = []
    for item in items:
        canonical = canonicalize_resource(item)
        if canonical not in out:
            out.append(canonical)
    return out


def _looks_like_url(value: str) -> bool:
    """True for an ``https`` URL (or loopback ``http``), i.e. a CIMD-shaped client id."""
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    return bool(parts.hostname) and (
        parts.scheme == "https"
        or (parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1", "::1"))
    )


def _is_loopback_host(host: str | None) -> bool:
    return host in ("localhost", "127.0.0.1", "::1")


class ClientCredentialsProvider:
    """``httpx.AsyncAuth``-compatible OAuth 2.0 client-credentials token provider.

    Fetches a bearer token from *token_endpoint* using the
    ``client_credentials`` grant, caches it in *storage*, and automatically
    refreshes it when the cache misses (or is about to expire).  On a ``401``
    response the provider invalidates the cache and retries the request once.

    Usage::

        auth = ClientCredentialsProvider(
            token_endpoint="https://auth.example.com/oauth/token",
            client_id="my-service",
            client_secret="s3cr3t",
            scopes=["mcp.read", "mcp.write"],
        )
        client = McpServer.streamable_http("https://api.example.com/mcp", auth=auth)
        await client.connect()

    Parameters
    ----------
    token_endpoint:
        Full URL of the token endpoint.
    client_id:
        OAuth client identifier.
    client_secret:
        OAuth client secret.
    scopes:
        Optional list of scope strings to request.
    storage:
        Token cache backend.  Defaults to :class:`InMemoryTokenStorage`.
    extra_params:
        Additional form fields to include in the token request body.  This is a
        vendor escape hatch (e.g. Auth0's ``audience``), not a substitute for an
        RFC 8707 resource indicator: prefer ``resource``.
    resource:
        The resource (MCP server URI) the token is for, or a list of them (RFC 8707).
        Each is canonicalised (no fragment or query, lower-case host, default port
        dropped) and sent as its own repeated ``resource`` form parameter, never
        space-joined.  Without it the authorization server mints a token with its
        default audience, which in practice works at every server that trusts it.
        Pass it, and run one client per resource.  :meth:`McpServer.streamable_http`
        and :meth:`McpServer.http` accept ``resource=`` too and bind it for you.

    Notes
    -----
    Dynamic client registration is deprecated in MCP ``2026-07-28`` (at least a
    12-month window before removal) and is not implemented here.  Prefer a Client ID
    Metadata Document (see :func:`lauren_mcp.fetch_client_metadata`).  A ``client_id``
    that is not a URL is the dynamically-registered shape, so a warning is logged once
    at construction.  The token request is never redirected: a redirect from the token
    endpoint is an error, so the client secret cannot be forwarded to another host.
    The token, the secret and the response body are never logged.
    """

    def __init__(
        self,
        token_endpoint: str,
        client_id: str,
        client_secret: str,
        scopes: list[str] | None = None,
        storage: TokenStorage | None = None,
        extra_params: dict[str, str] | None = None,
        resource: str | list[str] | None = None,
    ) -> None:
        if not _HTTPX_AVAILABLE:
            raise ImportError(
                "Install lauren-mcp[http] to use ClientCredentialsProvider: "
                "pip install 'lauren-mcp[http]'"
            )
        self._token_endpoint = token_endpoint
        self._client_id = client_id
        self._client_secret = client_secret
        self._scopes = scopes or []
        self._storage: TokenStorage = storage or InMemoryTokenStorage()
        self._extra_params = extra_params or {}
        self._resources = _normalize_resources(resource)
        if self._resources and "resource" in self._extra_params:
            raise ValueError(
                "extra_params must not contain 'resource': pass resource= instead, "
                "so the parameter is canonicalised and sent exactly once"
            )
        self._token_requested = False
        self._lock = asyncio.Lock()
        if not _looks_like_url(client_id):
            _logger.warning(
                "client_id %r is not a URL: dynamic client registration is deprecated in "
                "2026-07-28 (>=12 months to removal). Prefer a Client ID Metadata Document.",
                client_id,
            )
        endpoint = urlsplit(token_endpoint)
        if endpoint.scheme != "https" and not _is_loopback_host(endpoint.hostname):
            _logger.warning(
                "token_endpoint %s does not use https: the client secret would be sent "
                "in clear text",
                f"{endpoint.scheme}://{endpoint.hostname}",
            )

    def __repr__(self) -> str:  # never reveal the secret
        return (
            f"ClientCredentialsProvider(token_endpoint={self._token_endpoint!r}, "
            f"client_id={self._client_id!r}, resource={self._resources!r})"
        )

    @property
    def resources(self) -> tuple[str, ...]:
        """The canonical resource indicators this provider requests tokens for."""
        return tuple(self._resources)

    def with_resource(self, resource: str | list[str]) -> ClientCredentialsProvider:
        """Bind this provider to *resource* (RFC 8707) and return ``self``.

        Used by the client factories so a provider can be created before the server URL
        is known.  A provider can be bound exactly once, and only before its first
        token request: rebinding would let a cached token for the old resource be sent
        to the new one.

        Raises
        ------
        ValueError
            If the provider is already bound to a resource, has already requested a
            token, or *resource* is not an acceptable resource URI.
        """
        if self._resources:
            raise ValueError("this provider is already bound to a resource; create a new one")
        if self._token_requested:
            raise ValueError("cannot bind a resource after a token was requested")
        resources = _normalize_resources(resource)
        if "resource" in self._extra_params:
            raise ValueError("extra_params must not contain 'resource'")
        self._resources = resources
        return self

    async def get_token(self) -> str:
        """Return a valid bearer token, fetching a new one if necessary."""
        cached = await self._storage.get_token()
        if cached is not None:
            return cached
        async with self._lock:
            # Double-checked locking: another coroutine may have fetched it.
            cached = await self._storage.get_token()
            if cached is not None:
                return cached
            return await self._fetch_token()

    async def _fetch_token(self) -> str:
        data: dict[str, str] = {
            "grant_type": "client_credentials",
            "client_id": self._client_id,
            "client_secret": self._client_secret,
        }
        if self._scopes:
            data["scope"] = " ".join(self._scopes)
        data.update(self._extra_params)
        # RFC 8707 section 2: one ``resource`` parameter per resource, repeated, never
        # joined (RFC 6749 section 3.1 forbids repeating others; this one allows it).
        # With no resource the form is exactly what it was before.
        # ``httpx`` encodes a list value as repeated ``resource=...`` fields, in order.
        form: dict[str, str | list[str]] = {**data}
        if self._resources:
            form["resource"] = list(self._resources)

        self._token_requested = True
        # ``httpx`` does not follow redirects by default.  Keep it that way: a 3xx from
        # the token endpoint must fail, not re-POST the client secret elsewhere.
        async with httpx.AsyncClient(follow_redirects=False) as client:
            resp = await client.post(self._token_endpoint, data=form)
            resp.raise_for_status()
            body: dict[str, Any] = resp.json()

        token: str = body["access_token"]
        expires_in: int | None = body.get("expires_in")
        await self._storage.set_token(token, expires_in)
        return token

    # ------------------------------------------------------------------
    # httpx.AsyncAuth interface
    # ------------------------------------------------------------------

    async def async_auth_flow(self, request: Any) -> AsyncGenerator[Any, Any]:
        """Attach a Bearer token; on ``401`` invalidate and retry once."""
        token = await self.get_token()
        request.headers["Authorization"] = f"Bearer {token}"
        response = yield request
        # On 401, flush the cache and retry once with a fresh token.
        if response is not None and response.status_code == 401:
            await self._storage.set_token("", expires_in=0)
            # The retried token is requested with the same ``resource`` indicators.
            token = await self._fetch_token()
            request.headers["Authorization"] = f"Bearer {token}"
            yield request
