"""The transcript redacts credential-bearing fields, in both directions."""
from __future__ import annotations

import pytest

pytest.importorskip("typer")
from lauren_mcp.cli._inspect._transcript import FrameRecorder, redact


def test_headers_are_redacted_but_shape_is_kept() -> None:
    frame = {
        "jsonrpc": "2.0", "method": "tools/call", "id": 1,
        "params": {"_meta": {"authorization": "Bearer secret", "traceparent": "00-abc-def-01"}},
    }
    out = redact(frame)
    assert out["params"]["_meta"]["authorization"] == "<redacted>"
    assert out["params"]["_meta"]["traceparent"] == "00-abc-def-01"
    assert out["method"] == "tools/call"


def test_session_header_and_tokens_are_redacted() -> None:
    out = redact({"headers": {"mcp-session-id": "abc", "cookie": "s=1",
                              "authorization": "Bearer x", "accept": "application/json"}})
    h = out["headers"]
    assert h["mcp-session-id"] == "<redacted>"
    assert h["cookie"] == "<redacted>"
    assert h["authorization"] == "<redacted>"
    assert h["accept"] == "application/json"


def test_recorder_redacts_both_directions() -> None:
    class C:
        async def _send_raw(self, obj): ...
        def _dispatch_message(self, raw): ...

    c = C()
    with FrameRecorder(c) as rec:
        import asyncio
        asyncio.run(c._send_raw({"jsonrpc": "2.0", "id": 1, "method": "x",
                                 "params": {"authorization": "Bearer s"}}))
        c._dispatch_message('{"jsonrpc": "2.0", "id": 1, "result": {"authorization": "Bearer s"}}')
    assert [f["dir"] for f in rec.frames] == ["out", "in"]
    assert rec.frames[0]["frame"]["params"]["authorization"] == "<redacted>"
    assert rec.frames[1]["frame"]["result"]["authorization"] == "<redacted>"
