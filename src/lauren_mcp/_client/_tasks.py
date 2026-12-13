"""Client-side view of the ``io.modelcontextprotocol/tasks`` extension.

A task is a long-running request the server handles off the request path: a
``tools/call`` returns a handle immediately and the work keeps running.  This module
maps the spec's wire ``Task`` onto Python names; the client methods that speak
``tasks/*`` live on :class:`~lauren_mcp.McpClientProtocol`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

__all__ = ["TERMINAL_TASK_STATES", "Task"]

#: Task states after which no further progress is possible (spec ``TaskStatus``).
TERMINAL_TASK_STATES: frozenset[str] = frozenset({"completed", "failed", "cancelled"})


@dataclass
class Task:
    """One task, as ``tasks/get`` and ``CreateTaskResult`` report it.

    The wire names are camelCase (``taskId``, ``statusMessage``, ``createdAt``,
    ``lastUpdatedAt``); this view uses Python names and keeps the untouched object on
    :attr:`raw`, so a field a newer revision adds is not lost.  ``status`` is the spec's
    ``TaskStatus`` string; compare it to a :class:`~lauren_mcp.TaskState` value (a
    ``StrEnum``) or use :attr:`terminal`.
    """

    task_id: str
    status: str
    created_at: str
    last_updated_at: str
    #: Requested retention in milliseconds from creation; ``None`` means unlimited.
    ttl: int | None = None
    #: Human-readable note for the current state (a failure reason, a summary...).
    status_message: str | None = None
    #: Suggested polling interval in milliseconds, when the server offers one.
    poll_interval: int | None = None
    #: The tool this task runs (a lauren-mcp addition; absent on other servers).
    tool: str | None = None
    #: Change counter (a lauren-mcp addition, for cheap change detection).
    revision: int | None = None
    #: The stored payload, present on ``tasks/get`` once the task is terminal.
    result: Any = None
    #: The untouched wire object, for fields this version does not name.
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def terminal(self) -> bool:
        """True once the task reached ``completed``, ``failed`` or ``cancelled``."""
        return self.status in TERMINAL_TASK_STATES

    @classmethod
    def from_wire(cls, payload: Any) -> Task:
        """Build a :class:`Task` from a wire ``Task`` object.

        Optional fields are read tolerantly so a newer revision does not fail the
        parse.  A payload without a non-empty string ``taskId`` raises ``ValueError``:
        that is a malformed response, not a protocol error the caller can recover from.
        """
        if not isinstance(payload, dict):
            raise ValueError(f"task must be an object, got {type(payload).__name__}")
        task_id = payload.get("taskId")
        if not isinstance(task_id, str) or not task_id:
            raise ValueError("task object has no taskId")
        status = payload.get("status")
        created = payload.get("createdAt")
        updated = payload.get("lastUpdatedAt")
        return cls(
            task_id=task_id,
            status=status if isinstance(status, str) else "working",
            created_at=created if isinstance(created, str) else "",
            last_updated_at=updated if isinstance(updated, str) else "",
            ttl=_optional_int(payload.get("ttl")),
            status_message=_optional_str(payload.get("statusMessage")),
            poll_interval=_optional_int(payload.get("pollInterval")),
            tool=_optional_str(payload.get("tool")),
            revision=_optional_int(payload.get("revision")),
            result=payload.get("result"),
            raw=dict(payload),
        )


def _optional_int(value: Any) -> int | None:
    """*value* when it is an integer (and not a bool), else ``None``."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _optional_str(value: Any) -> str | None:
    return value if isinstance(value, str) else None
