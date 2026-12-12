"""``server/discover``: the modern-era replacement for the ``initialize`` handshake.

A modern peer sends no ``initialize``; it asks ``server/discover`` for what the
handshake used to return.  The result describes the same server, with the same
values, as ``initialize`` (one capability builder serves both).  The result field
names mirror ``InitializeResult``; ``supportedVersions`` is the list of served
revisions, modern first.
"""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

from lauren_mcp._mcp_version import MODERN_REVISIONS
from lauren_mcp._types import Implementation, ServerCapabilities

SERVER_DISCOVER = "server/discover"


def capabilities_to_dict(
    capabilities: ServerCapabilities, *, completions: bool = False
) -> dict[str, Any]:
    """Wire form of *capabilities*; shared by ``initialize`` and ``server/discover``."""
    out: dict[str, Any] = {}
    for name in (
        "tools",
        "resources",
        "prompts",
        "logging",
        "experimental",
        "tasks",
        "extensions",
    ):
        value = getattr(capabilities, name)
        if value is not None:
            out[name] = value
    # ``completions`` is not a field on ServerCapabilities; it is derived.
    if completions:
        out["completions"] = {}
    return out


def ordered_revisions(served: Collection[str]) -> list[str]:
    """Served revisions, newest modern first, then legacy newest to oldest."""
    modern = sorted((r for r in served if r in MODERN_REVISIONS), reverse=True)
    legacy = sorted((r for r in served if r not in MODERN_REVISIONS), reverse=True)
    return [*modern, *legacy]


def build_discover_result(
    *,
    server_info: Implementation,
    capabilities: ServerCapabilities,
    instructions: str | None,
    served_revisions: Collection[str],
    completions: bool = False,
    listen: bool = False,
    cache_ttl_ms: int = 0,
) -> dict[str, Any]:
    """Build the ``server/discover`` result.

    *listen* advertises ``subscriptions/listen`` (``capabilities.subscriptions.listen``).
    It is a discover-only key: the legacy ``initialize`` result never carries it.
    """
    caps = capabilities_to_dict(capabilities, completions=completions)
    if listen:
        caps["subscriptions"] = {"listen": True}
    result: dict[str, Any] = {
        # `DiscoverResult extends CacheableResult`; `ttlMs: 0` is the schema's "do not
        # cache" hint, and the served list only changes on redeploy.
        "ttlMs": cache_ttl_ms,
        "cacheScope": "public",
        "supportedVersions": ordered_revisions(served_revisions),
        "capabilities": caps,
        # The spec places server identity in `_meta`, not as a result field:
        # `_meta['io.modelcontextprotocol/serverInfo']`.
        "_meta": {
            "io.modelcontextprotocol/serverInfo": {
                "name": server_info.name,
                "version": server_info.version,
            }
        },
    }
    if instructions is not None:
        result["instructions"] = instructions
    return result
