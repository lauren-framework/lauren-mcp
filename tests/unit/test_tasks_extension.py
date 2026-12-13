"""The generic extension registry and the task store/manager."""

from __future__ import annotations

import asyncio

import pytest

from lauren_mcp import TASKS_EXTENSION, TaskState
from lauren_mcp._extensions import ExtensionDeclaration, ExtensionRegistry
from lauren_mcp._server._tasks import InMemoryTaskStore, TaskManager, TaskRecord
from lauren_mcp._types import ClientCapabilities


class TestExtensions:
    def test_declare_observe_and_negotiate(self) -> None:
        registry = ExtensionRegistry()
        registry.declare(TASKS_EXTENSION)
        assert registry.as_map() == {TASKS_EXTENSION: {}}
        assert not registry.is_negotiated(TASKS_EXTENSION)
        registry.observe_client({TASKS_EXTENSION: {}})
        assert registry.is_negotiated(TASKS_EXTENSION)

    def test_tolerant_reader_accepts_all_spellings(self) -> None:
        registry = ExtensionRegistry()
        registry.observe_client({"a/x": {}, "b/x": {"version": "2"}, "c/x": True})
        assert registry.is_negotiated("a/x")
        assert registry.is_negotiated("b/x")
        assert registry.is_negotiated("c/x")

    def test_version_is_carried_in_the_map(self) -> None:
        registry = ExtensionRegistry()
        registry.declare(TASKS_EXTENSION, version="1")
        assert registry.as_map() == {TASKS_EXTENSION: {"version": "1"}}

    def test_no_declarations_is_none(self) -> None:
        assert ExtensionRegistry().as_map() is None

    def test_owner_of(self) -> None:
        registry = ExtensionRegistry()
        registry.register_method("tasks/get", TASKS_EXTENSION)
        assert registry.owner_of("tasks/get") == TASKS_EXTENSION
        assert registry.owner_of("tools/list") is None

    def test_observe_ignores_non_maps(self) -> None:
        registry = ExtensionRegistry()
        registry.observe_client(None)
        registry.observe_client("nope")
        assert not registry.is_negotiated(TASKS_EXTENSION)

    def test_declaration_from_map(self) -> None:
        assert ExtensionDeclaration.from_map("x", {"version": "3"}).version == "3"
        assert ExtensionDeclaration.from_map("x", True).version is None
        assert ExtensionDeclaration.from_map("x", {"version": 5}).version is None


class TestTaskStore:
    def test_put_get_delete(self) -> None:
        store = InMemoryTaskStore()
        record = TaskRecord(task_id="t1", tool="x")
        store.put(record)
        assert store.get("t1") is record
        assert store.delete("t1") is True
        assert store.delete("t1") is False

    def test_record_wire_shape(self) -> None:
        record = TaskRecord(task_id="t1", tool="x")
        record.touch(TaskState.COMPLETED)
        wire = record.as_wire()
        assert wire["status"] == "completed"
        assert wire["revision"] == 1
        assert "result" not in wire


class TestTaskManager:
    async def test_submit_runs_and_completes(self) -> None:
        manager = TaskManager()
        handle = manager.submit(tool_name="x", work=lambda: _ok())
        assert handle.state is TaskState.WORKING
        await asyncio.sleep(0.01)
        record = manager.get(handle.task_id)
        assert record is not None
        assert record.state is TaskState.COMPLETED
        assert record.result == 42

    async def test_a_failure_is_recorded_not_raised(self) -> None:
        manager = TaskManager()

        async def _boom() -> None:
            raise ValueError("nope")

        handle = manager.submit(tool_name="x", work=_boom)
        await asyncio.sleep(0.01)
        record = manager.get(handle.task_id)
        assert record is not None
        assert record.state is TaskState.FAILED
        assert "ValueError" in (record.error or "")

    async def test_cancel_working_task(self) -> None:
        manager = TaskManager()
        handle = manager.submit(tool_name="x", work=_forever)
        await asyncio.sleep(0)
        record = manager.cancel(handle.task_id)
        assert record is not None
        assert record.state is TaskState.CANCELLED

    async def test_cancel_terminal_is_idempotent(self) -> None:
        manager = TaskManager()
        handle = manager.submit(tool_name="x", work=lambda: _ok())
        await asyncio.sleep(0.01)
        before = manager.get(handle.task_id).revision
        record = manager.cancel(handle.task_id)
        assert record.state is TaskState.COMPLETED
        assert record.revision == before

    async def test_cancel_unknown_is_none(self) -> None:
        assert TaskManager().cancel("nope") is None

    async def test_list_is_newest_first(self) -> None:
        manager = TaskManager()
        first = manager.submit(tool_name="a", work=lambda: _ok())
        await asyncio.sleep(0.01)
        second = manager.submit(tool_name="b", work=lambda: _ok())
        order = [r.task_id for r in manager.list()]
        assert order.index(second.task_id) < order.index(first.task_id)

    def test_enabled_for(self) -> None:
        manager = TaskManager()
        assert manager.enabled_for({TASKS_EXTENSION: {}}) is True
        assert manager.enabled_for({}) is False
        assert manager.enabled_for(None) is False

    def test_negotiated_for_reads_capabilities_tasks(self) -> None:
        """`2025-11-25` negotiates through `capabilities.tasks`, not the extension map."""
        manager = TaskManager()
        caps = ClientCapabilities(tasks={"requests": {"tools": {"call": {}}}})
        assert manager.negotiated_for(caps, "tools/call") is True

    def test_negotiated_for_honours_requests_per_type(self) -> None:
        manager = TaskManager()
        caps = ClientCapabilities(tasks={"requests": {"sampling": {"createMessage": {}}}})
        assert manager.negotiated_for(caps, "tools/call") is False
        assert manager.negotiated_for(caps, "sampling/createMessage") is True

    def test_negotiated_for_empty_tasks_object_is_declared(self) -> None:
        manager = TaskManager()
        assert manager.negotiated_for(ClientCapabilities(tasks={}), "tools/call") is True

    def test_negotiated_for_falls_back_to_the_extension_map(self) -> None:
        manager = TaskManager()
        caps = ClientCapabilities(extensions={TASKS_EXTENSION: {}})
        assert manager.negotiated_for(caps, "tools/call") is True

    def test_negotiated_for_undeclared_is_false(self) -> None:
        manager = TaskManager()
        assert manager.negotiated_for(ClientCapabilities(), "tools/call") is False
        assert manager.negotiated_for(None, "tools/call") is False
        assert (
            manager.negotiated_for({"tasks": {"requests": {"tools": {"call": {}}}}}, "tools/call")
            is True
        )

    async def test_submit_carries_ttl_to_the_record(self) -> None:
        manager = TaskManager()
        handle = manager.submit(tool_name="x", work=lambda: _ok(), ttl_ms=60_000)
        record = manager.get(handle.task_id)
        assert record is not None and record.ttl_ms == 60_000
        assert handle.as_wire()["ttl"] == 60_000

    async def test_eviction_keeps_the_cap(self) -> None:
        manager = TaskManager(max_tasks=2)
        for _ in range(4):
            handle = manager.submit(tool_name="x", work=lambda: _ok())
            await asyncio.sleep(0.01)
        assert len(manager.store.all()) <= 2

    def test_result_of(self) -> None:
        manager = TaskManager()
        assert manager.result_of("nope") is None


class TestTaskTtlExpiry:
    """``ttl`` is a retention promise: once it elapses the record is gone."""

    async def test_a_record_expires_at_its_ttl(self) -> None:
        clock = _Clock(1000.0)
        manager = TaskManager(now=clock)
        handle = manager.submit(tool_name="x", work=lambda: _ok(), ttl_ms=60_000)
        await asyncio.sleep(0.01)
        clock.advance(59.0)
        assert manager.get(handle.task_id) is not None
        clock.advance(1.0)
        assert manager.get(handle.task_id) is None

    async def test_ttl_none_never_expires(self) -> None:
        clock = _Clock(1000.0)
        manager = TaskManager(now=clock)
        handle = manager.submit(tool_name="x", work=lambda: _ok(), ttl_ms=None)
        await asyncio.sleep(0.01)
        clock.advance(10_000_000.0)
        record = manager.get(handle.task_id)
        assert record is not None and record.state is TaskState.COMPLETED

    async def test_tasks_get_on_an_expired_id_errors(self) -> None:
        """``tasks/get``'s handler raises when the manager returns ``None``."""
        clock = _Clock(1000.0)
        manager = TaskManager(now=clock)
        handle = manager.submit(tool_name="x", work=lambda: _ok(), ttl_ms=1_000)
        await asyncio.sleep(0.01)
        clock.advance(2.0)
        assert manager.get(handle.task_id) is None
        assert manager.result_of(handle.task_id) is None
        # An expired id is indistinguishable from one that never existed.
        assert manager.cancel(handle.task_id) is None

    async def test_list_excludes_expired_and_reports_live(self) -> None:
        clock = _Clock(1000.0)
        manager = TaskManager(now=clock)
        short = manager.submit(tool_name="short", work=lambda: _ok(), ttl_ms=1_000)
        long = manager.submit(tool_name="long", work=lambda: _ok(), ttl_ms=60_000)
        await asyncio.sleep(0.01)
        clock.advance(2.0)
        ids = {r.task_id for r in manager.list()}
        assert short.task_id not in ids
        assert long.task_id in ids

    async def test_sweep_reclaims_memory_without_a_read(self) -> None:
        """A later ``submit`` deletes the expired record, so the store cannot grow."""
        clock = _Clock(1000.0)
        manager = TaskManager(now=clock)
        handle = manager.submit(tool_name="x", work=lambda: _ok(), ttl_ms=1_000)
        await asyncio.sleep(0.01)
        clock.advance(2.0)
        # No get/list on the expired id: the next submit sweeps it.
        manager.submit(tool_name="y", work=lambda: _ok(), ttl_ms=None)
        assert handle.task_id not in {r.task_id for r in manager.store.all()}
        assert len(manager.store) == 1

    async def test_expired_record_is_deleted_after_completion(self) -> None:
        """A ttl that elapses while the work runs leaves no record behind."""
        clock = _Clock(1000.0)

        async def work() -> int:
            clock.advance(5.0)
            return 42

        manager = TaskManager(now=clock)
        handle = manager.submit(tool_name="x", work=work, ttl_ms=1_000)
        await asyncio.sleep(0.01)
        assert manager.get(handle.task_id) is None
        assert len(manager.store) == 0

    def test_expired_boundary_and_non_positive_ttl(self) -> None:
        assert TaskRecord(task_id="t", tool="x", created_at=0.0, ttl_ms=1_000).expired(1.0)
        assert not TaskRecord(task_id="t", tool="x", created_at=0.0, ttl_ms=1_000).expired(0.999)
        assert TaskRecord(task_id="t", tool="x", created_at=0.0, ttl_ms=0).expired(0.0)
        assert not TaskRecord(task_id="t", tool="x", created_at=0.0, ttl_ms=None).expired(1e12)


class _Clock:
    """A settable clock: expiry is tested by advancing it, never by sleeping."""

    def __init__(self, start: float = 1000.0) -> None:
        self._now = start

    def __call__(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += seconds


async def _ok() -> int:
    return 42


async def _forever() -> None:
    await asyncio.sleep(3600)


class TestStatusNotification:
    def test_params_use_the_spec_task_shape(self) -> None:
        """`notifications/tasks/status` carries a `Task`: status, not state; ISO stamps."""
        record = TaskRecord(task_id="t1", tool="x")
        record.error = "ValueError: nope"
        record.touch(TaskState.FAILED)
        params = record.as_status_notification()
        assert params["taskId"] == "t1"
        assert params["status"] == "failed"
        assert params["statusMessage"] == "ValueError: nope"
        assert set(params) >= {"createdAt", "lastUpdatedAt"}
        assert "T" in params["createdAt"]  # ISO 8601, not a float
        assert "state" not in params

    async def test_on_change_fires_on_completion(self) -> None:
        seen: list[str] = []
        manager = TaskManager()
        manager.submit(
            tool_name="x", work=lambda: _ok(), on_change=lambda r: seen.append(r.state.value)
        )
        await asyncio.sleep(0.01)
        assert seen == ["completed"]

    async def test_on_change_fires_on_failure(self) -> None:
        seen: list[str] = []

        async def _boom() -> None:
            raise ValueError("nope")

        manager = TaskManager()
        manager.submit(tool_name="x", work=_boom, on_change=lambda r: seen.append(r.state.value))
        await asyncio.sleep(0.01)
        assert seen == ["failed"]

    async def test_a_failing_notifier_does_not_fail_the_task(self) -> None:
        def _bad(record: TaskRecord) -> None:
            raise RuntimeError("notifier broke")

        manager = TaskManager()
        handle = manager.submit(tool_name="x", work=lambda: _ok(), on_change=_bad)
        await asyncio.sleep(0.01)
        assert manager.get(handle.task_id).state is TaskState.COMPLETED
