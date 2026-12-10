"""Era handling against a real subprocess server: legacy default, probe, discovery."""

from __future__ import annotations

import os
import sys

import pytest

from lauren_mcp import McpEraMismatch, McpServer

#: A server that speaks only the legacy era: ``server/discover`` is unknown to it.
_SERVER = """
import sys, json

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        msg = json.loads(line)
    except Exception:
        continue
    method = msg.get("method")
    ident = msg.get("id")
    def send(obj):
        print(json.dumps(obj), flush=True)
    if method == "server/discover":
        send({"jsonrpc": "2.0", "id": ident,
              "error": {"code": -32601, "message": "Method not found"}})
    elif method == "initialize":
        send({"jsonrpc": "2.0", "id": ident, "result": {
            "protocolVersion": "2025-11-25",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "legacy-only", "version": "1.0.0"},
        }})
    elif method == "notifications/initialized":
        pass
    elif method == "tools/list":
        send({"jsonrpc": "2.0", "id": ident, "result": {"tools": []}})
"""


@pytest.fixture()
def legacy_server(tmp_path: "os.PathLike[str]") -> list[str]:
    import pathlib

    script = pathlib.Path(tmp_path) / "legacy_server.py"
    script.write_text(_SERVER)
    return [sys.executable, str(script)]


async def test_default_era_sends_no_probe_and_completes(
    legacy_server: list[str],
) -> None:
    client = McpServer.stdio(legacy_server, max_retries=0)
    await client.connect()
    try:
        assert await client.list_tools() == []
    finally:
        await client.close()
    assert client.era == "legacy"
    assert client.negotiated_era == "legacy"


async def test_auto_falls_back_to_the_legacy_handshake(legacy_server: list[str]) -> None:
    client = McpServer.stdio(legacy_server, max_retries=0, era="auto", discover_timeout=1.0)
    await client.connect()
    try:
        assert await client.list_tools() == []
        assert client.negotiated_era == "legacy"
    finally:
        await client.close()


async def test_modern_fails_fast_on_a_legacy_server(legacy_server: list[str]) -> None:
    client = McpServer.stdio(legacy_server, max_retries=0, era="modern", discover_timeout=1.0)
    with pytest.raises(McpEraMismatch):
        await client.connect()


async def test_protocol_version_is_validated(legacy_server: list[str]) -> None:
    with pytest.raises(ValueError, match="unsupported protocol_version"):
        McpServer.stdio(legacy_server, max_retries=0, protocol_version="2027-13-01")
