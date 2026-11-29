"""Client-side driver for Multi Round-Trip Requests (``resultType: "input_required"``).

``tools/call`` on a ``2026-07-28`` server may *return* a request for input instead of
a result.  :func:`call_tool_with_mrtr` hides that loop: it answers each round with a
user-supplied callback and re-sends the call, echoing ``requestState`` verbatim (the
client MUST NOT inspect or alter it), until a final result arrives or ``max_rounds``
is exhausted.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from ._protocol import McpClientProtocol

#: Receives ``(key, request)`` where *request* is the ``{"method", "params"}`` object
#: from ``inputRequests`` and returns the response object for that key, exactly as it
#: goes on the wire (an ``ElicitResult`` such as ``{"action": "accept", "content": {...}}``
#: or a ``CreateMessageResult``).
InputHandler = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]

RESULT_TYPE_INPUT_REQUIRED = "input_required"


class McpMrtrRoundLimit(RuntimeError):
    """The server kept asking for input past ``max_rounds`` round trips."""


async def call_tool_with_mrtr(
    client: McpClientProtocol,
    name: str,
    arguments: dict[str, Any] | None = None,
    *,
    on_input: InputHandler,
    max_rounds: int = 4,
) -> Any:
    """Call a tool and drive ``input_required`` round trips until it completes.

    Parameters
    ----------
    on_input:
        Answers one input request (see :data:`InputHandler`).  It is awaited once per
        key per round.
    max_rounds:
        Hard cap on the number of ``tools/call`` requests sent (default 4).  A buggy
        handler against a server that always asks again would otherwise loop forever;
        :class:`McpMrtrRoundLimit` is raised instead.

    Returns the final result untouched (a ``complete`` result, or a legacy result).
    """
    if max_rounds < 1:
        raise ValueError("max_rounds must be >= 1")
    request_state: str | None = None
    input_responses: dict[str, Any] | None = None
    for _ in range(max_rounds):
        result = await client.call_tool(
            name,
            arguments,
            request_state=request_state,
            input_responses=input_responses,
        )
        if not (
            isinstance(result, dict) and result.get("resultType") == RESULT_TYPE_INPUT_REQUIRED
        ):
            return result
        requests = result.get("inputRequests") or {}
        input_responses = {key: await on_input(key, req) for key, req in requests.items()}
        # Echo the opaque state exactly; send none when the server sent none.
        request_state = result.get("requestState")
    raise McpMrtrRoundLimit(f"{name} exceeded max_rounds={max_rounds}")
