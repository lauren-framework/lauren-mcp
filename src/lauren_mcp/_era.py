"""Protocol era classification for dual-era negotiation.

Era is coarser than revision: ``2026-07-28`` replaces the handshake, session
model and result shape instead of extending them.  Era is always derived *per
request* (never process-global), so two peers on one process cannot see each
other's dialect.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from enum import StrEnum
from typing import Any

from lauren_mcp._mcp_version import MODERN_REVISIONS, SUPPORTED

META_REVISION_KEY = "io.modelcontextprotocol/protocolVersion"

#: Methods removed from the modern era; a modern peer gets ``-32601`` for them.
#: ``initialize`` is among them: the handshake is replaced by per-request ``_meta``
#: and ``server/discover``, so answering it would recreate the session it removed.
MODERN_REMOVED_METHODS = frozenset({"ping", "logging/setLevel", "initialize"})


class ProtocolEra(StrEnum):
    """Wire dialect of one request."""

    LEGACY = "legacy"
    MODERN = "modern"


def era_for_revision(revision: str | None) -> ProtocolEra:
    """Classify *revision*; unknown or absent revisions are legacy."""
    if revision and revision in MODERN_REVISIONS:
        return ProtocolEra.MODERN
    return ProtocolEra.LEGACY


def revision_from_meta(params: Mapping[str, Any] | None) -> str | None:
    """Return the revision named in the request ``_meta`` envelope, if any."""
    if not params:
        return None
    meta = params.get("_meta")
    if not isinstance(meta, Mapping):
        return None
    revision = meta.get(META_REVISION_KEY)
    return revision if isinstance(revision, str) else None


def era_from_meta(params: Mapping[str, Any] | None) -> ProtocolEra:
    """Read the era from a request's per-request ``_meta`` envelope."""
    return era_for_revision(revision_from_meta(params))


def era_from_header(value: str | None) -> ProtocolEra:
    """Read the era from the ``Mcp-Protocol-Version`` header."""
    return era_for_revision(value)


def resolve_era(
    params: Mapping[str, Any] | None = None,
    header: str | None = None,
    *,
    served: Collection[str] = SUPPORTED,
) -> ProtocolEra:
    """Resolve a request's era: ``_meta`` first, then the header.

    A modern revision that is not in *served* is classified legacy, so a
    server narrowed to legacy revisions behaves exactly as before.
    """
    for revision in (revision_from_meta(params), header):
        if revision and era_for_revision(revision) is ProtocolEra.MODERN:
            return ProtocolEra.MODERN if revision in served else ProtocolEra.LEGACY
    return ProtocolEra.LEGACY
