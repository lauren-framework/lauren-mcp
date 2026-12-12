"""MCP protocol version constants."""

from __future__ import annotations

#: Newest revision advertised as the library's default.  Deliberately held at
#: the newest *legacy* revision: the modern era (``2026-07-28``) is only
#: partially implemented (no ``server/discover``, ``resultType`` or
#: ``subscriptions/listen`` yet), so claiming it as ``LATEST`` would overclaim
#: and would change what the client requests by default.
LATEST = "2025-11-25"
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
