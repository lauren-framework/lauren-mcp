"""`lmcp hosts` and `lmcp init` against the real CLI app."""

from __future__ import annotations

import json

import pytest

pytest.importorskip("typer")
from typer.testing import CliRunner  # noqa: E402

from lauren_mcp.cli import app  # noqa: E402

runner = CliRunner()


def test_hosts_lists_ten_and_never_a_jetbrains_row() -> None:
    """The default matrix is the ten profiles with evidence; nothing else.

    A host with no profile is not a row: printing its name here would read as an
    eleventh host. `--include-unverified` is what names the gap.
    """
    result = runner.invoke(app, ["hosts"])
    assert result.exit_code == 0
    rows = [line for line in result.output.splitlines() if line]
    assert len(rows) >= 10
    assert "jetbrains" not in {line.split()[0] for line in rows}
    assert "jetbrains" not in result.output


def test_hosts_include_unverified_names_the_gap() -> None:
    result = runner.invoke(app, ["hosts", "--include-unverified"])
    assert result.exit_code == 0
    assert "jetbrains — no profile" in result.output


def test_hosts_json_is_the_registry() -> None:
    result = runner.invoke(app, ["hosts", "--json"])
    assert result.exit_code == 0
    data = json.loads(result.output)
    assert len(data) == 10
    assert {row["id"] for row in data} == {
        "chatgpt",
        "claude-code",
        "claude-desktop",
        "cline",
        "continue",
        "cursor",
        "devin",
        "gemini-cli",
        "vscode",
        "zed",
    }


def test_init_vscode_writes_the_servers_key() -> None:
    result = runner.invoke(
        app, ["init", "examples/filesystem/server.py", "--host", "vscode", "--print"]
    )
    assert result.exit_code == 0
    assert '"servers"' in result.output
    assert "mcpServers" not in result.output


def test_init_chatgpt_prints_a_sheet_not_json() -> None:
    result = runner.invoke(
        app, ["init", "examples/filesystem/server.py", "--host", "chatgpt", "--print"]
    )
    assert result.exit_code == 0
    assert "Streamable HTTP" in result.output
    with pytest.raises(json.JSONDecodeError):
        json.loads(result.output)


def test_init_all_hosts_writes_nine_files_plus_the_sheet(tmp_path: object) -> None:
    import pathlib

    out = pathlib.Path(str(tmp_path)) / "hosts"
    result = runner.invoke(
        app, ["init", "examples/filesystem/server.py", "--all-hosts", "--out", str(out)]
    )
    assert result.exit_code == 0
    files = sorted(p for p in out.rglob("*") if p.is_file())
    assert len(files) == 10
    assert any(p.name == "chatgpt.md" for p in files)


def test_host_profile_subtracts_capabilities_from_initialize(tmp_path: object) -> None:
    """A `--host-profile` run drops ``resources.subscribe``; without it, unchanged.

    ``zed`` supports resources and prompts but not per-resource subscriptions, so the
    observable difference is the ``subscribe`` flag rather than the whole ``resources``
    object — the profile subtracts, it does not remove what the host supports.
    """
    import pathlib
    import subprocess
    import sys

    server = pathlib.Path(str(tmp_path)) / "srv.py"
    server.write_text(
        "from lauren_mcp import mcp_server, mcp_tool, mcp_resource\n"
        "@mcp_server('/mcp')\n"
        "class S:\n"
        "    @mcp_tool()\n"
        "    async def t(self) -> str:\n"
        "        '''T.'''\n"
        "        return 'x'\n"
        "    @mcp_resource('mem://a')\n"
        "    async def a(self) -> str:\n"
        "        '''A.'''\n"
        "        return 'a'\n"
    )
    init = (
        b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":'
        b'{"protocolVersion":"2025-11-25","capabilities":{},'
        b'"clientInfo":{"name":"t","version":"0"}}}\n'
    )
    # Run the same interpreter that is running the tests, with the test venv on PATH
    # so ``lauren_mcp`` resolves in the subprocess.
    base = [sys.executable, "-m", "lauren_mcp.cli", "run", str(server), "--stdio"]
    with_profile = [*base, "--host-profile", "zed"]

    def _caps(argv: list[str]) -> dict:
        import os

        proc = subprocess.run(
            argv,
            input=init,
            capture_output=True,
            timeout=90,
            env={**os.environ, "PYTHONPATH": os.path.join(os.getcwd(), "src")},
        )
        line = next((ln for ln in proc.stdout.decode().splitlines() if '"result"' in ln), "{}")
        return json.loads(line).get("result", {}).get("capabilities", {})

    base_caps, profiled = _caps(base), _caps(with_profile)
    assert base_caps.get("resources", {}).get("subscribe") is True
    assert profiled.get("resources", {}).get("subscribe") is None
    # Prompts (which zed supports) are untouched.
    assert ("prompts" in base_caps) == ("prompts" in profiled)
