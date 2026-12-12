"""Each host's emitter produces that host's key, transport block and format."""

from __future__ import annotations

import json

from lauren_mcp._host_emit import render
from lauren_mcp._hosts import get

SPEC = "/abs/server.py"


def test_vscode_uses_servers_and_explicit_type() -> None:
    doc = json.loads(render(get("vscode"), SPEC).text)
    assert "servers" in doc and "mcpServers" not in doc
    assert doc["servers"]["filesystem"]["type"] == "stdio"


def test_zed_uses_context_servers_with_source_custom() -> None:
    doc = json.loads(render(get("zed"), SPEC).text)
    assert doc["context_servers"]["filesystem"]["source"] == "custom"


def test_gemini_remote_key_is_http_url() -> None:
    doc = json.loads(render(get("gemini-cli"), SPEC, transport="http").text)
    assert "httpUrl" in doc["mcpServers"]["filesystem"]
    assert "url" not in doc["mcpServers"]["filesystem"]


def test_devin_remote_key_is_url() -> None:
    doc = json.loads(render(get("devin"), SPEC, transport="http").text)
    assert doc["mcpServers"]["filesystem"]["url"].startswith("http")


def test_continue_is_yaml_not_json() -> None:
    import pytest

    out = render(get("continue"), SPEC)
    assert out.fmt == "yaml"
    assert out.text.startswith("mcpServers:")
    with pytest.raises(json.JSONDecodeError):
        json.loads(out.text)


def test_chatgpt_is_a_sheet_naming_streamable_http() -> None:
    out = render(get("chatgpt"), SPEC)
    assert out.path is None
    assert out.fmt == "markdown"
    assert "Streamable HTTP" in out.text


def test_suppressed_capabilities_are_noted() -> None:
    out = render(get("devin"), SPEC)
    assert any("resources" in n for n in out.notes)
