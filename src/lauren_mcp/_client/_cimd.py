"""Client ID Metadata Documents (CIMD, SEP-991) for MCP ``2026-07-28`` clients.

A CIMD ``client_id`` is an ``https`` URL the client controls; fetching it yields a JSON
document that must name itself.  That replaces dynamic client registration (DCR), which
is deprecated in ``2026-07-28`` and deliberately not implemented in this package: the
identifier is stable across authorization servers, verifiable by fetch and revocable by
editing the document.

:func:`fetch_client_metadata` fetches and validates such a document.  The fetcher is
meant for a *client* looking up its **own** document (a URL from its own configuration).
Do not point it at a client-supplied URL on an authorization server without adding
SSRF protection (private-address filtering) first: it will connect to whatever the
``https`` URL resolves to.

Every rule below exists because the URL is the only proof of identity:

* ``https`` only (``http`` only for a loopback host), no fragment, no user information,
  a path, no dot segments: plaintext would let a network attacker swap the document;
* redirects must stay on the original origin and are limited to two hops, so an
  ``https`` id cannot be bounced to ``http`` or to another host;
* the body is capped at 64 KiB and the fetch has a timeout (no unbounded read);
* the document's ``client_id`` must equal the URL it was fetched from, or one site
  could claim another's identity;
* ``redirect_uris`` must be present and ``https``/loopback, and a public client must not
  document a shared secret (``client_secret_*`` methods and ``client_secret`` are
  rejected).
"""

from __future__ import annotations

import ipaddress
import json
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlsplit

from lauren_mcp._resource import canonicalize_resource

try:
    import httpx

    _HTTPX_AVAILABLE = True
except ImportError:  # pragma: no cover
    _HTTPX_AVAILABLE = False

__all__ = [
    "CimdDocument",
    "CimdError",
    "clear_client_metadata_cache",
    "fetch_client_metadata",
    "resolve_client_id",
]

_MAX_BODY_BYTES = 64 * 1024
_MAX_REDIRECTS = 2
_CACHE_MAX_ENTRIES = 128
_REDIRECT_STATUSES = {301, 302, 303, 307, 308}
_REQUEST_HEADERS = {"Accept": "application/json", "Accept-Encoding": "identity"}
_FORBIDDEN_SECRET_FIELDS = ("client_secret", "client_secret_expires_at")


class CimdError(Exception):
    """A Client ID Metadata Document could not be fetched or failed validation."""


@dataclass(frozen=True)
class CimdDocument:
    """A validated Client ID Metadata Document."""

    client_id: str
    redirect_uris: tuple[str, ...]
    token_endpoint_auth_method: str = "none"
    client_name: str | None = None
    #: The full parsed document, for fields this class does not model.
    raw: Mapping[str, Any] = field(default_factory=dict, compare=False, hash=False, repr=False)


_cache: dict[str, tuple[float, CimdDocument]] = {}


def clear_client_metadata_cache() -> None:
    """Forget every cached document (mainly for tests)."""
    _cache.clear()


def _is_loopback(host: str | None) -> bool:
    if not host:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _origin(url: str) -> tuple[str, str, int | None]:
    parts = urlsplit(url)
    return (parts.scheme, (parts.hostname or "").lower(), parts.port)


def _check_secure_url(url: str, *, what: str) -> None:
    """``https``, or ``http`` on loopback; no fragment, no user information."""
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 - validates the port
    except ValueError as exc:
        raise CimdError(f"{what} is not a valid URL") from exc
    if "#" in url:
        raise CimdError(f"{what} must not contain a fragment")
    if parts.username is not None or parts.password is not None:
        raise CimdError(f"{what} must not contain user information")
    if not parts.hostname:
        raise CimdError(f"{what} must be absolute")
    if parts.scheme == "https":
        return
    if parts.scheme == "http" and _is_loopback(parts.hostname):
        return
    raise CimdError(f"{what} must use https (http is allowed only for a loopback host)")


def _validate_client_id_url(url: str) -> str:
    _check_secure_url(url, what="client_id URL")
    parts = urlsplit(url)
    if not parts.path:
        raise CimdError("client_id URL must contain a path")
    if any(seg in (".", "..") for seg in parts.path.split("/")):
        raise CimdError("client_id URL must not contain dot segments")
    try:
        return canonicalize_resource(url)
    except ValueError as exc:
        raise CimdError(f"client_id URL is not acceptable: {exc}") from exc


async def _fetch_body(url: str, timeout: float) -> bytes:
    if not _HTTPX_AVAILABLE:
        raise ImportError(
            "Install lauren-mcp[http] to use fetch_client_metadata: pip install 'lauren-mcp[http]'"
        )
    origin = _origin(url)
    current = url
    try:
        async with httpx.AsyncClient(follow_redirects=False, timeout=timeout) as client:
            for hop in range(_MAX_REDIRECTS + 1):
                async with client.stream(
                    "GET",
                    current,
                    headers={"Accept": "application/json", "Accept-Encoding": "identity"},
                ) as resp:
                    if resp.status_code in _REDIRECT_STATUSES:
                        location = resp.headers.get("location")
                        if not location:
                            raise CimdError("redirect without a Location header")
                        if hop >= _MAX_REDIRECTS:
                            raise CimdError(f"more than {_MAX_REDIRECTS} redirects")
                        current = urljoin(current, location)
                        _check_secure_url(current, what="redirect target")
                        if _origin(current) != origin:
                            raise CimdError("redirect leaves the origin of the client_id URL")
                        continue
                    if resp.status_code != 200:
                        raise CimdError(f"metadata document fetch returned HTTP {resp.status_code}")
                    media = resp.headers.get("content-type", "").split(";")[0].strip().lower()
                    if media != "application/json" and not media.endswith("+json"):
                        raise CimdError("metadata document is not served as application/json")
                    declared = resp.headers.get("content-length", "")
                    if declared.isdigit() and int(declared) > _MAX_BODY_BYTES:
                        raise CimdError("metadata document exceeds 64 KiB")
                    body = bytearray()
                    async for chunk in resp.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > _MAX_BODY_BYTES:
                            raise CimdError("metadata document exceeds 64 KiB")
                    return bytes(body)
    except httpx.HTTPError as exc:
        raise CimdError(f"metadata document fetch failed ({type(exc).__name__})") from exc
    raise CimdError("metadata document fetch did not complete")  # pragma: no cover


def _parse_document(raw: bytes, client_id_url: str, canonical_url: str) -> CimdDocument:
    try:
        doc = json.loads(raw)
    except ValueError as exc:
        raise CimdError("metadata document is not valid JSON") from exc
    if not isinstance(doc, dict):
        raise CimdError("metadata document must be a JSON object")

    declared = doc.get("client_id")
    try:
        same = isinstance(declared, str) and canonicalize_resource(declared) == canonical_url
    except ValueError:
        same = False
    if not same:
        raise CimdError("document client_id does not match the URL it was fetched from")

    for key in _FORBIDDEN_SECRET_FIELDS:
        if key in doc:
            raise CimdError(f"metadata document must not contain {key!r}")

    uris = doc.get("redirect_uris")
    if not isinstance(uris, list) or not uris or not all(isinstance(u, str) for u in uris):
        raise CimdError("redirect_uris must be a non-empty list of strings")
    for uri in uris:
        _check_secure_url(uri, what="redirect_uri")

    method = doc.get("token_endpoint_auth_method", "none")
    if not isinstance(method, str):
        raise CimdError("token_endpoint_auth_method must be a string")
    if method.startswith("client_secret_"):
        raise CimdError(
            "token_endpoint_auth_method must not be a client_secret_* method: "
            "a public document cannot hold a shared secret"
        )

    name = doc.get("client_name")
    return CimdDocument(
        client_id=client_id_url,
        redirect_uris=tuple(uris),
        token_endpoint_auth_method=method,
        client_name=name if isinstance(name, str) else None,
        raw=doc,
    )


async def fetch_client_metadata(
    client_id_url: str, *, timeout: float = 5.0, ttl: float = 300.0
) -> CimdDocument:
    """Fetch and validate the Client ID Metadata Document at *client_id_url*.

    Parameters
    ----------
    client_id_url:
        The client's ``client_id``: an ``https`` URL (``http`` only on loopback) with a
        path, no fragment, no query.
    timeout:
        Seconds for each HTTP request.
    ttl:
        Seconds a successfully validated document is cached in-process; ``0`` disables
        the cache.  Failures are never cached.

    Raises
    ------
    CimdError
        On any fetch or validation failure (see the module docstring for the rules).
    ImportError
        If ``httpx`` (the ``[http]`` extra) is not installed.
    """
    canonical = _validate_client_id_url(client_id_url)
    now = time.monotonic()
    cached = _cache.get(canonical)
    if cached is not None and cached[0] > now:
        return cached[1]
    raw = await _fetch_body(client_id_url, timeout)
    doc = _parse_document(raw, client_id_url, canonical)
    if ttl > 0:
        if len(_cache) >= _CACHE_MAX_ENTRIES:
            for key in [k for k, (exp, _) in _cache.items() if exp <= now]:
                del _cache[key]
            if len(_cache) >= _CACHE_MAX_ENTRIES:
                del _cache[min(_cache, key=lambda k: _cache[k][0])]
        _cache[canonical] = (time.monotonic() + ttl, doc)
    return doc


async def resolve_client_id(
    *, client_id_url: str | None = None, static_client_id: str | None = None
) -> str:
    """Pick the client identity: a validated CIMD URL first, else the static id.

    The resolution order is CIMD, then static configuration.  A CIMD URL that fails
    validation raises :class:`CimdError`; it is never silently downgraded to the static
    id, because that would hide a broken or hijacked document.
    """
    if client_id_url is not None:
        return (await fetch_client_metadata(client_id_url)).client_id
    if static_client_id:
        return static_client_id
    raise ValueError("provide client_id_url (CIMD) or static_client_id")
