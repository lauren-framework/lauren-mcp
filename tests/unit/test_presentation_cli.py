"""`lmcp inspect --presentation` reports bytes, tokens and a digest."""

from __future__ import annotations

import json

import pytest

pytest.importorskip("typer")
from typer.testing import CliRunner  # noqa: E402

from lauren_mcp.cli import app  # noqa: E402

runner = CliRunner()
_SERVER = "examples/filesystem/server.py"


def test_presentation_prints_bytes_tokens_and_digest() -> None:
    result = runner.invoke(app, ["inspect", _SERVER, "--presentation"])
    assert result.exit_code == 0, result.output
    assert "est_tokens" in result.output or "tools/list total" in result.output
    assert "sha256:" in result.output
    assert "chars/3.6" in result.output


def test_presentation_json_has_per_tool_bytes() -> None:
    result = runner.invoke(app, ["inspect", _SERVER, "--presentation", "--json"])
    assert result.exit_code == 0, result.output
    doc = json.loads(result.output)
    assert doc["tools"]
    assert all("bytes" in row for row in doc["tools"])
    assert doc["digest"].startswith("sha256:")


def test_compact_is_smaller_than_full() -> None:
    full = json.loads(runner.invoke(app, ["inspect", _SERVER, "--presentation", "--json"]).output)
    compact = json.loads(
        runner.invoke(
            app, ["inspect", _SERVER, "--presentation", "--json", "--mode", "compact"]
        ).output
    )
    assert compact["total_bytes"] < full["total_bytes"]
