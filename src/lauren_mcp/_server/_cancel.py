"""Cancellation wire contract: ``notifications/cancelled`` and its legacy alias.

This module is the single place that knows the method names.  The transports
call :func:`is_cancel_notification` / :func:`handle_cancel`; they never compare
method strings themselves.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from lauren_mcp._server._dispatcher import McpDispatcher

logger = logging.getLogger(__name__)

#: The MCP spec method (present since ``schema/2024-11-05``).
CANCEL_METHOD = "notifications/cancelled"
#: LSP-style name accepted as an alias for one minor release (params use ``id``).
LEGACY_CANCEL_METHOD = "$/cancelRequest"
#: Methods the spec forbids cancelling.
UNCANCELLABLE_METHODS = frozenset({"initialize"})


def is_cancel_notification(method: str) -> bool:
    """Return ``True`` for the spec method or the legacy alias."""
    return method in (CANCEL_METHOD, LEGACY_CANCEL_METHOD)


def cancel_request_id(params: Any) -> str | int | None:
    """Extract the target id: ``requestId`` (spec), falling back to ``id`` (alias)."""
    if not isinstance(params, dict):
        return None
    request_id: object = params.get("requestId", params.get("id"))
    if isinstance(request_id, bool) or not isinstance(request_id, (str, int)):
        return None
    return request_id


def handle_cancel(
    dispatcher: McpDispatcher,
    method: str,
    params: Any,
    *,
    connection: str | None = None,
) -> bool:
    """Apply a cancellation notification.

    Never writes to the wire: a notification has no response, and the
    cancelled request's own response is suppressed by the transport.
    *connection* is the connection the notification arrived on
    (``TransportBinding.subscription_key``); only a request in flight on that same
    connection is eligible, because request ids are chosen by the peer.

    Returns ``True`` if an in-flight request was cancelled.
    """
    if method == LEGACY_CANCEL_METHOD:
        logger.warning(
            "%s is not an MCP method (it is an LSP name); send %s instead.",
            LEGACY_CANCEL_METHOD,
            CANCEL_METHOD,
        )
    request_id = cancel_request_id(params)
    if request_id is None:
        return False
    reason = params.get("reason") if isinstance(params, dict) else None
    cancelled = dispatcher.cancel(
        request_id,
        reason=reason if isinstance(reason, str) else None,
        connection=connection,
    )
    if not cancelled:
        logger.debug("%s: no cancellable in-flight request for id=%r", method, request_id)
    return cancelled
