"""The ``io.modelcontextprotocol/tasks`` extension, server side.

A task is an ``asyncio.Task`` with an externally visible id: the client calls
``tools/call`` on a task-capable tool, the server returns a handle immediately, and the
work keeps running off the request path — which the dispatcher already does for every
handler. A client that drops its stream reconnects and polls ``tasks/get``; the work did
not depend on the stream.

Durability is stated honestly: :class:`InMemoryTaskStore` survives a transport drop and
a client restart **within this process's lifetime**, and a raised exception is recorded
as ``failed`` so a poller never hangs on a dead ``working``. It does not survive a
process restart; an operator needing that injects another :class:`TaskStore`.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

__all__ = [
    "InMemoryTaskStore",
    "TaskHandle",
    "TaskManager",
    "TaskRecord",
    "TaskState",
    "TaskStore",
]


class TaskState(StrEnum):
    """Where a task is in its lifecycle."""

    WORKING = "working"
    INPUT_REQUIRED = "input_required"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"

    @property
    def terminal(self) -> bool:
        """True once no further progress is possible."""
        return self in {
            TaskState.COMPLETED,
            TaskState.FAILED,
            TaskState.CANCELLED,
            TaskState.EXPIRED,
        }


@dataclass
class TaskRecord:
    """One task, as ``tasks/get`` reports it."""

    task_id: str
    tool: str
    state: TaskState = TaskState.WORKING
    revision: int = 0
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    result: Any = None
    error: str | None = None

    def touch(self, state: TaskState | None = None) -> None:
        self.revision += 1
        self.updated_at = time.time()
        if state is not None:
            self.state = state

    def as_wire(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "taskId": self.task_id,
            "state": self.state.value,
            "revision": self.revision,
            "tool": self.tool,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
        }
        if self.result is not None:
            out["result"] = self.result
        if self.error is not None:
            out["error"] = self.error
        return out


@dataclass(frozen=True, slots=True)
class TaskHandle:
    """What a ``tools/call`` returns instead of the result, on a task-capable call."""

    task_id: str
    state: TaskState = TaskState.WORKING

    def as_wire(self) -> dict[str, Any]:
        return {"taskId": self.task_id, "state": self.state.value}


@runtime_checkable
class TaskStore(Protocol):
    """Where task records live. Inject another to buy durability."""

    def put(self, record: TaskRecord) -> None: ...
    def get(self, task_id: str) -> TaskRecord | None: ...
    def all(self) -> list[TaskRecord]: ...
    def delete(self, task_id: str) -> bool: ...


class InMemoryTaskStore:
    """Process-local store: survives drops, not restarts."""

    def __init__(self) -> None:
        self._records: dict[str, TaskRecord] = {}

    def put(self, record: TaskRecord) -> None:
        self._records[record.task_id] = record

    def get(self, task_id: str) -> TaskRecord | None:
        return self._records.get(task_id)

    def all(self) -> list[TaskRecord]:
        return list(self._records.values())

    def delete(self, task_id: str) -> bool:
        return self._records.pop(task_id, None) is not None

    def __len__(self) -> int:
        return len(self._records)


class TaskManager:
    """Creates tasks, tracks their state, and serves the three read methods."""

    def __init__(self, store: TaskStore | None = None, *, max_tasks: int = 1000) -> None:
        self._store: TaskStore = store or InMemoryTaskStore()
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._max_tasks = max_tasks

    @property
    def store(self) -> TaskStore:
        return self._store

    def enabled_for(self, extensions: Any) -> bool:
        """True when the peer declared the tasks extension."""
        from lauren_mcp._extensions import TASKS_EXTENSION  # noqa: PLC0415

        if not isinstance(extensions, dict):
            return False
        return TASKS_EXTENSION in extensions

    def submit(
        self,
        *,
        tool_name: str | None = None,
        tool: str | None = None,
        work: Callable[[], Awaitable[Any]],
    ) -> TaskHandle:
        """Start *work* off the request path and return its handle immediately."""
        task_id = f"task-{uuid.uuid4().hex[:16]}"
        record = TaskRecord(task_id=task_id, tool=tool_name or tool or "")
        self._store.put(record)

        async def _run() -> None:
            try:
                record.result = await work()
                record.touch(TaskState.COMPLETED)
            except asyncio.CancelledError:
                record.touch(TaskState.CANCELLED)
                raise
            except Exception as exc:  # noqa: BLE001 - the poller must see the failure
                record.error = f"{type(exc).__name__}: {exc}"
                record.touch(TaskState.FAILED)
            finally:
                self._tasks.pop(task_id, None)

        self._tasks[task_id] = asyncio.get_running_loop().create_task(_run())
        self._evict()
        return TaskHandle(task_id=task_id)

    def _evict(self) -> None:
        """Keep at most *max_tasks* records, oldest terminal first."""
        records = self._store.all()
        if len(records) <= self._max_tasks:
            return
        terminal = sorted((r for r in records if r.state.terminal), key=lambda r: r.updated_at)
        for record in terminal[: len(records) - self._max_tasks]:
            self._store.delete(record.task_id)

    def get(self, task_id: str) -> TaskRecord | None:
        return self._store.get(task_id)

    def list(self) -> list[TaskRecord]:
        return sorted(self._store.all(), key=lambda r: r.created_at, reverse=True)

    def cancel(self, task_id: str) -> TaskRecord | None:
        """Cancel a working task; cancelling a terminal one returns it unchanged."""
        record = self._store.get(task_id)
        if record is None:
            return None
        if record.state.terminal:
            return record
        task = self._tasks.get(task_id)
        if task is not None:
            task.cancel()
        record.touch(TaskState.CANCELLED)
        return record

    def result_of(self, task_id: str) -> Any:
        record = self._store.get(task_id)
        return None if record is None else record.result
