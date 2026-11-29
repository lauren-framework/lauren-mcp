"""DNS-rebinding protection for HTTP MCP transports.

Provides :class:`TransportSecuritySettings` and :class:`McpTransportSecurityGuard`
which enforce ``Host``, ``Origin``, and ``Content-Type`` validation on every HTTP
request to MCP server endpoints.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Literal

from lauren.types import ExecutionContext

_logger = logging.getLogger(__name__)

_LOOPBACK = ("localhost", "127.0.0.1", "::1")


@dataclass(frozen=True)
class TransportSecuritySettings:
    """Host/Origin validation settings for HTTP MCP transports.

    Parameters
    ----------
    enable_dns_rebinding_protection:
        Master switch.  When ``False`` the guard is a no-op.
    allowed_hosts:
        Accepted ``Host`` header values.  Each entry may be an exact host
        (``"example.com"``) or a host with a wildcard port
        (``"example.com:*"``).  ``"localhost"`` and ``"127.0.0.1"`` are
        always implicitly allowed when the list is empty.
    allowed_origins:
        Accepted ``Origin`` header values (checked on every HTTP method and on
        the WebSocket handshake).  When the list is **non-empty** it is
        authoritative: only listed origins pass.  When empty, an ``Origin``
        passes if its host matches ``allowed_hosts`` (or loopback when that
        is empty too).  Requests with no ``Origin`` header always pass.
    """

    enable_dns_rebinding_protection: bool = True
    allowed_hosts: list[str] = field(default_factory=list)
    allowed_origins: list[str] = field(default_factory=list)

    def is_host_allowed(self, host: str) -> bool:
        """Check if Host header is in allowed_hosts (supports 'host:*' wildcard port)."""
        return _host_allowed(host, self.allowed_hosts)

    def is_origin_allowed(self, origin: str | None) -> bool:
        """Check if Origin is in allowed_origins or is None (same-origin)."""
        if origin is None:
            return True
        return _origin_allowed(origin, self)


def _split_host(host: str) -> str:
    """Return *host* without its port, understanding bracketed IPv6."""
    host = host.strip()
    if host.startswith("["):
        end = host.find("]")
        return host[1:end] if end != -1 else host
    if host.count(":") > 1:  # bare IPv6 literal, no port
        return host
    return host.split(":")[0]


def _host_allowed(host: str, allowed: list[str]) -> bool:
    """Return True when *host* is in the allowed set.

    Wildcard-port notation: ``"example.com:*"`` matches any port on that
    host.  An empty *allowed* list allows only localhost variants.
    """
    if not allowed:
        return _split_host(host) in _LOOPBACK
    for entry in allowed:
        if entry.endswith(":*"):
            if _split_host(host) == entry[:-2]:
                return True
        elif host == entry:
            return True
    return False


def _origin_allowed(origin: str, settings: TransportSecuritySettings) -> bool:
    """Return True when the *origin* is explicitly allowed or matches a host."""
    if settings.allowed_origins:
        # An explicit origin list is authoritative: no host-based fallback.
        return origin in settings.allowed_origins
    # Strip scheme from origin for host comparison
    bare = origin.removeprefix("https://").removeprefix("http://")
    return _host_allowed(bare, settings.allowed_hosts)


def _is_json_media_type(content_type: str) -> bool:
    """Return True when *content_type* is exactly ``application/json``."""
    return content_type.split(";", 1)[0].strip().lower() == "application/json"


class McpTransportSecurityGuard:
    """Lauren guard that validates Host/Origin/Content-Type on MCP endpoints.

    Works for HTTP controllers and, by duck-typing on ``ctx.request``, for the
    WebSocket handshake (where no ``Content-Type`` check applies).
    """

    def __init__(self) -> None:
        self._settings: TransportSecuritySettings | None = None
        self._mode: str = "enforce"
        self._require_origin: bool = False

    def configure(
        self,
        settings: TransportSecuritySettings,
        *,
        mode: Literal["enforce", "warn"] = "enforce",
        require_origin: bool = False,
    ) -> None:
        self._settings = settings
        self._mode = mode
        self._require_origin = require_origin

    def _deny(self, reason: str, value: Any) -> bool:
        if self._mode == "warn":
            _logger.warning("MCP transport security (warn mode) would reject %s=%r", reason, value)
            return True
        _logger.debug("MCP transport security rejected %s=%r", reason, value)
        return False

    async def can_activate(self, ctx: ExecutionContext) -> bool:
        if self._settings is None or not self._settings.enable_dns_rebinding_protection:
            return True

        request = ctx.request

        # --- Host validation (all methods) ---
        # A request with no Host header cannot come from a browser (which
        # always sends one), so it is not a DNS-rebinding vector; it is
        # accepted to keep HTTP/1.0 and in-process test clients working.
        host: str = request.headers.get("host") or ""
        if host and not _host_allowed(host, self._settings.allowed_hosts):
            return self._deny("Host", host)

        # --- Origin validation (all methods; absent Origin is non-browser) ---
        origin: str | None = request.headers.get("origin")
        if origin is None:
            if self._require_origin:
                return self._deny("Origin", None)
        elif not _origin_allowed(origin, self._settings):
            return self._deny("Origin", origin)

        # --- Content-Type validation (POST only) ---
        method: str = (getattr(request, "method", None) or "GET").upper()
        if method == "POST":
            ct: str = request.headers.get("content-type") or ""
            if not _is_json_media_type(ct):
                return self._deny("Content-Type", ct)

        return True
