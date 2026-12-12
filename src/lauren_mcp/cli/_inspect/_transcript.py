"""A frame recorder for ``--transcript``.

There is no observation seam in ``_client``, and adding one to the transports would
be a public-surface change this PRD does not own. Instead the recorder **wraps the
client object's two frame methods** for the duration of an inspection, so it sees
exactly what crosses the wire without touching the library.
"""

from __future__ import annotations

import contextlib
import json
import time
from typing import Any

__all__ = ["FrameRecorder", "redact"]

#: Header and claim names whose values must never be printed.
_SENSITIVE = frozenset(
    {
        "authorization",
        "cookie",
        "mcp-session-id",
        "proxy-authorization",
        "access_token",
        "refresh_token",
        "client_secret",
        "token",
        "id_token",
    }
)


def redact(value: Any) -> Any:
    """Replace sensitive header/claim values with ``<redacted>``, recursively."""
    if isinstance(value, dict):
        return {
            key: "<redacted>" if str(key).lower() in _SENSITIVE else redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


class FrameRecorder:
    """Record outgoing and incoming frames with direction and relative time."""

    def __init__(self, client: Any) -> None:
        self._client = client
        self._frames: list[dict[str, Any]] = []
        self._started = time.monotonic()
        self._restore: list[tuple[Any, str, Any]] = []

    def __enter__(self) -> FrameRecorder:
        self._patch("_send_raw", "out")
        self._patch("_dispatch_message", "in")
        return self

    def __exit__(self, *exc: Any) -> None:
        for owner, name, _original in self._restore:
            # The wrapper was set as an *instance* attribute; deleting it lets the
            # class attribute show through again, which is the true restoration.
            with contextlib.suppress(AttributeError):
                delattr(owner, name)
        self._restore.clear()

    def _patch(self, method: str, direction: str) -> None:
        owner = self._client
        original = getattr(owner, method, None)
        if original is None:
            return
        import functools  # noqa: PLC0415

        if method == "_send_raw":

            @functools.wraps(original)
            async def _send(obj: dict[str, Any]) -> None:
                self._record(direction, obj)
                await original(obj)

            setattr(owner, method, _send)
        else:

            @functools.wraps(original)
            def _dispatch(raw: str) -> None:
                try:
                    payload = json.loads(raw)
                except ValueError:
                    payload = raw
                self._record(direction, payload)
                original(raw)

            setattr(owner, method, _dispatch)
        self._restore.append((owner, method, original))

    def _record(self, direction: str, payload: Any) -> None:
        self._frames.append(
            {
                "dir": direction,
                "t_ms": round((time.monotonic() - self._started) * 1000, 1),
                "frame": redact(payload),
            }
        )

    @property
    def frames(self) -> list[dict[str, Any]]:
        return list(self._frames)
