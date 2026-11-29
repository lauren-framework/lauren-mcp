"""Canonical form of an OAuth resource indicator (RFC 8707).

Both ends of audience binding must compare the *same* string: the client names the
resource when it asks for a token and the server checks that the token names it.
This module is the single place that decides what "the same" means, so the client
(``_client/_oauth.py``, ``_client/_cimd.py``) and the server (``_server/_auth.py``)
cannot drift apart.  It is stdlib-only.
"""

from __future__ import annotations

from urllib.parse import urlsplit

__all__ = ["canonicalize_resource"]

_DEFAULT_PORTS = {"http": 80, "https": 443}


def canonicalize_resource(uri: str) -> str:
    """Return the canonical form of the resource URI *uri*.

    The canonical form is what an RFC 8707 ``resource`` parameter carries and what an
    ``aud`` claim is compared against.  The rules are deliberately strict, because a
    lenient comparison is an audience-confusion bug:

    * the URI must be absolute, ASCII-only (an internationalised host must be
      supplied as punycode), with an ``http`` or ``https`` scheme and a host;
    * a fragment (RFC 8707 section 2), a query, user information, whitespace and
      backslashes are rejected;
    * the scheme and host are lower-cased and the scheme's default port is dropped;
    * an empty path becomes ``/``.  Any other path is compared exactly: a trailing
      slash is significant, and there is no prefix matching.

    Raises
    ------
    ValueError
        If *uri* is not an acceptable resource identifier.  The message never echoes
        more than the reason, so it is safe to log.
    """
    if not isinstance(uri, str) or not uri:
        raise ValueError("resource must be a non-empty string")
    if not uri.isascii() or any(c.isspace() or ord(c) < 0x20 or c == "\\" for c in uri):
        raise ValueError(
            "resource must be ASCII with no whitespace, control characters or backslashes"
        )
    if "#" in uri:
        raise ValueError("resource must not contain a fragment (RFC 8707 section 2)")
    if "?" in uri:
        raise ValueError("resource must not contain a query")
    try:
        parts = urlsplit(uri)
        port = parts.port
    except ValueError as exc:
        raise ValueError("resource is not a valid absolute URI") from exc
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS:
        raise ValueError("resource must be an absolute http(s) URI")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ValueError("resource must not contain user information")
    host = parts.hostname
    if not host:
        raise ValueError("resource must have a host")
    if port == 0:
        raise ValueError("resource port is invalid")
    host = host.lower()
    if ":" in host:  # IPv6 literal: urlsplit strips the brackets
        host = f"[{host}]"
    netloc = host if port in (None, _DEFAULT_PORTS[scheme]) else f"{host}:{port}"
    return f"{scheme}://{netloc}{parts.path or '/'}"
