"""``subscriptions/listen``: one long-lived stream for every change notification.

``2026-07-28`` replaced both legacy push channels (the Streamable HTTP ``GET`` stream
and ``resources/subscribe``) with a single request.  The client posts
``subscriptions/listen`` with a ``notifications`` filter; the response is a
``text/event-stream`` that stays open and carries only what was asked for.

Wire shape (the published ``basic/patterns/subscriptions`` page is authoritative):

* request ``params.notifications`` is ``{toolsListChanged, promptsListChanged,
  resourcesListChanged, resourceSubscriptions: [uri, ...]}``; every field is optional;
* the first frame is ``notifications/subscriptions/acknowledged`` whose
  ``notifications`` is the subset the server honours, and nothing is sent before it;
* every frame carries ``_meta["io.modelcontextprotocol/subscriptionId"]``, the
  JSON-RPC id of the listen request;
* the client ends the subscription by closing the stream; the server, when it ends one
  on its own initiative (shutdown), answers the request with a ``complete`` result.

This module owns the *one* registry of who listens to what.  The legacy notifier
(:class:`~lauren_mcp._server._subscriptions.ResourceSubscriptionManager`) and each
listen stream are two sinks over one :class:`SubscriptionHub`, so a change can never
reach a legacy subscriber without also reaching a listener.

Delivery semantics (exactly these, no more):

* frames are *hints* ("re-read this key"), never deltas, so a lost or merged frame
  costs a refetch, not correctness;
* per stream, frames are delivered in publish order, ``seq`` is strictly increasing,
  and a jump in ``seq`` means frames were coalesced or dropped (the next frame also
  carries the cumulative ``dropped`` count);
* nothing is ordered across streams, across keys of different streams, across
  processes, or against concurrent request responses;
* every queue is bounded in frames *and* bytes; a slow consumer never grows memory.

There is deliberately no SSE ``id:`` field and no ``Last-Event-ID`` replay:
``2026-07-28`` removed SSE resumability, and an event id this server could not honour
would be a protocol lie.  A client that reconnects re-sends its subscription and, with
``snapshot`` (the default), is told once to re-read everything it asked about.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from lauren import Scope, injectable

_logger = logging.getLogger(__name__)

#: Method name of the request that opens a stream.
LISTEN_METHOD: Final = "subscriptions/listen"
#: Method of the first frame of every stream.
ACK_METHOD: Final = "notifications/subscriptions/acknowledged"
#: ``_meta`` key carrying the JSON-RPC id of the listen request on every frame.
SUBSCRIPTION_ID_KEY: Final = "io.modelcontextprotocol/subscriptionId"
#: Additive ``_meta`` namespace for this library's per-stream ``seq`` / ``dropped``.
LAUREN_META_KEY: Final = "lauren/listen"

#: ``notifications`` filter field -> list method it subscribes to.
LIST_FILTERS: Final = {
    "toolsListChanged": "tools/list",
    "promptsListChanged": "prompts/list",
    "resourcesListChanged": "resources/list",
}
RESOURCE_FILTER: Final = "resourceSubscriptions"

#: Longest resource URI accepted in a filter.
MAX_URI_LENGTH: Final = 2048
#: Largest accepted ``coalesceMs``.
MAX_COALESCE_MS: Final = 60_000

DropPolicy = Literal["drop_oldest", "close"]
EndReason = Literal[
    "disconnected",
    "server_shutdown",
    "idle_timeout",
    "overflow",
    "token_expired",
]


def list_notification_method(list_method: str) -> str:
    """``"tools/list"`` -> ``"notifications/tools/list_changed"``."""
    return f"notifications/{list_method.removesuffix('/list')}/list_changed"


def list_method_for_notification(method: str) -> str:
    """``"notifications/tools/list_changed"`` -> ``"tools/list"``."""
    return method.removeprefix("notifications/").removesuffix("_changed")


@dataclass(frozen=True, slots=True)
class ListenConfig:
    """Bounds and defaults for ``subscriptions/listen`` streams.

    Passed as ``McpServerModule.for_root(listen=ListenConfig(...))``.  Every field
    has a default, so ``ListenConfig()`` is the normal choice.
    """

    #: Frames buffered per stream before the drop policy applies.
    queue_frames: int = 256
    #: Hard byte ceiling of the buffered frames per stream.
    queue_bytes: int = 1_048_576
    #: ``"drop_oldest"`` keeps the newest frames; ``"close"`` ends the stream instead.
    drop_policy: DropPolicy = "drop_oldest"
    #: Most resource URIs one stream may subscribe to.
    max_subscriptions: int = 64
    #: Most streams open at once in this process; further requests get ``503``.
    max_streams: int = 1024
    #: Default merge window for repeated frames of one key (0 = no merging).
    coalesce_ms: int = 0
    #: A stream with no notification for this long is ended (``0`` disables).
    idle_timeout_s: float = 300.0
    #: Default for the ``snapshot`` request parameter.
    snapshot: bool = True
    #: SSE comment heartbeat interval, so proxies do not idle the stream out
    #: (``None`` disables).
    keep_alive_s: float | None = 15.0

    def __post_init__(self) -> None:
        for name in ("queue_frames", "queue_bytes", "max_subscriptions", "max_streams"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"ListenConfig.{name} must be an int >= 1, got {value!r}")
        if self.drop_policy not in ("drop_oldest", "close"):
            raise ValueError(
                f"ListenConfig.drop_policy must be 'drop_oldest' or 'close', got "
                f"{self.drop_policy!r}"
            )
        if (
            isinstance(self.coalesce_ms, bool)
            or not isinstance(self.coalesce_ms, int)
            or not 0 <= self.coalesce_ms <= MAX_COALESCE_MS
        ):
            raise ValueError(f"ListenConfig.coalesce_ms must be 0..{MAX_COALESCE_MS}")
        if self.idle_timeout_s < 0:
            raise ValueError("ListenConfig.idle_timeout_s must be >= 0")
        if self.keep_alive_s is not None and self.keep_alive_s <= 0:
            raise ValueError("ListenConfig.keep_alive_s must be positive or None")


@dataclass(frozen=True, slots=True)
class ChangeEvent:
    """One thing that changed: the unit the hub fans out."""

    #: ``"resource"`` (a resource's content) or ``"list"`` (a collection changed).
    kind: Literal["resource", "list"]
    #: The resource URI, or the list method (``"tools/list"``).
    key: str
    #: Notification params, without ``_meta``.
    payload: dict[str, Any] = field(default_factory=dict)

    @property
    def method(self) -> str:
        if self.kind == "resource":
            return "notifications/resources/updated"
        return list_notification_method(self.key)


@dataclass(frozen=True, slots=True)
class ListenFilter:
    """A validated ``notifications`` filter, reduced to what the server honours."""

    lists: frozenset[str]
    uris: tuple[str, ...]

    def acknowledged(self) -> dict[str, Any]:
        """The ``notifications`` object of the acknowledgment frame."""
        out: dict[str, Any] = {}
        for field_name, list_method in LIST_FILTERS.items():
            if list_method in self.lists:
                out[field_name] = True
        if self.uris:
            out[RESOURCE_FILTER] = list(self.uris)
        return out

    @property
    def empty(self) -> bool:
        return not self.lists and not self.uris


@dataclass(frozen=True, slots=True)
class StreamFrame:
    """One SSE event the transport writes: ``data`` under SSE ``event``."""

    data: str
    event: str = "message"


def parse_listen_params(
    params: dict[str, Any] | None,
    config: ListenConfig,
    supported: frozenset[str],
) -> tuple[ListenFilter, bool, int]:
    """Validate ``subscriptions/listen`` params.

    Returns ``(filter, snapshot, coalesce_ms)``.  *supported* names what this server
    can honour: list methods (``"tools/list"``) and, under ``"resources/subscribe"``,
    per-URI subscriptions.  Types the server does not support are dropped here, so
    the acknowledgment omits them as the spec requires; a malformed filter raises
    :class:`~lauren_mcp._server._dispatcher.McpInvalidParamsError`.
    """
    from lauren_mcp._server._dispatcher import McpInvalidParamsError  # noqa: PLC0415

    p = params or {}
    raw = p.get("notifications")
    if not isinstance(raw, dict):
        raise McpInvalidParamsError("notifications", "'notifications' must be an object")

    lists: set[str] = set()
    for field_name, list_method in LIST_FILTERS.items():
        value = raw.get(field_name)
        if value is None:
            continue
        if not isinstance(value, bool):
            raise McpInvalidParamsError(f"notifications.{field_name}", "must be a boolean")
        if value and list_method in supported:
            lists.add(list_method)

    uris: list[str] = []
    raw_uris = raw.get(RESOURCE_FILTER)
    if raw_uris is not None:
        if not isinstance(raw_uris, list):
            raise McpInvalidParamsError(
                f"notifications.{RESOURCE_FILTER}", "must be an array of strings"
            )
        for uri in raw_uris:
            if not isinstance(uri, str) or not uri or len(uri) > MAX_URI_LENGTH:
                raise McpInvalidParamsError(
                    f"notifications.{RESOURCE_FILTER}",
                    f"each entry must be a non-empty string of at most {MAX_URI_LENGTH} characters",
                )
            if uri not in uris:
                uris.append(uri)
        if len(uris) > config.max_subscriptions:
            raise McpInvalidParamsError(
                f"notifications.{RESOURCE_FILTER}",
                f"at most {config.max_subscriptions} resource subscriptions per stream",
            )
        if "resources/subscribe" not in supported:
            uris = []

    snapshot = p.get("snapshot", config.snapshot)
    if not isinstance(snapshot, bool):
        raise McpInvalidParamsError("snapshot", "must be a boolean")
    coalesce = p.get("coalesceMs", config.coalesce_ms)
    if (
        isinstance(coalesce, bool)
        or not isinstance(coalesce, int)
        or not 0 <= coalesce <= MAX_COALESCE_MS
    ):
        raise McpInvalidParamsError("coalesceMs", f"must be an integer 0..{MAX_COALESCE_MS}")
    return ListenFilter(frozenset(lists), tuple(uris)), snapshot, coalesce


class _Pending:
    """One undelivered frame; mutable so a newer change can merge into it."""

    __slots__ = ("cost", "event", "seq")

    def __init__(self, event: ChangeEvent, seq: int, cost: int) -> None:
        self.event = event
        self.seq = seq
        self.cost = cost


class ListenStream:
    """One open ``subscriptions/listen`` stream: a filter, a bounded queue, a lifecycle.

    Created by :meth:`SubscriptionHub.open`.  The transport iterates :meth:`frames`;
    leaving that iteration (a client disconnect included) unregisters the stream from
    the hub, which is what releases every server-side resource it held.
    """

    def __init__(
        self,
        hub: SubscriptionHub,
        *,
        ident: str | int,
        filt: ListenFilter,
        snapshot: bool,
        coalesce_ms: int,
        config: ListenConfig,
        expires_at: float | None = None,
    ) -> None:
        self._hub = hub
        self.ident = ident
        self.filter = filt
        self.config = config
        self.token = secrets.token_hex(8)
        self._snapshot = snapshot
        self._coalesce_s = coalesce_ms / 1000
        #: Epoch seconds at which the credential that opened the stream expires.
        self.expires_at = expires_at
        # Bounded storage; eviction and merging are done by hand around it so the byte
        # ceiling and the per-key merge map stay exact.
        self._queue: asyncio.Queue[_Pending] = asyncio.Queue(maxsize=config.queue_frames)
        self._bytes = 0
        self._by_key: dict[tuple[str, str], _Pending] = {}
        self._seq = 0
        self._dropped = 0
        self._wake = asyncio.Event()
        self._end: EndReason | None = None
        self._registered = False

    # -- producer side ------------------------------------------------------

    @property
    def closed(self) -> bool:
        return self._end is not None

    @property
    def end_reason(self) -> EndReason | None:
        return self._end

    @property
    def dropped(self) -> int:
        return self._dropped

    @property
    def queued_frames(self) -> int:
        return self._queue.qsize()

    @property
    def queued_bytes(self) -> int:
        return self._bytes

    def close(self, reason: EndReason) -> None:
        """End the stream (idempotent; the first reason wins)."""
        if self._end is None:
            self._end = reason
            self._wake.set()

    def offer(self, event: ChangeEvent) -> None:
        """Queue *event*.  Never awaits and never raises; the bounds are enforced here."""
        if self._end is not None:
            return
        self._seq += 1
        key = (event.kind, event.key)
        if self._coalesce_s > 0:
            pending = self._by_key.get(key)
            if pending is not None:
                # Same key still undelivered: merge, keeping the highest seq.  The
                # frames in between are not "dropped": the client re-reads the key once.
                pending.seq = self._seq
                return
        cost = 96 + len(event.key) + len(json.dumps(event.payload))
        policy = self.config.drop_policy
        while self._queue.full() or (self._bytes + cost > self.config.queue_bytes and self._bytes):
            if policy == "close":
                self._dropped += 1
                self.close("overflow")
                return
            self._evict_oldest()
        pending = _Pending(event, self._seq, cost)
        self._queue.put_nowait(pending)
        self._bytes += cost
        if self._coalesce_s > 0:
            self._by_key[key] = pending
        self._wake.set()

    def _evict_oldest(self) -> None:
        victim = self._queue.get_nowait()
        self._bytes -= victim.cost
        self._by_key.pop((victim.event.kind, victim.event.key), None)
        self._dropped += 1

    # -- consumer side ------------------------------------------------------

    def _frame(self, method: str, params: dict[str, Any], **extra: Any) -> StreamFrame:
        meta: dict[str, Any] = {SUBSCRIPTION_ID_KEY: self.ident}
        if extra:
            meta[LAUREN_META_KEY] = extra
        return StreamFrame(
            json.dumps({"jsonrpc": "2.0", "method": method, "params": {"_meta": meta, **params}})
        )

    def _render(self, pending: _Pending) -> StreamFrame:
        extra: dict[str, Any] = {"seq": pending.seq}
        if self._dropped:
            extra["dropped"] = self._dropped
        return self._frame(pending.event.method, pending.event.payload, **extra)

    def _opening_frames(self) -> list[StreamFrame]:
        """The acknowledgment, then (``snapshot``) one synthetic change per honoured key."""
        frames = [self._frame(ACK_METHOD, {"notifications": self.filter.acknowledged()})]
        if self._snapshot:
            events = [ChangeEvent("list", m) for m in sorted(self.filter.lists)]
            events += [ChangeEvent("resource", u, {"uri": u}) for u in self.filter.uris]
            for event in events:
                self._seq += 1
                frames.append(
                    self._frame(event.method, event.payload, seq=self._seq, snapshot=True)
                )
        return frames

    def _closing_frames(self) -> list[StreamFrame]:
        reason = self._end
        out: list[StreamFrame] = []
        if reason == "server_shutdown":
            # A server-initiated, graceful end answers the request (spec: SHOULD).
            out.append(
                StreamFrame(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": self.ident,
                            "result": {
                                "resultType": "complete",
                                "_meta": {SUBSCRIPTION_ID_KEY: self.ident},
                            },
                        }
                    )
                )
            )
        if reason in ("server_shutdown", "idle_timeout", "overflow", "token_expired"):
            # Informational only: a client that ignores unknown event names sees EOF,
            # and a stream that ends without a result is an unexpected disconnect, which
            # is the signal to reconnect.
            body: dict[str, Any] = {"reason": reason}
            if reason == "idle_timeout":
                body["retryAfterMs"] = 0
            if reason == "overflow":
                body["dropped"] = self._dropped
            out.append(StreamFrame(json.dumps(body), event="end"))
        return out

    def _next_timeout(self, last_activity: float) -> float | None:
        """Seconds until the earliest deadline (idle, token expiry), or ``None``."""
        deadlines: list[float] = []
        if self.config.idle_timeout_s > 0:
            deadlines.append(last_activity + self.config.idle_timeout_s - time.monotonic())
        if self.expires_at is not None:
            deadlines.append(self.expires_at - time.time())
        return max(min(deadlines), 0.0) if deadlines else None

    async def frames(self) -> AsyncGenerator[StreamFrame, None]:
        """Yield the stream's frames; unregisters from the hub when iteration ends.

        The stream is registered on first iteration, not on construction: a response
        that is never written (the client left before the first byte) then never
        registers, so it can never leak.
        """
        self._hub._register(self)
        self._registered = True
        try:
            for frame in self._opening_frames():
                yield frame
            last_activity = time.monotonic()
            while True:
                while not self._queue.empty():
                    if self._coalesce_s > 0:
                        # Let same-key changes arriving in the window merge first.
                        await asyncio.sleep(self._coalesce_s)
                    pending = self._queue.get_nowait()
                    self._bytes -= pending.cost
                    self._by_key.pop((pending.event.kind, pending.event.key), None)
                    last_activity = time.monotonic()
                    yield self._render(pending)
                if self._end is not None:
                    break
                self._wake.clear()
                if not self._queue.empty() or self._end is not None:
                    continue
                timeout = self._next_timeout(last_activity)
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout)
                except TimeoutError:
                    if self.expires_at is not None and time.time() >= self.expires_at:
                        self.close("token_expired")
                    elif time.monotonic() - last_activity >= self.config.idle_timeout_s > 0:
                        self.close("idle_timeout")
            for frame in self._closing_frames():
                yield frame
        finally:
            self._hub._unregister(self)
            self._registered = False


#: Sends one serialised JSON-RPC payload to a single connected legacy client.
SendFn = Callable[[str], Awaitable[None]]


@injectable(scope=Scope.SINGLETON)
class SubscriptionHub:
    """SINGLETON: the one registry of who is told about which change.

    Two kinds of sink hang off it: the legacy per-connection subscribers
    (``resources/subscribe``, moved here from the old manager) and the modern
    :class:`ListenStream` streams.  :meth:`publish` reaches both, so no path notifies
    one kind without the other.

    State is per process, like every other server singleton here: with several worker
    processes, a change raised in one never reaches a listener on another.
    """

    def __init__(self) -> None:
        self.config = ListenConfig()
        self._streams: dict[str, ListenStream] = {}
        self._by_resource: dict[str, set[str]] = {}
        self._by_list: dict[str, set[str]] = {}
        self._seq = 0
        # Legacy sink: uri -> {session_key -> send_fn}, plus URI-scoped locks that keep
        # concurrent updates of one URI in order.  The integer counts callers waiting
        # on or holding each lock.
        self._legacy: dict[str, dict[str, SendFn]] = {}
        self._notification_locks: dict[str, tuple[asyncio.Lock, int]] = {}

    # -- listen streams -----------------------------------------------------

    def configure(self, config: ListenConfig) -> None:
        self.config = config

    @property
    def seq(self) -> int:
        """Number of changes published so far (a monotonic freshness stamp)."""
        return self._seq

    @property
    def stream_count(self) -> int:
        return len(self._streams)

    def at_capacity(self) -> bool:
        return len(self._streams) >= self.config.max_streams

    def open(
        self,
        ident: str | int,
        filt: ListenFilter,
        *,
        snapshot: bool | None = None,
        coalesce_ms: int | None = None,
        expires_at: float | None = None,
    ) -> ListenStream:
        """Build (but do not yet register) a stream; it registers when iterated."""
        return ListenStream(
            self,
            ident=ident,
            filt=filt,
            snapshot=self.config.snapshot if snapshot is None else snapshot,
            coalesce_ms=self.config.coalesce_ms if coalesce_ms is None else coalesce_ms,
            config=self.config,
            expires_at=expires_at,
        )

    def _register(self, stream: ListenStream) -> None:
        self._streams[stream.token] = stream
        for uri in stream.filter.uris:
            self._by_resource.setdefault(uri, set()).add(stream.token)
        for method in stream.filter.lists:
            self._by_list.setdefault(method, set()).add(stream.token)

    def _unregister(self, stream: ListenStream) -> None:
        if self._streams.pop(stream.token, None) is None:
            return
        for index, keys in (
            (self._by_resource, stream.filter.uris),
            (self._by_list, stream.filter.lists),
        ):
            for key in keys:
                tokens = index.get(key)
                if tokens is not None:
                    tokens.discard(stream.token)
                    if not tokens:
                        del index[key]

    def close_all(self, reason: EndReason = "server_shutdown") -> int:
        """End every open stream (server shutdown); returns how many were open."""
        streams = list(self._streams.values())
        for stream in streams:
            stream.close(reason)
        return len(streams)

    def publish_nowait(self, event: ChangeEvent) -> int:
        """Offer *event* to every listener that asked for it; returns how many.

        Synchronous on purpose: no await inside means per-stream queue order equals
        publish order, with no lock.
        """
        self._seq += 1
        index = self._by_resource if event.kind == "resource" else self._by_list
        count = 0
        for token in tuple(index.get(event.key, ())):
            stream = self._streams.get(token)
            if stream is not None:
                stream.offer(event)
                count += 1
        return count

    async def publish(self, event: ChangeEvent) -> int:
        """Publish *event* to listen streams and, for a resource, legacy subscribers."""
        self.publish_nowait(event)
        if event.kind == "resource":
            await self._fan_out_legacy(event.key)
        return self._seq

    # -- legacy sink --------------------------------------------------------

    def subscribe_legacy(self, uri: str, session_key: str, send_fn: SendFn) -> None:
        self._legacy.setdefault(uri, {})[session_key] = send_fn

    def unsubscribe_legacy(self, uri: str, session_key: str) -> None:
        uri_subs = self._legacy.get(uri)
        if uri_subs is not None:
            uri_subs.pop(session_key, None)
            if not uri_subs:
                del self._legacy[uri]

    def unsubscribe_all_legacy(self, session_key: str) -> None:
        empty: list[str] = []
        for uri, subs in self._legacy.items():
            subs.pop(session_key, None)
            if not subs:
                empty.append(uri)
        for uri in empty:
            del self._legacy[uri]

    def legacy_subscribers(self, uri: str) -> dict[str, SendFn]:
        return dict(self._legacy.get(uri, {}))

    @property
    def legacy_count(self) -> int:
        return sum(len(v) for v in self._legacy.values())

    async def _fan_out_legacy(self, uri: str) -> None:
        """Notify each legacy subscriber once, preserving same-URI call order.

        Byte-identical to what the legacy notifier always sent.  Delivery is
        best-effort: failed sends are logged and not retried.  Concurrent updates of
        one URI are serialised; different URIs may be delivered concurrently.
        """
        if not self._legacy.get(uri):
            return

        lock, users = self._notification_locks.get(uri, (asyncio.Lock(), 0))
        self._notification_locks[uri] = (lock, users + 1)
        try:
            async with lock:
                # Snapshot after acquiring the lock so a completed unsubscribe is
                # respected by updates waiting behind this one.
                subscribers = list(self._legacy.get(uri, {}).values())
                if not subscribers:
                    return

                payload = json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "method": "notifications/resources/updated",
                        "params": {"uri": uri},
                    }
                )
                results = await asyncio.gather(
                    *(fn(payload) for fn in subscribers),
                    return_exceptions=True,
                )
                for result in results:
                    if isinstance(result, Exception):
                        _logger.warning("ResourceSubscription: send failed — %s", result)
        finally:
            current_lock, current_users = self._notification_locks[uri]
            if current_users == 1 and uri not in self._legacy:
                del self._notification_locks[uri]
            else:
                self._notification_locks[uri] = (current_lock, current_users - 1)
