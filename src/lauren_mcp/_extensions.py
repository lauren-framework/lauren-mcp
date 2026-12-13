"""Generic MCP extension negotiation.

An extension is a namespaced set of methods a peer may implement. ``2026-07-28``
replaced the handshake with per-request ``_meta``, but extension declarations ride on
both capability objects, so this module is era-agnostic: it declares what *we* offer,
records what the *peer* offered, and answers the two questions dispatch needs —
``is_negotiated`` and ``owner_of``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "ExtensionDeclaration",
    "ExtensionRegistry",
    "TASKS_CAPABILITY",
    "TASKS_CLIENT_CAPABILITY",
    "TASKS_EXTENSION",
]

#: The tasks extension's namespaced id (``2026-07-28`` extension map spelling).
TASKS_EXTENSION = "io.modelcontextprotocol/tasks"

#: What a server offers under ``capabilities.tasks`` (``2025-11-25``): it can list and
#: cancel tasks, and a peer may task-augment ``tools/call``.  A conforming client reads
#: this to decide whether to send ``params.task``.
TASKS_CAPABILITY: dict[str, dict[str, Any]] = {
    "list": {},
    "cancel": {},
    "requests": {"tools": {"call": {}}},
}

#: What a client offers under ``capabilities.tasks`` (``2025-11-25``): it implements
#: ``tasks/list`` and ``tasks/cancel``.  ``requests`` is omitted because this client does
#: not accept task-augmented ``sampling``/``elicitation``; a server that reads
#: ``caps.tasks`` treats an absent ``requests`` as "no restriction"
#: (:meth:`~lauren_mcp.TaskManager.negotiated_for`), which is what lets it task-augment
#: ``tools/call``.
TASKS_CLIENT_CAPABILITY: dict[str, dict[str, Any]] = {
    "list": {},
    "cancel": {},
}


@dataclass(frozen=True, slots=True)
class ExtensionDeclaration:
    """Normalised view of one ``extensions`` map entry.

    Peers are tolerant: the value may be ``{}``, ``{"version": "..."}`` or a bare
    ``true``, so the reader normalises all three instead of rejecting a declaration
    over its spelling.
    """

    id: str
    version: str | None = None

    @classmethod
    def from_map(cls, extension_id: str, payload: Any) -> ExtensionDeclaration:
        """Read one entry, tolerantly."""
        if isinstance(payload, dict):
            version = payload.get("version")
            return cls(extension_id, version if isinstance(version, str) else None)
        if payload is True:
            return cls(extension_id, None)
        return cls(extension_id, None)


@dataclass
class ExtensionRegistry:
    """What we declare, what the peer declared, and who owns each method."""

    _declared: dict[str, ExtensionDeclaration] = field(default_factory=dict)
    _observed: dict[str, ExtensionDeclaration] = field(default_factory=dict)
    _method_owner: dict[str, str] = field(default_factory=dict)

    def declare(self, extension_id: str, *, version: str | None = None) -> None:
        """Offer *extension_id* to peers."""
        self._declared[extension_id] = ExtensionDeclaration(extension_id, version)

    def register_method(self, method: str, extension_id: str, handler: Any = None) -> None:
        """Record that *method* belongs to *extension_id* (the dispatch gate)."""
        self._method_owner[method] = extension_id

    def observe_client(self, extensions: Any) -> None:
        """Record the peer's declarations for the request being dispatched.

        The registry is a process-wide singleton, but a declaration belongs to the
        *request* that carried it: the 2026-07-28 envelope is per-request, so a client
        that declared an extension must not make it routable for the next one that did
        not. Observing therefore *replaces* the peer view rather than accumulating it.
        """
        self._observed = {}
        if not isinstance(extensions, dict):
            return
        for key, payload in extensions.items():
            if isinstance(key, str):
                self._observed[key] = ExtensionDeclaration.from_map(key, payload)

    def is_negotiated(self, extension_id: str) -> bool:
        """True when the peer that sent the current request declared *extension_id*."""
        return extension_id in self._observed

    def as_map(self) -> dict[str, dict[str, Any]] | None:
        """Our declarations in wire shape, or ``None`` when we declare nothing."""
        if not self._declared:
            return None
        return {
            declaration.id: (
                {"version": declaration.version} if declaration.version is not None else {}
            )
            for declaration in self._declared.values()
        }

    def owner_of(self, method: str) -> str | None:
        """The extension that owns *method*, or ``None``."""
        return self._method_owner.get(method)
