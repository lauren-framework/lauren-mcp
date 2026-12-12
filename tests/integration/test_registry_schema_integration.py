"""Integration tests for the registry manifest: golden file and schema check."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

from lauren_mcp.server._manifest import ManifestOptions, build_manifest

_FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "registry"
SCHEMA_URL = "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json"


def _remote_server() -> type:
    path = _FIXTURES / "remote_server.py"
    module_name = "_registry_integration_remote_server"
    if module_name in sys.modules:
        return getattr(sys.modules[module_name], "RemoteServer")
    sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return getattr(module, "RemoteServer")


@pytest.fixture
def generated_manifest() -> str:
    """The fixture server's manifest with fixed options, as pretty JSON."""
    manifest = build_manifest(
        _remote_server(),
        opts=ManifestOptions(
            name="com.acme/weather",
            url="https://weather.acme.com",
            version="1.2.3",
            env_secret=("ACME_API_KEY",),
        ),
    )
    return json.dumps(manifest, indent=2) + "\n"


def test_generated_manifest_matches_golden(generated_manifest: str) -> None:
    golden = (_FIXTURES / "server.golden.json").read_text(encoding="utf-8")
    assert generated_manifest == golden


@pytest.mark.skipif(
    os.environ.get("LMCP_NETWORK_TESTS") != "1",
    reason="network-gated: set LMCP_NETWORK_TESTS=1 to fetch the 2025-12-11 schema (E-123)",
)
@pytest.mark.network
async def test_generated_manifest_matches_published_schema(generated_manifest: str) -> None:
    import httpx
    import jsonschema

    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.get(SCHEMA_URL)
        resp.raise_for_status()
        schema = resp.json()

    jsonschema.Draft7Validator(schema).validate(json.loads(generated_manifest))

    # Guard the hard requirements, so a relaxed schema cannot silently weaken our
    # validator.  The published schema wraps the record in a ``$ref`` to
    # ``ServerDetail``; the root either carries ``required`` directly or points
    # at the definition that does.
    root = schema
    while "$ref" in root:
        root = schema["definitions"][root["$ref"].rsplit("/", 1)[-1]]
    assert {"name", "description", "version"} <= set(root["required"])


def test_help_surface_needs_no_network() -> None:
    """Both commands import and render ``--help`` without the network."""
    typer = pytest.importorskip("typer", reason="requires lauren-mcp[cli]")
    from typer.testing import CliRunner  # noqa: PLC0415

    from lauren_mcp.cli import app  # noqa: PLC0415

    assert typer  # imported for the importorskip side effect
    runner = CliRunner()
    for command in ("registry-init", "registry-validate"):
        result = runner.invoke(app, [command, "--help"])
        assert result.exit_code == 0, result.output


def test_httpx_is_not_imported_by_registry_modules() -> None:
    """Neither registry module pulls a network dependency at import time (E-222)."""
    pytest.importorskip("typer", reason="requires lauren-mcp[cli]")
    import lauren_mcp.cli._registry as registry_module  # noqa: PLC0415
    import lauren_mcp.server._manifest as manifest_module  # noqa: PLC0415

    for module in (registry_module, manifest_module):
        source = Path(module.__file__).read_text(encoding="utf-8")
        assert "import httpx" not in source
        assert "urllib.request" not in source
