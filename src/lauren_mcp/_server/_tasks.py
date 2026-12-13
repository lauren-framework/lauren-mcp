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

Retention is honoured.  The spec defines ``Task.ttl`` as "actual retention duration
from creation in milliseconds, null for unlimited", so a record whose ``ttl_ms`` has
elapsed is **deleted**, not tombstoned: the schema's ``TaskStatus`` union has no
``expired`` member, so there is no status we could legally report for one, and a
tombstone would still grow the store while every read refused it.  Deleting makes
``tasks/get`` and ``tasks/cancel`` a plain "no such task" (``-32602``), quietly omits
the id from ``tasks/list``, and lets the memory go.  Expiry is enforced by
:class:`TaskManager` — on access (lazily, per id) and in :meth:`TaskManager._evict`
(a full sweep, which runs on every submit) — rather than by the store, so a custom
:class:`TaskStore` stays a dumb ``put``/``get``/``all``/``delete`` map and never needs
to know the clock.  ``ttl_ms=None`` never expires.
"""

from __future__ import annotations

import asyncio
import inspect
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

    @property
    def terminal(self) -> bool:
        """True once no further progress is possible."""
        return self in {
            TaskState.COMPLETED,
            TaskState.FAILED,
            TaskState.CANCELLED,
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
    #: Retention in milliseconds from creation, or ``None`` for unlimited. Required on
    #: the wire by the schema; this store keeps records for the process's lifetime.
    ttl_ms: int | None = None

    def touch(self, state: TaskState | None = None, *, now: float | None = None) -> None:
        self.revision += 1
        self.updated_at = time.time() if now is None else now
        if state is not None:
            self.state = state

    def expired(self, now: float) -> bool:
        """True once *ttl_ms* has elapsed since creation.

        ``ttl_ms=None`` means unlimited and never expires; a non-positive ``ttl_ms``
        expires immediately.  *now* is a monotonic-ish epoch in seconds, supplied by
        the manager's injected clock so tests need not sleep.
        """
        if self.ttl_ms is None:
            return False
        return (now - self.created_at) * 1000.0 >= self.ttl_ms

    def as_wire(self) -> dict[str, Any]:
        """The spec's ``Task`` (``GetTaskResult = Result & Task``).

        The field is ``status``, the timestamps are ``createdAt``/``lastUpdatedAt`` and
        the human-readable note is ``statusMessage``. ``revision`` is this library's
        addition for cheap change detection; nothing in the spec forbids it.
        """
        import datetime as _dt  # noqa: PLC0415

        out: dict[str, Any] = {
            "taskId": self.task_id,
            "status": self.state.value,
            "createdAt": _dt.datetime.fromtimestamp(self.created_at, tz=_dt.UTC).isoformat(),
            "lastUpdatedAt": _dt.datetime.fromtimestamp(self.updated_at, tz=_dt.UTC).isoformat(),
            "revision": self.revision,
            "tool": self.tool,
            # Required by the schema (`ttl: number | null`); null means unlimited.
            "ttl": self.ttl_ms,
        }
        if self.error is not None:
            out["statusMessage"] = self.error
        if self.result is not None:
            out["result"] = self.result
        return out

    def as_status_notification(self) -> dict[str, Any]:
        """``notifications/tasks/status`` params: the spec's ``Task`` shape.

        That shape names the field ``status`` (with ``statusMessage``) and timestamps
        ``createdAt``/``lastUpdatedAt``, not this record's internal naming, so it is
        projected rather than reused.
        """
        import datetime as _dt  # noqa: PLC0415

        params: dict[str, Any] = {
            "taskId": self.task_id,
            "status": self.state.value,
            "createdAt": _dt.datetime.fromtimestamp(self.created_at, tz=_dt.UTC).isoformat(),
            "lastUpdatedAt": _dt.datetime.fromtimestamp(self.updated_at, tz=_dt.UTC).isoformat(),
        }
        if self.error is not None:
            params["statusMessage"] = self.error
        return params


@dataclass(frozen=True, slots=True)
class TaskHandle:
    """What a ``tools/call`` returns instead of the result, on a task-capable call."""

    task_id: str
    state: TaskState = TaskState.WORKING
    #: The requested retention from ``params.task.ttl``; ``None`` means unlimited.
    #: ``Task`` requires the field, so it is always emitted.
    ttl_ms: int | None = None

    def as_wire(self) -> dict[str, Any]:
        """``CreateTaskResult.task`` is a full ``Task``, not a bare id."""
        import datetime as _dt  # noqa: PLC0415

        now = _dt.datetime.now(tz=_dt.UTC).isoformat()
        return {
            "taskId": self.task_id,
            "status": self.state.value,
            "createdAt": now,
            "lastUpdatedAt": now,
            "ttl": self.ttl_ms,
        }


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

    def __init__(
        self,
        store: TaskStore | None = None,
        *,
        max_tasks: int = 1000,
        now: Callable[[], float] | None = None,
    ) -> None:
        self._store: TaskStore = store or InMemoryTaskStore()
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._max_tasks = max_tasks
        #: Read at every call, never captured once, so a fake clock that is advanced
        #: after construction is observed.  ``None`` means real wall-clock time.
        self._now: Callable[[], float] = now or time.time

    @property
    def store(self) -> TaskStore:
        return self._store

    def enabled_for(self, extensions: Any) -> bool:
        """True when the peer declared the tasks extension (the 2026 spelling).

        Kept for callers that already hold the ``extensions`` map; new code should
        call :meth:`negotiated_for` with the whole capability object, which also
        understands the ``2025-11-25`` ``capabilities.tasks`` form.
        """
        from lauren_mcp._extensions import TASKS_EXTENSION  # noqa: PLC0415

        if not isinstance(extensions, dict):
            return False
        return TASKS_EXTENSION in extensions

    def negotiated_for(self, caps: Any, request_type: str = "tools/call") -> bool:
        """True when *caps* lets this peer task-augment *request_type*.

        Tasks are a ``2025-11-25`` feature negotiated through ``capabilities.tasks``;
        the ``2026-07-28`` extension map (``extensions["io.modelcontextprotocol/tasks"]``)
        is the spelling that shipped first here and is still honoured.  Lookup is
        ordered so an undeclared peer gets ``False``:

        * ``caps.tasks.requests[request_type]`` — the peer listed this request type;
        * ``caps.tasks`` — the peer declared task support generally;
        * ``caps.extensions[TASKS_EXTENSION]`` — the 2026 extension declaration;
        * otherwise ``False``.

        ``tasks`` is read from the mapping directly when *caps* is a plain dict, so an
        unparsed envelope can be passed straight in.
        """
        if caps is None:
            return False
        if isinstance(caps, dict):
            tasks = caps.get("tasks")
            extensions = caps.get("extensions")
        else:
            tasks = getattr(caps, "tasks", None)
            extensions = getattr(caps, "extensions", None)

        if isinstance(tasks, dict):
            requests = tasks.get("requests")
            if isinstance(requests, dict):
                # The schema nests the method under its request family:
                # ``requests: {"tools": {"call": {}}}`` for ``tools/call``.
                parent, _, leaf = request_type.partition("/")
                family = requests.get(parent)
                # ``requests`` present but silent about this type: the peer named
                # the types it supports, so everything else is declined.
                return isinstance(family, dict) and bool(leaf) and leaf in family
            return True
        return self.enabled_for(extensions)

    def submit(
        self,
        *,
        tool_name: str | None = None,
        tool: str | None = None,
        work: Callable[[], Awaitable[Any]],
        on_change: Callable[[TaskRecord], Awaitable[None] | None] | None = None,
        ttl_ms: int | None = None,
    ) -> TaskHandle:
        """Start *work* off the request path and return its handle immediately.

        *on_change* is called with the record after every state transition, so a
        transport can emit ``notifications/tasks/status``. The spec makes those
        notifications optional ("Receivers are not required to send these"), which is
        why a task still completes correctly when nothing listens.
        """
        task_id = f"task-{uuid.uuid4().hex[:16]}"
        created = self._now()
        record = TaskRecord(
            task_id=task_id,
            tool=tool_name or tool or "",
            created_at=created,
            updated_at=created,
            ttl_ms=ttl_ms,
        )
        self._store.put(record)

        async def _notify() -> None:
            if on_change is None:
                return
            try:
                out = on_change(record)
                if inspect.isawaitable(out):
                    await out
            except Exception:  # noqa: BLE001 - a failed notification must not fail the task
                pass

        async def _run() -> None:
            try:
                record.result = await work()
                record.touch(TaskState.COMPLETED, now=self._now())
            except asyncio.CancelledError:
                record.touch(TaskState.CANCELLED, now=self._now())
                # A ttl that elapsed mid-flight still wins: the record is deleted, so
                # neither the cancellation notification nor a later read sees it.
                if record.expired(self._now()):
                    self._store.delete(task_id)
                else:
                    await _notify()
                raise
            except Exception as exc:  # noqa: BLE001 - the poller must see the failure
                record.error = f"{type(exc).__name__}: {exc}"
                record.touch(TaskState.FAILED, now=self._now())
            finally:
                self._tasks.pop(task_id, None)
            if record.expired(self._now()):
                self._store.delete(task_id)
                return
            await _notify()

        self._tasks[task_id] = asyncio.get_running_loop().create_task(_run())
        self._evict()
        return TaskHandle(task_id=task_id, ttl_ms=ttl_ms)

    def _sweep_expired(self) -> None:
        """Delete every record whose *ttl_ms* has elapsed.

        This is the only reclaiming pass.  ``tasks/get``/``cancel``/``result`` also
        check the single record they touch, so a read can never return an expired
        one; the sweep is what stops a server that is *never asked* about a task from
        leaking it.  It runs on every ``submit`` — the one call that grows the store —
        which is enough for a long-lived server and avoids a background task.
        """
        now = self._now()
        for record in self._store.all():
            if record.expired(now):
                self._store.delete(record.task_id)

    def _live(self, task_id: str) -> TaskRecord | None:
        """The record for *task_id*, or ``None`` if it is missing or has expired."""
        record = self._store.get(task_id)
        if record is None:
            return None
        if record.expired(self._now()):
            self._store.delete(task_id)
            return None
        return record

    def _evict(self) -> None:
        """Sweep expired records, then keep at most *max_tasks* records.

        Expiry is deletion, so the cap only has to account for live records; the
        sweep runs first so an expired record is never kept over a live one.
        """
        self._sweep_expired()
        records = self._store.all()
        if len(records) <= self._max_tasks:
            return
        terminal = sorted((r for r in records if r.state.terminal), key=lambda r: r.updated_at)
        for record in terminal[: len(records) - self._max_tasks]:
            self._store.delete(record.task_id)

    def get(self, task_id: str) -> TaskRecord | None:
        """The live record, or ``None`` — an expired id is indistinguishable from one
        that never existed, which is what makes ``tasks/get`` a plain ``-32602``."""
        return self._live(task_id)

    def list(self) -> list[TaskRecord]:
        """Live records, newest first.  Expired ones are gone, not merely filtered."""
        self._sweep_expired()
        return sorted(self._store.all(), key=lambda r: r.created_at, reverse=True)

    def cancel(self, task_id: str) -> TaskRecord | None:
        """Cancel a working task; cancelling a terminal one returns it unchanged.

        An expired task is no longer cancellable — its record is gone — so this
        returns ``None`` and the handler reports "no such task" like ``tasks/get``.
        """
        record = self._live(task_id)
        if record is None:
            return None
        if record.state.terminal:
            return record
        task = self._tasks.get(task_id)
        if task is not None:
            task.cancel()
        record.touch(TaskState.CANCELLED, now=self._now())
        return record

    def result_of(self, task_id: str) -> Any:
        record = self._live(task_id)
        return None if record is None else record.result
