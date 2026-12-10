"""Every in-tree transport presents the same ``McpClientProtocol`` surface."""

from __future__ import annotations

import inspect

import pytest

from lauren_mcp import McpClientProtocol

_HTTPX = pytest.importorskip("httpx")
_WS = pytest.importorskip("websockets")


def _transports() -> list[type]:
    from lauren_mcp._client._sse import McpHttpSseClient
    from lauren_mcp._client._stdio import McpStdioClient
    from lauren_mcp._client._streamable import McpStreamableHttpClient
    from lauren_mcp._client._ws import McpWebSocketClient

    return [McpStdioClient, McpWebSocketClient, McpHttpSseClient, McpStreamableHttpClient]


@pytest.mark.parametrize("cls", _transports(), ids=lambda c: c.__name__)
def test_transport_implements_the_protocol(cls: type) -> None:
    assert issubclass(cls, McpClientProtocol)


@pytest.mark.parametrize("cls", _transports(), ids=lambda c: c.__name__)
def test_transport_overrides_cancel_and_discover(cls: type) -> None:
    # ``cancel`` may be inherited from the ABC, but ``discover`` must reach the
    # transport's own request path, or a probe would never hit the wire.
    assert cls.discover is not McpClientProtocol.discover
    assert inspect.iscoroutinefunction(cls.discover)


@pytest.mark.parametrize("cls", _transports(), ids=lambda c: c.__name__)
def test_transport_exposes_era_surface(cls: type) -> None:
    assert hasattr(cls, "era")
    assert hasattr(cls, "negotiated_era")
    assert hasattr(cls, "cancel")
