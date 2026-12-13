"""Parse the per-request ``_meta`` envelope of the modern (``2026-07-28``) era.

The removed ``initialize`` handshake carried the peer's protocol version, identity
and capabilities once per session.  The modern era moves them into the ``_meta``
object of *every* request, under ``io.modelcontextprotocol/*`` keys.  The
dispatcher parses that envelope exactly once, before any handler runs, and exposes
the immutable result through :func:`current_request_meta`.

Only keys in the ``io.modelcontextprotocol/`` namespace are validated.  A request
without any of them (every legacy request, including one that only carries a
``progressToken``) yields :data:`EMPTY_META` and is never rejected.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from lauren_mcp._era import META_REVISION_KEY, ProtocolEra, era_for_revision
from lauren_mcp._types import ClientCapabilities, Implementation

META_PROTOCOL_VERSION = META_REVISION_KEY
META_CLIENT_INFO = "io.modelcontextprotocol/clientInfo"
META_CLIENT_CAPABILITIES = "io.modelcontextprotocol/clientCapabilities"
META_LOG_LEVEL = "io.modelcontextprotocol/logLevel"

META_NAMESPACE = "io.modelcontextprotocol/"


class RequestMetaError(ValueError):
    """The ``io.modelcontextprotocol/*`` envelope was present but malformed.

    The message names the offending field and never echoes the received value, so a
    peer cannot inflate our error frames.
    """


@dataclass(frozen=True, slots=True)
class RequestMeta:
    """What the removed handshake used to carry, per request."""

    protocol_version: str | None = None
    client_info: Implementation | None = None
    client_capabilities: ClientCapabilities | None = None
    log_level: str | None = None
    raw: Mapping[str, Any] = field(default_factory=dict)

    @property
    def era(self) -> ProtocolEra:
        """Era implied by the envelope's own protocol version alone."""
        return era_for_revision(self.protocol_version)

    @property
    def has_modern_keys(self) -> bool:
        """True when any ``io.modelcontextprotocol/*`` key was supplied."""
        return any(k.startswith(META_NAMESPACE) for k in self.raw)


EMPTY_META = RequestMeta()

_current_meta: ContextVar[RequestMeta] = ContextVar("lauren_mcp_request_meta", default=EMPTY_META)


def current_request_meta() -> RequestMeta:
    """The envelope of the request being handled (``EMPTY_META`` outside one)."""
    return _current_meta.get()


def parse_client_capabilities(raw: Any) -> ClientCapabilities | None:
    """Build :class:`ClientCapabilities` from a wire ``capabilities`` map.

    Shared by the modern per-request envelope and every legacy ``initialize`` path,
    so both spellings of task support (``tasks`` and ``extensions``) are read
    identically no matter which transport carried them.  ``None`` for a non-map.
    """
    if not isinstance(raw, Mapping):
        return None
    return ClientCapabilities(
        roots=raw.get("roots"),
        sampling=raw.get("sampling"),
        elicitation=raw.get("elicitation"),
        experimental=raw.get("experimental"),
        tasks=raw.get("tasks"),
        extensions=raw.get("extensions"),
    )


def declares_modern_envelope(params: Mapping[str, Any] | None) -> bool:
    """True when ``params["_meta"]`` carries any ``io.modelcontextprotocol/*`` key.

    Such a peer is speaking the modern envelope even if the values are malformed or
    name a revision we do not serve; transports use this to answer it sessionlessly
    (with a precise error) instead of demanding a session it can never have.
    """
    if not isinstance(params, Mapping):
        return False
    raw = params.get("_meta")
    return isinstance(raw, Mapping) and any(
        isinstance(k, str) and k.startswith(META_NAMESPACE) for k in raw
    )


def parse_request_meta(params: Mapping[str, Any] | None) -> RequestMeta:
    """Parse ``params["_meta"]``; absent or non-modern ``_meta`` is not an error."""
    if not isinstance(params, Mapping):
        return EMPTY_META
    raw = params.get("_meta")
    if not isinstance(raw, Mapping):
        # Absent, or not an object: legacy requests are left exactly as before.
        return EMPTY_META
    if not any(isinstance(k, str) and k.startswith(META_NAMESPACE) for k in raw):
        return RequestMeta(raw=dict(raw))

    version = raw.get(META_PROTOCOL_VERSION)
    if version is not None and not isinstance(version, str):
        raise RequestMetaError("protocolVersion must be a string")

    client_info: Implementation | None = None
    if META_CLIENT_INFO in raw:
        info = raw[META_CLIENT_INFO]
        if (
            not isinstance(info, Mapping)
            or not isinstance(info.get("name"), str)
            or not isinstance(info.get("version"), str)
        ):
            raise RequestMetaError("clientInfo must be an object with string name and version")
        description = info.get("description")
        website_url = info.get("websiteUrl")
        client_info = Implementation(
            name=info["name"],
            version=info["version"],
            description=description if isinstance(description, str) else None,
            websiteUrl=website_url if isinstance(website_url, str) else None,
        )

    client_caps: ClientCapabilities | None = None
    if META_CLIENT_CAPABILITIES in raw:
        caps = raw[META_CLIENT_CAPABILITIES]
        client_caps = parse_client_capabilities(caps)
        if client_caps is None:
            raise RequestMetaError("clientCapabilities must be an object")

    log_level = raw.get(META_LOG_LEVEL)
    if log_level is not None and not isinstance(log_level, str):
        raise RequestMetaError("logLevel must be a string")

    return RequestMeta(
        protocol_version=version,
        client_info=client_info,
        client_capabilities=client_caps,
        log_level=log_level,
        raw=dict(raw),
    )
