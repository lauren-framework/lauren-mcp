"""Lifecycle metadata for every MCP feature lauren-mcp implements.

``2026-07-28`` deprecates a set of legacy mechanisms but removes none of them: the
spec promises at least a 12-month window, and every one of these features is still
shipped, tested and spec-valid today. This module is the single place that says
which feature is in which state, when it was deprecated and what replaces it, so a
user does not learn about a deprecation from a blog post (E-30, E-41, E-42).

Nothing here removes behaviour. It describes it.
"""

from __future__ import annotations

import enum
import os
import threading
import warnings
from dataclasses import dataclass

__all__ = [
    "DEPRECATION_REVISION",
    "EarliestRemoval",
    "FEATURES",
    "FeatureRecord",
    "LifecycleStatus",
    "MIN_WINDOW_MONTHS",
    "McpFeatureLifecycleWarning",
    "deprecated_features",
    "warn_feature",
]

#: The revision that deprecated the legacy set.
DEPRECATION_REVISION = "2026-07-28"
#: The spec's minimum deprecation window before a removal may ship.
MIN_WINDOW_MONTHS = 12
#: ``2026-07-28`` + 12 months. No record here schedules a removal, so this is a
#: policy floor, not a date anyone may rely on.
EarliestRemoval = "2027-07-28"

#: ``"0"``/``"off"``/``"false"``/``"no"`` disables the runtime warnings.
_ENV = "LAUREN_MCP_LIFECYCLE_WARNINGS"


class LifecycleStatus(enum.Enum):
    """Where a feature stands relative to the ``2026-07-28`` deprecation."""

    ACTIVE = "active"
    DEPRECATED = "deprecated"
    REMOVED = "removed"


@dataclass(frozen=True, slots=True)
class FeatureRecord:
    """One MCP feature, its lifecycle state, and what replaces it."""

    key: str
    title: str
    status: LifecycleStatus
    spec_revision: str
    deprecated_in: str | None = None
    removed_in: str | None = None
    replacement: str | None = None
    #: Evidence ids (``E-…``) and spec paths that justify the row.
    see: tuple[str, ...] = ()
    #: ``path:line`` anchors in this repository, so a reader can check the claim.
    code: tuple[str, ...] = ()

    @property
    def is_deprecated(self) -> bool:
        """True only for :attr:`LifecycleStatus.DEPRECATED`."""
        return self.status is LifecycleStatus.DEPRECATED


def _dep(
    key: str,
    title: str,
    replacement: str,
    see: tuple[str, ...],
    code: tuple[str, ...],
) -> FeatureRecord:
    """Build a deprecated record; cannot omit the revision that deprecated it."""
    return FeatureRecord(
        key=key,
        title=title,
        status=LifecycleStatus.DEPRECATED,
        spec_revision=DEPRECATION_REVISION,
        deprecated_in=DEPRECATION_REVISION,
        removed_in=None,
        replacement=replacement,
        see=see,
        code=code,
    )


def _act(
    key: str,
    title: str,
    code: tuple[str, ...],
    replacement: str | None = None,
    see: tuple[str, ...] = (),
) -> FeatureRecord:
    """Build an active record; cannot claim a deprecation revision."""
    return FeatureRecord(
        key=key,
        title=title,
        status=LifecycleStatus.ACTIVE,
        spec_revision=DEPRECATION_REVISION,
        replacement=replacement,
        see=see,
        code=code,
    )


FEATURES: dict[str, FeatureRecord] = {
    record.key: record
    for record in (
        _dep(
            "logging.setLevel",
            "logging/setLevel + notifications/message",
            "per-request _meta.logLevel",
            ("E-22", "E-24"),
            (
                "src/lauren_mcp/server/_module.py",
                "src/lauren_mcp/_server/_context.py",
            ),
        ),
        _dep(
            "roots",
            "roots/list + notifications/roots/list_changed",
            "client-provided cwd hints",
            ("E-24", "E-26"),
            ("src/lauren_mcp/_client/_stdio.py", "src/lauren_mcp/_client/_base_remote.py"),
        ),
        _dep(
            "sampling",
            "sampling/createMessage",
            "MRTR (input_required + requestState)",
            ("E-26",),
            ("src/lauren_mcp/_server/_context.py",),
        ),
        _dep(
            "elicitation",
            "elicitation/create",
            "MRTR (input_required + requestState)",
            ("E-26",),
            ("src/lauren_mcp/_server/_context.py",),
        ),
        _dep(
            "transport.http_sse",
            "HTTP+SSE transport (GET stream + POST endpoint)",
            "Streamable HTTP",
            ("E-20", "E-28"),
            ("src/lauren_mcp/_server/_sse.py",),
        ),
        _dep(
            "transport.sse_resumption",
            "Last-Event-ID resumability",
            "none — resumability is not in Streamable HTTP",
            ("E-23", "E-28"),
            ("src/lauren_mcp/_server/_streamable.py",),
        ),
        # --- active, so the table is the whole picture, not only the debt ---
        _act("tools", "tools/list + tools/call", ("src/lauren_mcp/server/_module.py",)),
        _act(
            "resources",
            "resources/*",
            ("src/lauren_mcp/server/_module.py",),
            "subscriptions/listen for the notification half (E-23)",
            ("E-23",),
        ),
        _act("prompts", "prompts/*", ("src/lauren_mcp/server/_module.py",)),
        _act("completion", "completion/complete", ("src/lauren_mcp/_types.py",)),
        _act(
            "transport.streamable_http",
            "Streamable HTTP transport",
            ("src/lauren_mcp/_server/_streamable.py",),
            "sessions removed — see prd-sessionless-http-transport.md",
            ("E-20",),
        ),
    )
}


def deprecated_features() -> tuple[FeatureRecord, ...]:
    """The deprecated records, sorted by key."""
    return tuple(sorted((f for f in FEATURES.values() if f.is_deprecated), key=lambda f: f.key))


class McpFeatureLifecycleWarning(UserWarning):
    """A deprecated MCP feature was registered or used.

    A :class:`UserWarning` subclass on purpose: ``DeprecationWarning`` is hidden
    outside ``__main__``, which would hide it from exactly the audience it is for.
    """


_WARNED: set[str] = set()
_LOCK = threading.Lock()
_OFF_VALUES = frozenset({"0", "off", "false", "no"})


def _warnings_enabled() -> bool:
    return os.environ.get(_ENV, "").strip().lower() not in _OFF_VALUES


def warn_feature(key: str, *, stacklevel: int = 3) -> bool:
    """Warn once per process per feature. Returns ``True`` if a warning was emitted."""
    record = FEATURES.get(key)
    if record is None or not record.is_deprecated or not _warnings_enabled():
        return False
    with _LOCK:
        if key in _WARNED:
            return False
        _WARNED.add(key)
    warnings.warn(
        f"{record.key} ({record.title}) is deprecated as of MCP {record.deprecated_in}; "
        f"replacement: {record.replacement}; lauren-mcp keeps it until at least "
        f"{EarliestRemoval} ({MIN_WINDOW_MONTHS}-month window, E-41). "
        f"See {', '.join(record.see) or 'the linked spec page'}.",
        McpFeatureLifecycleWarning,
        stacklevel=stacklevel,
    )
    return True


def _reset_warnings_for_tests() -> None:
    """Clear the once-per-process set (tests only)."""
    with _LOCK:
        _WARNED.clear()
