"""MCP protocol version constants."""

from __future__ import annotations

#: Newest revision advertised as the library's default.
#:
#: The modern era is fully served: ``server/discover``, the ``resultType`` result
#: envelope (including ``ttlMs``/``cacheScope`` on the cacheable list methods and
#: ``resources/read``), ``subscriptions/listen``, sessionless transport and MRTR
#: are all implemented.  ``LATEST`` is the revision a *legacy* peer is offered
#: during ``initialize`` negotiation and the revision a client asks for when it
#: does not specify an era; a modern peer never negotiates, it states its
#: revision in each request's ``_meta``.
LATEST = "2026-07-28"
STABLE = "2024-11-05"
#: The one modern-era revision this library classifies and can serve.
MODERN = "2026-07-28"
#: Revisions whose wire dialect is the modern (sessionless, per-request
#: ``_meta``) era.  Separate from ``SUPPORTED`` so "known to be modern" and
#: "served" cannot collapse into a tautology.
MODERN_REVISIONS = frozenset({MODERN})
SUPPORTED = frozenset({"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", MODERN})
#: The newest modern revision. Alias of :data:`MODERN` under the name the discover
#: work uses, so "the newest modern revision" reads the same everywhere.
MODERN_LATEST = MODERN
LEGACY_REVISIONS = SUPPORTED - MODERN_REVISIONS
#: The newest *legacy* revision.  A legacy client pins this, because ``LATEST`` is now
#: modern and a legacy ``initialize`` handshake must not claim a modern dialect.
LEGACY_LATEST = "2025-11-25"
