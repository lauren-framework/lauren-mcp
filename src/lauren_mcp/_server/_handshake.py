"""MCP initialize handshake helpers — version negotiation and result building.

Legacy era only.  The ``2026-07-28`` revision removed ``initialize`` (a modern peer
states its revision, identity and capabilities in each request's ``_meta`` and learns
the server's through ``server/discover``), so a modern request never calls into here.
"""

from __future__ import annotations

from collections.abc import Collection

from lauren_mcp._mcp_version import LEGACY_LATEST, SUPPORTED
from lauren_mcp._types import (
    Implementation,
    InitializeParams,
    InitializeResult,
    ServerCapabilities,
)


def negotiate_version(client_version: str, supported: Collection[str] = SUPPORTED) -> str:
    """Return the best mutually-supported protocol version.

    If the client's requested version is in the server's supported set,
    that version is used as-is.  If the client requests a version the
    server does not recognise (e.g. a newer draft), the server falls back
    to :data:`~lauren_mcp._mcp_version.LEGACY_LATEST` — the newest *legacy*
    revision.  It never guesses a modern revision for a peer it cannot
    classify: this function only serves the ``initialize`` handshake, which the
    modern era removed.

    *supported* narrows the served set (``for_root(protocol_eras=...)``).
    """
    if client_version in supported:
        return client_version
    return LEGACY_LATEST


def build_initialize_result(
    params: InitializeParams,
    server_info: Implementation,
    capabilities: ServerCapabilities,
    supported: Collection[str] = SUPPORTED,
) -> InitializeResult:
    """Build a fully-populated :class:`InitializeResult` for the given params.

    Negotiates the protocol version, then composes the result that the
    server sends back to the client as the response to ``initialize``.
    """
    version = negotiate_version(params.protocolVersion, supported)
    return InitializeResult(
        protocolVersion=version,
        capabilities=capabilities,
        serverInfo=server_info,
    )
