"""Per-URI subscription manager for resources/subscribe notifications.

The manager is the *legacy* face of the change registry: it keeps the four methods
``resources/subscribe`` always had, but the state and the fan-out live on the
:class:`~lauren_mcp._server._listen.SubscriptionHub`, shared with
``subscriptions/listen`` streams.  :meth:`notify_updated` publishes to the hub, so one
call reaches legacy subscribers and modern listeners alike, and the bytes a legacy
subscriber receives are unchanged.
"""

from __future__ import annotations

from lauren import Scope, injectable

from lauren_mcp._server._listen import ChangeEvent, SendFn, SubscriptionHub

__all__ = ["ResourceSubscriptionManager", "SendFn"]


@injectable(scope=Scope.SINGLETON)
class ResourceSubscriptionManager:
    """SINGLETON that tracks per-URI subscriptions and broadcasts update events.

    Session keys are opaque ``TransportBinding.subscription_key`` values:
    connection-registry keys for WebSocket and protocol session IDs for HTTP.

    Under DI the shared :class:`SubscriptionHub` is injected; constructed by hand
    (``ResourceSubscriptionManager()``) it owns a private hub.
    """

    def __init__(self, hub: SubscriptionHub | None = None) -> None:
        self._hub = hub if hub is not None else SubscriptionHub()

    @property
    def hub(self) -> SubscriptionHub:
        return self._hub

    def use_hub(self, hub: SubscriptionHub) -> None:
        """Adopt *hub* as the one registry, carrying over any subscriptions already made.

        The module registrar calls this with the DI singleton, so the manager a server
        class was handed and the hub the transports read are the same object however
        the manager was constructed.
        """
        old = self._hub
        if old is hub:
            return
        for uri, subscribers in old._legacy.items():
            for key, send in subscribers.items():
                hub.subscribe_legacy(uri, key, send)
        old._legacy.clear()
        self._hub = hub

    def subscribe(self, uri: str, session_key: str, send_fn: SendFn) -> None:
        """Register *send_fn* as the delivery channel for *session_key* on *uri*."""
        self._hub.subscribe_legacy(uri, session_key, send_fn)

    def unsubscribe(self, uri: str, session_key: str) -> None:
        """Remove one subscription.  No-op if not present."""
        self._hub.unsubscribe_legacy(uri, session_key)

    def unsubscribe_all(self, session_key: str) -> None:
        """Remove all subscriptions for *session_key* (called on disconnect)."""
        self._hub.unsubscribe_all_legacy(session_key)

    def get_subscribers(self, uri: str) -> dict[str, SendFn]:
        """Return a snapshot of subscribers for *uri*."""
        return self._hub.legacy_subscribers(uri)

    async def notify_updated(self, uri: str) -> None:
        """Tell every legacy subscriber and every ``subscriptions/listen`` stream.

        Delivery is best-effort: failed sends are logged and are not retried.
        Concurrent updates for the same URI are serialized; updates for
        different URIs may be delivered concurrently.
        """
        await self._hub.publish(ChangeEvent("resource", uri, {"uri": uri}))

    @property
    def subscription_count(self) -> int:
        """Total number of active legacy subscriptions across all URIs."""
        return self._hub.legacy_count
