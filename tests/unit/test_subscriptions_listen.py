"""Unit tests for ``subscriptions/listen``: the hub, the bounded stream and the filter."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from lauren_mcp._era import ProtocolEra
from lauren_mcp._server._dispatcher import McpDispatcher, McpInvalidParamsError
from lauren_mcp._server._listen import (
    ACK_METHOD,
    SUBSCRIPTION_ID_KEY,
    ChangeEvent,
    ListenConfig,
    ListenFilter,
    SubscriptionHub,
    list_method_for_notification,
    list_notification_method,
    parse_listen_params,
)
from lauren_mcp._server._subscriptions import ResourceSubscriptionManager
from lauren_mcp._types import JsonRpcErrorResponse, JsonRpcRequest, McpErrorCode

ALL_LISTS = frozenset({"tools/list", "prompts/list", "resources/list", "resources/subscribe"})


def _filter(*, lists: tuple[str, ...] = (), uris: tuple[str, ...] = ()) -> ListenFilter:
    return ListenFilter(frozenset(lists), uris)


def _open(hub: SubscriptionHub, filt: ListenFilter, ident: Any = 7, **kw: Any):  # type: ignore[no-untyped-def]
    return hub.open(ident, filt, **kw)


async def _take(frames: Any, n: int) -> list[dict[str, Any]]:
    out = []
    for _ in range(n):
        frame = await asyncio.wait_for(frames.__anext__(), timeout=2)
        out.append(json.loads(frame.data))
    return out


# ---------------------------------------------------------------------------
# config, parsing
# ---------------------------------------------------------------------------


def test_listen_config_defaults() -> None:
    cfg = ListenConfig()
    assert cfg.queue_frames == 256
    assert cfg.queue_bytes == 1_048_576
    assert cfg.drop_policy == "drop_oldest"
    assert cfg.max_subscriptions == 64
    assert cfg.idle_timeout_s == 300.0
    assert cfg.snapshot is True


@pytest.mark.parametrize(
    "kw",
    [
        {"queue_frames": 0},
        {"queue_bytes": -1},
        {"drop_policy": "nope"},
        {"coalesce_ms": -1},
        {"idle_timeout_s": -1.0},
        {"keep_alive_s": 0},
        {"max_streams": True},
    ],
)
def test_listen_config_rejects_bad_values(kw: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        ListenConfig(**kw)


def test_method_name_helpers_round_trip() -> None:
    assert list_notification_method("tools/list") == "notifications/tools/list_changed"
    assert list_method_for_notification("notifications/prompts/list_changed") == "prompts/list"


def test_parse_filter_honours_only_supported_types() -> None:
    cfg = ListenConfig()
    filt, snapshot, coalesce = parse_listen_params(
        {"notifications": {"toolsListChanged": True, "promptsListChanged": True}},
        cfg,
        frozenset({"tools/list"}),
    )
    assert filt.lists == {"tools/list"}  # prompts not supported: omitted from the ack
    assert filt.acknowledged() == {"toolsListChanged": True}
    assert snapshot is True and coalesce == 0


def test_parse_filter_false_flag_is_not_a_subscription() -> None:
    filt, _, _ = parse_listen_params(
        {"notifications": {"toolsListChanged": False}}, ListenConfig(), ALL_LISTS
    )
    assert filt.empty


def test_parse_filter_dedupes_uris_and_drops_them_without_subscribe_support() -> None:
    params = {"notifications": {"resourceSubscriptions": ["a://x", "a://x", "a://y"]}}
    filt, _, _ = parse_listen_params(params, ListenConfig(), ALL_LISTS)
    assert filt.uris == ("a://x", "a://y")
    filt, _, _ = parse_listen_params(params, ListenConfig(), frozenset({"tools/list"}))
    assert filt.uris == ()


@pytest.mark.parametrize(
    "params",
    [
        None,
        {},
        {"notifications": []},
        {"notifications": {"toolsListChanged": "yes"}},
        {"notifications": {"resourceSubscriptions": "a://x"}},
        {"notifications": {"resourceSubscriptions": [""]}},
        {"notifications": {"resourceSubscriptions": [5]}},
        {"notifications": {"resourceSubscriptions": ["u" * 3000]}},
        {"notifications": {}, "snapshot": "no"},
        {"notifications": {}, "coalesceMs": -5},
        {"notifications": {}, "coalesceMs": True},
    ],
)
def test_parse_filter_rejects_malformed(params: Any) -> None:
    with pytest.raises(McpInvalidParamsError):
        parse_listen_params(params, ListenConfig(), ALL_LISTS)


def test_too_many_subscriptions() -> None:
    cfg = ListenConfig(max_subscriptions=2)
    params = {"notifications": {"resourceSubscriptions": ["a://1", "a://2", "a://3"]}}
    with pytest.raises(McpInvalidParamsError, match="at most 2"):
        parse_listen_params(params, cfg, ALL_LISTS)


# ---------------------------------------------------------------------------
# framing
# ---------------------------------------------------------------------------


async def test_ack_is_first_and_every_frame_carries_the_subscription_id() -> None:
    hub = SubscriptionHub()
    stream = _open(hub, _filter(lists=("tools/list",), uris=("mem://a",)), ident="req-9")
    frames = stream.frames()
    ack, *snaps = await _take(frames, 3)
    assert ack["method"] == ACK_METHOD
    assert "id" not in ack  # a notification, not a response
    assert ack["params"]["notifications"] == {
        "toolsListChanged": True,
        "resourceSubscriptions": ["mem://a"],
    }
    assert ack["params"]["_meta"][SUBSCRIPTION_ID_KEY] == "req-9"
    assert {s["method"] for s in snaps} == {
        "notifications/tools/list_changed",
        "notifications/resources/updated",
    }
    for s in snaps:
        assert s["params"]["_meta"][SUBSCRIPTION_ID_KEY] == "req-9"
        assert s["params"]["_meta"]["lauren/listen"]["snapshot"] is True
    await frames.aclose()


async def test_snapshot_false_emits_only_the_ack() -> None:
    hub = SubscriptionHub()
    stream = _open(hub, _filter(lists=("tools/list",), uris=("mem://a",)), snapshot=False)
    frames = stream.frames()
    await _take(frames, 1)
    assert stream.queued_frames == 0
    hub.publish_nowait(ChangeEvent("list", "tools/list"))
    (frame,) = await _take(frames, 1)
    assert frame["method"] == "notifications/tools/list_changed"
    assert "snapshot" not in frame["params"]["_meta"]["lauren/listen"]
    await frames.aclose()


async def test_no_frame_has_an_sse_event_id() -> None:
    hub = SubscriptionHub()
    stream = _open(hub, _filter(uris=("mem://a",)), snapshot=True)
    frames = stream.frames()
    seen = []
    for _ in range(2):
        seen.append(await asyncio.wait_for(frames.__anext__(), 2))
    # StreamFrame has no id slot at all: the transport cannot emit one.
    assert not any(hasattr(f, "id") for f in seen)
    await frames.aclose()


async def test_resource_update_reaches_only_its_subscribers() -> None:
    hub = SubscriptionHub()
    a = _open(hub, _filter(uris=("mem://a",)), ident=1, snapshot=False)
    b = _open(hub, _filter(uris=("mem://b",)), ident=2, snapshot=False)
    fa, fb = a.frames(), b.frames()
    await _take(fa, 1)
    await _take(fb, 1)
    assert hub.publish_nowait(ChangeEvent("resource", "mem://a", {"uri": "mem://a"})) == 1
    (got,) = await _take(fa, 1)
    assert got["params"]["uri"] == "mem://a"
    assert b.queued_frames == 0
    await fa.aclose()
    await fb.aclose()


async def test_per_key_order_and_seq_strictly_increasing() -> None:
    hub = SubscriptionHub()
    stream = _open(hub, _filter(uris=("mem://a",)), snapshot=False)
    frames = stream.frames()
    await _take(frames, 1)
    for n in range(5):
        hub.publish_nowait(ChangeEvent("resource", "mem://a", {"uri": "mem://a", "n": n}))
    got = await _take(frames, 5)
    assert [g["params"]["n"] for g in got] == [0, 1, 2, 3, 4]
    seqs = [g["params"]["_meta"]["lauren/listen"]["seq"] for g in got]
    assert seqs == sorted(set(seqs))
    await frames.aclose()


# ---------------------------------------------------------------------------
# bounds
# ---------------------------------------------------------------------------


async def test_queue_bound_drops_oldest_and_reports_the_gap() -> None:
    hub = SubscriptionHub()
    hub.configure(ListenConfig(queue_frames=3))
    stream = _open(hub, _filter(uris=("mem://a",)), snapshot=False)
    frames = stream.frames()
    await _take(frames, 1)
    for n in range(10):
        hub.publish_nowait(ChangeEvent("resource", "mem://a", {"uri": "mem://a", "n": n}))
    assert stream.queued_frames == 3
    got = await _take(frames, 3)
    assert [g["params"]["n"] for g in got] == [7, 8, 9]  # the newest survive
    meta = got[0]["params"]["_meta"]["lauren/listen"]
    assert meta["seq"] == 8  # frames 1..7 were dropped: a visible gap
    assert meta["dropped"] == 7
    assert stream.dropped == 7
    await frames.aclose()


async def test_queue_bytes_enforced() -> None:
    hub = SubscriptionHub()
    hub.configure(ListenConfig(queue_frames=1000, queue_bytes=600))
    stream = _open(hub, _filter(uris=("mem://a",)), snapshot=False)
    frames = stream.frames()
    await _take(frames, 1)
    for n in range(50):
        hub.publish_nowait(ChangeEvent("resource", "mem://a", {"uri": "mem://a", "n": n}))
    assert stream.queued_bytes <= 600
    assert 0 < stream.queued_frames < 50
    assert stream.dropped > 0
    await frames.aclose()


async def test_close_policy_ends_the_stream_on_overflow() -> None:
    hub = SubscriptionHub()
    hub.configure(ListenConfig(queue_frames=2, drop_policy="close"))
    stream = _open(hub, _filter(uris=("mem://a",)), snapshot=False)
    frames = stream.frames()
    await _take(frames, 1)
    for n in range(5):
        hub.publish_nowait(ChangeEvent("resource", "mem://a", {"uri": "mem://a", "n": n}))
    assert stream.end_reason == "overflow"
    out = [f async for f in frames]
    *notes, end = out
    assert [json.loads(f.data)["params"]["n"] for f in notes] == [0, 1]
    assert end.event == "end"
    assert json.loads(end.data) == {"reason": "overflow", "dropped": 1}
    assert hub.stream_count == 0


async def test_coalesce_merges_same_key_keeping_highest_seq() -> None:
    hub = SubscriptionHub()
    stream = _open(hub, _filter(uris=("mem://a", "mem://b")), snapshot=False, coalesce_ms=20)
    frames = stream.frames()
    await _take(frames, 1)
    for _ in range(4):
        hub.publish_nowait(ChangeEvent("resource", "mem://a", {"uri": "mem://a"}))
    hub.publish_nowait(ChangeEvent("resource", "mem://b", {"uri": "mem://b"}))
    assert stream.queued_frames == 2  # four a-changes merged into one frame
    got = await _take(frames, 2)
    by_uri = {g["params"]["uri"]: g["params"]["_meta"]["lauren/listen"] for g in got}
    assert by_uri["mem://a"]["seq"] == 4
    assert "dropped" not in by_uri["mem://a"]  # merged, not lost
    await frames.aclose()


# ---------------------------------------------------------------------------
# lifecycle
# ---------------------------------------------------------------------------


async def test_stream_registers_when_iterated_and_unregisters_on_close() -> None:
    hub = SubscriptionHub()
    stream = _open(hub, _filter(uris=("mem://a",)))
    assert hub.stream_count == 0  # built but never iterated: nothing held
    frames = stream.frames()
    await _take(frames, 1)
    assert hub.stream_count == 1
    await frames.aclose()
    assert hub.stream_count == 0
    assert not hub._by_resource and not hub._by_list  # indexes cleaned up too


async def test_client_disconnect_closes_stream() -> None:
    hub = SubscriptionHub()
    stream = _open(hub, _filter(uris=("mem://a",)), snapshot=False)
    frames = stream.frames()
    await _take(frames, 1)
    waiter = asyncio.ensure_future(frames.__anext__())
    await asyncio.sleep(0)
    stream.close("disconnected")
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(waiter, 2)
    assert hub.stream_count == 0


async def test_server_shutdown_answers_the_request_then_ends() -> None:
    hub = SubscriptionHub()
    stream = _open(hub, _filter(uris=("mem://a",)), ident=11, snapshot=False)
    frames = stream.frames()
    await _take(frames, 1)
    assert hub.close_all() == 1
    out = [f async for f in frames]
    result = json.loads(out[0].data)
    assert result["id"] == 11
    assert result["result"]["resultType"] == "complete"
    assert result["result"]["_meta"][SUBSCRIPTION_ID_KEY] == 11
    assert out[-1].event == "end"
    assert json.loads(out[-1].data)["reason"] == "server_shutdown"


async def test_idle_timeout_ends_stream_without_a_result() -> None:
    hub = SubscriptionHub()
    hub.configure(ListenConfig(idle_timeout_s=0.05))
    stream = _open(hub, _filter(uris=("mem://a",)), snapshot=False)
    frames = stream.frames()
    await _take(frames, 1)
    out = [f async for f in frames]
    assert [f.event for f in out] == ["end"]  # no response: the client may reconnect
    assert json.loads(out[0].data) == {"reason": "idle_timeout", "retryAfterMs": 0}
    assert hub.stream_count == 0


async def test_expired_token_ends_stream() -> None:
    import time

    hub = SubscriptionHub()
    stream = _open(
        hub, _filter(uris=("mem://a",)), snapshot=False, expires_at=time.time() + 0.05
    )
    frames = stream.frames()
    await _take(frames, 1)
    out = [f async for f in frames]
    assert json.loads(out[-1].data)["reason"] == "token_expired"
    assert all(json.loads(f.data).get("id") is None for f in out)  # no result frame


async def test_offer_after_close_is_ignored() -> None:
    hub = SubscriptionHub()
    stream = _open(hub, _filter(uris=("mem://a",)), snapshot=False)
    stream.close("disconnected")
    stream.offer(ChangeEvent("resource", "mem://a", {"uri": "mem://a"}))
    assert stream.queued_frames == 0


async def test_slow_consumer_memory_is_bounded() -> None:
    hub = SubscriptionHub()
    hub.configure(ListenConfig(queue_frames=16))
    stream = _open(hub, _filter(uris=("mem://a",)), snapshot=False)
    frames = stream.frames()
    await _take(frames, 1)  # then the consumer stops reading
    for n in range(20_000):
        hub.publish_nowait(ChangeEvent("resource", "mem://a", {"uri": "mem://a", "n": n}))
    assert stream.queued_frames == 16
    assert stream.queued_bytes < 16 * 400
    await frames.aclose()


# ---------------------------------------------------------------------------
# one registry, two sinks
# ---------------------------------------------------------------------------


async def test_hub_publish_reaches_legacy_and_listen() -> None:
    manager = ResourceSubscriptionManager()
    hub = manager.hub
    legacy: list[str] = []

    async def send(raw: str) -> None:
        legacy.append(raw)

    manager.subscribe("mem://a", "sess-1", send)
    stream = _open(hub, _filter(uris=("mem://a",)), snapshot=False)
    frames = stream.frames()
    await _take(frames, 1)
    await manager.notify_updated("mem://a")
    (got,) = await _take(frames, 1)
    assert got["params"]["uri"] == "mem://a"
    assert len(legacy) == 1
    await frames.aclose()


async def test_legacy_payload_bytes_unchanged() -> None:
    manager = ResourceSubscriptionManager()
    legacy: list[str] = []

    async def send(raw: str) -> None:
        legacy.append(raw)

    manager.subscribe("mem://a", "sess-1", send)
    stream = _open(manager.hub, _filter(uris=("mem://a",)), snapshot=False)
    frames = stream.frames()
    await _take(frames, 1)
    await manager.notify_updated("mem://a")
    assert legacy == [
        '{"jsonrpc": "2.0", "method": "notifications/resources/updated", '
        '"params": {"uri": "mem://a"}}'
    ]  # no _meta, no seq: a legacy peer sees what it always saw
    await frames.aclose()


async def test_list_events_do_not_touch_legacy_sinks() -> None:
    manager = ResourceSubscriptionManager()
    legacy: list[str] = []

    async def send(raw: str) -> None:
        legacy.append(raw)

    manager.subscribe("mem://a", "s", send)
    await manager.hub.publish(ChangeEvent("list", "tools/list"))
    assert legacy == []
    assert manager.hub.seq == 1


# ---------------------------------------------------------------------------
# dispatcher
# ---------------------------------------------------------------------------


def _listen_request(**params: Any) -> JsonRpcRequest:
    return JsonRpcRequest(
        id=1,
        method="subscriptions/listen",
        params={
            "_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"},
            **params,
        },
    )


async def test_dispatcher_serves_streams_to_modern_peers_only() -> None:
    dispatcher = McpDispatcher()
    hub = SubscriptionHub()

    async def handler(params: Any, ident: Any) -> Any:
        filt, snap, co = parse_listen_params(params, hub.config, ALL_LISTS)
        return hub.open(ident, filt, snapshot=snap, coalesce_ms=co)

    dispatcher.register_stream("subscriptions/listen", handler)
    assert dispatcher.has_stream("subscriptions/listen")

    opened = await dispatcher.open_stream(
        _listen_request(notifications={"toolsListChanged": True}), era=ProtocolEra.MODERN
    )
    assert not isinstance(opened, JsonRpcErrorResponse)

    legacy = await dispatcher.open_stream(
        JsonRpcRequest(id=2, method="subscriptions/listen", params={"notifications": {}}),
        era=ProtocolEra.LEGACY,
    )
    assert isinstance(legacy, JsonRpcErrorResponse)
    assert legacy.error.code == McpErrorCode.METHOD_NOT_FOUND

    # ``dispatch`` never serves a stream method: it has no response to give.
    plain = await dispatcher.dispatch(_listen_request(notifications={}), era=ProtocolEra.MODERN)
    assert isinstance(plain, JsonRpcErrorResponse)
    assert plain.error.code == McpErrorCode.METHOD_NOT_FOUND


async def test_dispatcher_maps_handler_errors() -> None:
    dispatcher = McpDispatcher()
    hub = SubscriptionHub()

    async def handler(params: Any, ident: Any) -> Any:
        parse_listen_params(params, hub.config, ALL_LISTS)
        raise RuntimeError("boom")

    dispatcher.register_stream("subscriptions/listen", handler)
    bad = await dispatcher.open_stream(_listen_request(notifications=3), era=ProtocolEra.MODERN)
    assert isinstance(bad, JsonRpcErrorResponse)
    assert bad.error.code == McpErrorCode.INVALID_PARAMS
    boom = await dispatcher.open_stream(_listen_request(notifications={}), era=ProtocolEra.MODERN)
    assert isinstance(boom, JsonRpcErrorResponse)
    assert boom.error.code == McpErrorCode.INTERNAL_ERROR


async def test_dispatcher_rejects_bad_envelope_before_the_handler() -> None:
    dispatcher = McpDispatcher()
    called = False

    async def handler(params: Any, ident: Any) -> Any:
        nonlocal called
        called = True

    dispatcher.register_stream("subscriptions/listen", handler)
    req = JsonRpcRequest(
        id=1,
        method="subscriptions/listen",
        params={"_meta": {"io.modelcontextprotocol/protocolVersion": "1999-01-01"}},
    )
    out = await dispatcher.open_stream(req, era=ProtocolEra.MODERN)
    assert isinstance(out, JsonRpcErrorResponse)
    assert out.error.code == McpErrorCode.INVALID_PARAMS
    assert called is False
