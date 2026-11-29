"""The adapter starts real targets and leaves no process behind."""

from __future__ import annotations

import json
import socket
import subprocess

import pytest

from tests.conformance import harness
from tests.conformance.conftest import needs_net


def _orphans() -> list[str]:
    out = subprocess.run(  # noqa: S603
        ["pgrep", "-f", f"{harness.MODULE} --transport"],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    ).stdout.split()
    # Ignore the pgrep process's own shell, which cannot match a real server.
    return [pid for pid in out if pid.isdigit()]


def test_harness_stdio_target_command_shape() -> None:
    with harness.stdio_target() as target:
        assert target.transport == "stdio"
        assert target.suite_args()[0] == "--command"
        assert target.suite_args()[1].endswith("-m tests.conformance._serve --transport stdio")


def test_harness_stdio_roundtrip() -> None:
    proc = harness.spawn_stdio()
    try:
        assert proc.stdin is not None and proc.stdout is not None
        msg = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "t", "version": "0"},
            },
        }
        proc.stdin.write(json.dumps(msg).encode() + b"\n")
        proc.stdin.flush()
        reply = json.loads(proc.stdout.readline())
        assert reply["result"]["protocolVersion"] == "2025-06-18"
    finally:
        harness.stop(proc)


def test_harness_http_target_binds_port_and_leaves_no_orphans() -> None:
    before = set(_orphans())
    with harness.http_target() as target:
        assert target.url is not None and target.suite_args() == ["--url", target.url]
        port = int(target.url.rsplit(":", 1)[1].split("/")[0])
        with socket.create_connection(("127.0.0.1", port), timeout=2):
            pass
    assert set(_orphans()) <= before


def test_harness_wait_port_times_out_instead_of_hanging() -> None:
    port = harness.free_port()
    with pytest.raises(TimeoutError):
        harness.wait_port(port, timeout=0.5)


@needs_net
@pytest.mark.network
def test_harness_official_suite_roundtrip() -> None:
    from tests.conformance import _official

    with harness.http_target() as target:
        assert target.url is not None
        rc, results, _ = _official.run_server_suite(target.url)
    assert rc == 0, "official suite disagrees with official-expected-failures.yml"
    assert results
