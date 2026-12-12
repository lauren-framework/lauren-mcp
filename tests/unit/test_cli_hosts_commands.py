"""`lmcp hosts` lists the profiles we have evidence for, and nothing else."""

from __future__ import annotations

import json

import pytest

pytest.importorskip("typer")
from typer.testing import CliRunner  # noqa: E402

from lauren_mcp._hosts import HOST_PROFILES  # noqa: E402
from lauren_mcp.cli import app  # noqa: E402

runner = CliRunner()


def test_lists_every_profile_once() -> None:
    result = runner.invoke(app, ["hosts"])
    assert result.exit_code == 0, result.output
    for host_id in HOST_PROFILES:
        assert host_id in result.output


def test_no_unprofiled_host_is_listed_by_default() -> None:
    """jetbrains has no profile; printing it would read as an eleventh row."""
    result = runner.invoke(app, ["hosts"])
    assert "jetbrains" not in result.output


def test_include_unverified_names_the_known_gap() -> None:
    result = runner.invoke(app, ["hosts", "--include-unverified"])
    assert result.exit_code == 0, result.output
    assert "jetbrains" in result.output


def test_json_is_the_registry() -> None:
    result = runner.invoke(app, ["hosts", "--json"])
    assert result.exit_code == 0, result.output
    doc = json.loads(result.output)
    assert isinstance(doc, list)
    # Order is the CLI's business; the set of ids is the contract.
    assert {row["id"] for row in doc} == set(HOST_PROFILES)
