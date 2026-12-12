"""Unit tests for the ``lmcp registry-init`` / ``registry-validate`` commands."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

typer = pytest.importorskip("typer", reason="requires lauren-mcp[cli]")

from typer.testing import CliRunner  # noqa: E402

from lauren_mcp.cli import app  # noqa: E402

_FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "registry"


def _remote_spec() -> str:
    return f"{_FIXTURES / 'remote_server.py'}:RemoteServer"


def _stdio_spec() -> str:
    return f"{_FIXTURES / 'stdio_server.py'}:StdioServer"


def _invoke(*args: str) -> object:
    return CliRunner().invoke(app, list(args))


def _manifest_from_output(output: str) -> dict[str, object]:
    """Extract the JSON object printed before the publish command."""
    start = output.index("{")
    end = output.rindex("}") + 1
    return json.loads(output[start:end])


def test_commands_are_registered() -> None:
    result = _invoke("--help")
    assert result.exit_code == 0
    assert "registry-init" in result.output
    assert "registry-validate" in result.output


def test_init_dry_run_remote(tmp_path: Path) -> None:
    result = _invoke(
        "registry-init",
        _remote_spec(),
        "--name",
        "com.acme/weather",
        "--url",
        "https://weather.acme.com",
        "--env-secret",
        "ACME_API_KEY",
        "--dry-run",
    )
    assert result.exit_code == 0, result.output
    manifest = _manifest_from_output(result.output)
    assert manifest["remotes"] == [
        {"type": "streamable-http", "url": "https://weather.acme.com/mcp"}
    ]
    assert "packages" not in manifest
    assert manifest["env"] == [{"name": "ACME_API_KEY", "isRequired": True, "isSecret": True}]
    assert "mcp-publisher publish" in result.output
    assert not (tmp_path / "server.json").exists()


def test_init_writes_server_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    result = _invoke(
        "registry-init",
        _remote_spec(),
        "--name",
        "com.acme/weather",
        "--url",
        "https://weather.acme.com",
    )
    assert result.exit_code == 0, result.output
    written = tmp_path / "server.json"
    assert written.exists()
    manifest = json.loads(written.read_text())
    assert manifest["name"] == "com.acme/weather"
    # Nothing else was written.
    assert sorted(p.name for p in tmp_path.iterdir()) == ["server.json"]


def test_init_stdio_package(tmp_path: Path) -> None:
    result = _invoke(
        "registry-init",
        _stdio_spec(),
        "--name",
        "io.github.lauren-framework/lauren-mcp",
        "--stdio",
        "--out",
        str(tmp_path / "server.json"),
    )
    assert result.exit_code == 0, result.output
    manifest = json.loads((tmp_path / "server.json").read_text())
    assert manifest["packages"][0]["transport"]["type"] == "stdio"
    assert manifest["packages"][0]["registryType"] == "pypi"
    assert "remotes" not in manifest


def test_init_bad_name_exits_one() -> None:
    result = _invoke(
        "registry-init",
        _remote_spec(),
        "--name",
        "acme-weather",
        "--url",
        "https://x",
        "--dry-run",
    )
    assert result.exit_code == 1
    assert "must contain exactly one '/'" in result.output


def test_init_stdio_and_url_requires_both() -> None:
    result = _invoke(
        "registry-init",
        _remote_spec(),
        "--name",
        "com.acme/weather",
        "--url",
        "https://x",
        "--stdio",
        "--dry-run",
    )
    assert result.exit_code == 1
    assert "--both" in result.output

    allowed = _invoke(
        "registry-init",
        _remote_spec(),
        "--name",
        "com.acme/weather",
        "--url",
        "https://x",
        "--stdio",
        "--both",
        "--dry-run",
    )
    assert allowed.exit_code == 0, allowed.output
    manifest = _manifest_from_output(allowed.output)
    assert manifest["remotes"] and manifest["packages"]


def test_init_resolution_error_exits_nonzero(tmp_path: Path) -> None:
    result = _invoke(
        "registry-init",
        str(tmp_path / "missing.py:Server"),
        "--url",
        "https://x",
        "--dry-run",
    )
    assert result.exit_code != 0


def test_init_missing_file_spec_argument() -> None:
    result = _invoke("registry-init", "--url", "https://x")
    assert result.exit_code != 0


def test_validate_clean_generated_file(tmp_path: Path) -> None:
    generated = _invoke(
        "registry-init",
        _remote_spec(),
        "--name",
        "com.acme/weather",
        "--url",
        "https://weather.acme.com",
        "--out",
        str(tmp_path / "server.json"),
    )
    assert generated.exit_code == 0, generated.output

    result = _invoke("registry-validate", str(tmp_path / "server.json"))
    assert result.exit_code == 0, result.output


def test_validate_version_drift(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The distribution is resolved from the nearest pyproject.toml, so validate
    # from inside this checkout (a tmp dir has no project metadata to compare).
    monkeypatch.chdir(tmp_path)
    manifest_path = (
        Path(__file__).resolve().parent.parent.parent / "server.json"
    )
    manifest_path.write_text(
        json.dumps(
            {
                "name": "io.github.lauren-framework/lauren-mcp",
                "description": "x",
                "version": "0.0.1-stale",
                "remotes": [{"type": "streamable-http", "url": "https://x/mcp"}],
            }
        )
    )
    try:
        allowed = _invoke("registry-validate", str(manifest_path))
        assert allowed.exit_code == 0, allowed.output
        assert "warning" in allowed.output
        assert "immutable" in allowed.output

        strict = _invoke("registry-validate", "--strict", str(manifest_path))
        assert strict.exit_code == 1
        assert "error" in strict.output
    finally:
        manifest_path.unlink()


def test_validate_missing_file(tmp_path: Path) -> None:
    result = _invoke("registry-validate", str(tmp_path / "nope.json"))
    assert result.exit_code == 1
    assert "not found" in result.output


def test_validate_invalid_json(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    result = _invoke("registry-validate", str(bad))
    assert result.exit_code == 1
    assert "cannot read" in result.output


def test_validate_check_pypi_marker(tmp_path: Path) -> None:
    (tmp_path / "server.json").write_text(
        json.dumps(
            {
                "name": "io.github.lauren-framework/lauren-mcp",
                "description": "x",
                "version": "1.0.0",
                "remotes": [{"type": "streamable-http", "url": "https://x/mcp"}],
            }
        )
    )
    missing = _invoke("registry-validate", "--check-pypi", str(tmp_path / "server.json"))
    assert missing.exit_code == 1
    assert "mcp-name: io.github.lauren-framework/lauren-mcp" in missing.output

    (tmp_path / "README.md").write_text("mcp-name: io.github.lauren-framework/lauren-mcp\n")
    present = _invoke("registry-validate", "--check-pypi", str(tmp_path / "server.json"))
    assert present.exit_code == 0, present.output


def test_validate_dry_run_prints_manifest(tmp_path: Path) -> None:
    (tmp_path / "server.json").write_text(
        json.dumps(
            {
                "name": "io.github.acme/weather",
                "description": "x",
                "version": "1.0.0",
                "remotes": [{"type": "streamable-http", "url": "https://x/mcp"}],
            }
        )
    )
    result = _invoke(
        "registry-validate", "--dry-run", str(tmp_path / "server.json")
    )
    assert result.exit_code == 0, result.output
    assert "mcp-publisher publish" in result.output
    assert '"name": "io.github.acme/weather"' in result.output
