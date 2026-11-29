"""A tiny in-process HTTP fake built on ``httpx.MockTransport`` (no ``respx`` needed)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx

Handler = Callable[[httpx.Request], httpx.Response]


class FakeHttp:
    """Routes ``httpx`` requests to handlers and records every request made."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self._routes: dict[tuple[str, str], Handler] = {}

    def on(self, method: str, url: str, response: httpx.Response | Handler) -> None:
        handler: Handler = (
            (lambda _r: response) if isinstance(response, httpx.Response) else response
        )
        self._routes[(method.upper(), url)] = handler

    def hosts(self) -> set[str]:
        return {r.url.host for r in self.requests}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        handler = self._routes.get((request.method, str(request.url)))
        if handler is None:
            raise httpx.ConnectError(f"unrouted {request.method} {request.url}", request=request)
        return handler(request)


def install(monkeypatch: Any, fake: FakeHttp) -> None:
    """Make every ``httpx.AsyncClient`` created from now on talk to *fake*."""
    real = httpx.AsyncClient

    def factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(fake)
        return real(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)
