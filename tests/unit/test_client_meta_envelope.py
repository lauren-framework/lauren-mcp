"""The client stamps the modern per-request ``_meta`` envelope, and nothing else."""

from __future__ import annotations

from typing import Any

from lauren_mcp._client._base_remote import _McpBaseRemoteClient
from lauren_mcp._client._features import _ClientFeaturesMixin
from lauren_mcp._client._protocol import McpClientProtocol
from lauren_mcp._mcp_version import MODERN
from lauren_mcp._types import Implementation, Root


class _Recorder(_McpBaseRemoteClient):
    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.frames: list[dict[str, Any]] = []
        self.reply: Any = {}

    async def _send_raw(self, obj: dict[str, Any]) -> None:
        self.frames.append(obj)
        fut = self._pending.get(obj.get("id"))
        if fut is not None and not fut.done():
            fut.set_result(self.reply)

    async def _start_connection(self) -> None: pass
    async def _close_connection(self) -> None: pass
    async def connect(self) -> None: pass
    async def close(self) -> None: pass


async def test_legacy_request_has_no_meta() -> None:
    client = _Recorder()
    await client._request("tools/list", {})
    assert client.frames[-1]["params"] == {}


async def test_modern_request_carries_the_envelope() -> None:
    client = _Recorder(era="modern")
    client._negotiated_protocol_version = MODERN
    await client._request("tools/list", {})
    meta = client.frames[-1]["params"]["_meta"]
    assert meta["io.modelcontextprotocol/protocolVersion"] == MODERN
    assert meta["io.modelcontextprotocol/clientInfo"]["name"]


async def test_modern_request_with_no_params_still_gets_the_envelope() -> None:
    client = _Recorder(era="modern")
    client._negotiated_protocol_version = MODERN
    await client._request("ping")
    assert "params" in client.frames[-1]
    assert "_meta" in client.frames[-1]["params"]


async def test_caller_meta_is_preserved_but_cannot_spoof_the_revision() -> None:
    client = _Recorder(era="modern")
    client._negotiated_protocol_version = MODERN
    await client._request(
        "tools/call",
        {"_meta": {"io.modelcontextprotocol/protocolVersion": "1999-01-01", "x": 1}},
    )
    meta = client.frames[-1]["params"]["_meta"]
    assert meta["io.modelcontextprotocol/protocolVersion"] == MODERN
    assert meta["x"] == 1


async def test_client_capabilities_ride_in_the_envelope() -> None:
    client = _Recorder(era="modern", roots=[Root(uri="file:///tmp")])
    client._negotiated_protocol_version = MODERN
    await client._request("tools/list", {})
    meta = client.frames[-1]["params"]["_meta"]
    assert meta["io.modelcontextprotocol/clientCapabilities"]["roots"]["listChanged"] is False
