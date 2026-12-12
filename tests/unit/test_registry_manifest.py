"""Unit tests for :mod:`lauren_mcp.server._manifest`."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from lauren_mcp.server._manifest import (
    ManifestError,
    ManifestOptions,
    build_manifest,
    check_name,
    check_pypi_marker,
    derive_name,
    validate_manifest,
)

_FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "registry"


def _load_fixture(name: str) -> type:
    path = _FIXTURES / f"{name}.py"
    module_name = f"_registry_fixture_{name}"
    if module_name in sys.modules:
        return getattr(sys.modules[module_name], _class_name(name))
    sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return getattr(module, _class_name(name))


def _class_name(fixture: str) -> str:
    return {"remote_server": "RemoteServer", "stdio_server": "StdioServer"}[fixture]


# ---------------------------------------------------------------------------
# Name derivation
# ---------------------------------------------------------------------------


def test_build_manifest_remote_only() -> None:
    manifest = build_manifest(
        _load_fixture("remote_server"),
        opts=ManifestOptions(
            name="com.acme/weather",
            url="https://x",
            version="1.2.3",
        ),
    )
    assert manifest["remotes"] == [{"type": "streamable-http", "url": "https://x/mcp"}]
    assert "packages" not in manifest


def test_build_manifest_stdio() -> None:
    manifest = build_manifest(
        _load_fixture("stdio_server"),
        opts=ManifestOptions(name="com.acme/files", stdio=True, version="1.2.3"),
    )
    assert manifest["packages"][0]["transport"]["type"] == "stdio"
    assert manifest["packages"][0]["registryType"] == "pypi"
    assert "remotes" not in manifest


def test_build_manifest_remote_url_not_doubled() -> None:
    manifest = build_manifest(
        _load_fixture("remote_server"),
        opts=ManifestOptions(name="com.acme/weather", url="https://x/mcp/", version="1.2.3"),
    )
    assert manifest["remotes"][0]["url"] == "https://x/mcp"


def test_stdio_and_url_requires_both() -> None:
    with pytest.raises(ManifestError, match="--both"):
        build_manifest(
            _load_fixture("remote_server"),
            opts=ManifestOptions(name="com.acme/weather", url="https://x", stdio=True),
        )
    manifest = build_manifest(
        _load_fixture("remote_server"),
        opts=ManifestOptions(
            name="com.acme/weather", url="https://x", stdio=True, both=True, version="1.2.3"
        ),
    )
    assert manifest["remotes"]
    assert manifest["packages"]


def test_description_derived() -> None:
    manifest = build_manifest(
        _load_fixture("remote_server"),
        opts=ManifestOptions(name="com.acme/weather", url="https://x", version="1.2.3"),
    )
    description = manifest["description"]
    assert description.startswith("Weather forecasts for Acme customers.")
    assert "2 tools" in description
    assert "Get Alerts" in description and "Get Forecast" in description
    # The second docstring paragraph is not part of the first-paragraph summary.
    assert "Second paragraph" not in description


def test_description_first_three_titles_only() -> None:
    from lauren_mcp.server._manifest import _description

    class Tool:
        def __init__(self, title: str) -> None:
            self.title = title
            self.name = title.lower()

    class Server:
        """A server with many tools."""

    tools = [Tool("One"), Tool("Two"), Tool("Three"), Tool("Four")]
    description = _description(Server, tools)  # type: ignore[arg-type]
    assert "4 tools" in description
    assert "Four" not in description


def test_description_capped_at_schema_limit() -> None:
    from lauren_mcp.server._manifest import _description

    class Server:
        """A server description that is deliberately written to run well past one hundred characters, for the test."""

    description = _description(Server, [])
    assert len(description) <= 100
    assert description.endswith("…")


# ---------------------------------------------------------------------------
# Naming rules
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad", ["acme-weather", "a/b/c", "/x", "x/"])
def test_name_requires_single_slash(bad: str) -> None:
    with pytest.raises(ManifestError, match="must contain exactly one '/'"):
        check_name(bad)


def test_name_rejects_invalid_characters() -> None:
    with pytest.raises(ManifestError, match="invalid characters"):
        check_name("com.acme/wea ther")


def test_derive_name_from_github_homepage() -> None:
    assert (
        derive_name("https://github.com/lauren-framework/lauren-mcp")
        == "io.github.lauren-framework/lauren-mcp"
    )
    assert derive_name("https://github.com/acme/weather.git") == "io.github.acme/weather"


def test_derive_name_non_github_requires_namespace() -> None:
    with pytest.raises(ManifestError, match="pass --name"):
        derive_name("https://weather.acme.com/docs/weather")
    with pytest.raises(ManifestError, match="pass --namespace"):
        derive_name("https://weather.acme.com")
    assert (
        derive_name("https://weather.acme.com/docs/weather", namespace="com.acme")
        == "com.acme/weather"
    )


def test_derive_name_without_homepage() -> None:
    with pytest.raises(ManifestError, match="without a project URL"):
        derive_name(None)


# ---------------------------------------------------------------------------
# Env handling
# ---------------------------------------------------------------------------


def test_env_secret_sets_is_secret() -> None:
    manifest = build_manifest(
        _load_fixture("remote_server"),
        opts=ManifestOptions(
            name="com.acme/weather",
            url="https://x",
            version="1.2.3",
            env=("ACME_LOG_LEVEL",),
            env_secret=("ACME_API_KEY",),
        ),
    )
    assert manifest["env"] == [
        {"name": "ACME_LOG_LEVEL", "isRequired": False},
        {"name": "ACME_API_KEY", "isRequired": True, "isSecret": True},
    ]


def test_env_secret_rejects_value() -> None:
    with pytest.raises(ManifestError, match="not KEY=value"):
        build_manifest(
            _load_fixture("remote_server"),
            opts=ManifestOptions(
                name="com.acme/weather", url="https://x", env_secret=("ACME_API_KEY=sk-live",)
            ),
        )


def test_env_rejects_duplicate_and_bad_name() -> None:
    with pytest.raises(ManifestError, match="more than once"):
        build_manifest(
            _load_fixture("remote_server"),
            opts=ManifestOptions(
                name="com.acme/weather", url="https://x", env=("A",), env_secret=("A",)
            ),
        )
    with pytest.raises(ManifestError, match="valid name"):
        build_manifest(
            _load_fixture("remote_server"),
            opts=ManifestOptions(name="com.acme/weather", url="https://x", env=("lower",)),
        )


def test_build_manifest_requires_some_distribution() -> None:
    # The fixture server's transport is streamable and no URL is given.
    with pytest.raises(ManifestError, match="no distribution was requested"):
        build_manifest(
            _load_fixture("remote_server"),
            opts=ManifestOptions(name="com.acme/weather"),
        )


def test_build_manifest_rejects_non_server_class() -> None:
    with pytest.raises(ManifestError, match="not decorated with @mcp_server"):
        build_manifest(object, opts=ManifestOptions(name="com.acme/x", url="https://x"))


def test_build_manifest_stdio_requires_identifier() -> None:
    with pytest.raises(ManifestError, match="distribution name"):
        build_manifest(
            _load_fixture("stdio_server"),
            opts=ManifestOptions(
                name="com.acme/files",
                stdio=True,
                package_identifier="",
                project_name="",
                homepage="https://example.invalid",
                version="0.0.0",
            ),
        )


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _valid_manifest() -> dict[str, object]:
    return {
        "name": "io.github.lauren-framework/lauren-mcp",
        "description": "A server.",
        "version": "1.2.3",
        "remotes": [{"type": "streamable-http", "url": "https://x/mcp"}],
    }


def test_validate_clean_manifest() -> None:
    assert validate_manifest(_valid_manifest()) == []


def test_validate_version_drift() -> None:
    findings = validate_manifest(_valid_manifest(), installed_version="9.9.9")
    assert [f.severity for f in findings] == ["warning"]
    assert "version" in findings[0].message or findings[0].field == "version"

    strict_findings = validate_manifest(_valid_manifest(), strict=True, installed_version="9.9.9")
    assert [f.severity for f in strict_findings] == ["error"]


def test_validate_version_match() -> None:
    assert validate_manifest(_valid_manifest(), installed_version="1.2.3") == []


@pytest.mark.parametrize("field_name", ["name", "description", "version"])
def test_validate_required_fields(field_name: str) -> None:
    data = _valid_manifest()
    del data[field_name]
    findings = validate_manifest(data)
    assert any(f.field == field_name and f.is_error for f in findings)


def test_validate_name_shape() -> None:
    data = _valid_manifest()
    data["name"] = "acme-weather"
    findings = validate_manifest(data)
    assert any("exactly one" in f.message for f in findings)


def test_validate_remotes_packages_exclusive() -> None:
    data = _valid_manifest()
    data["packages"] = [
        {
            "registryType": "pypi",
            "identifier": "lauren-mcp",
            "version": "1.2.3",
            "transport": {"type": "stdio"},
        }
    ]
    findings = validate_manifest(data)
    assert [f.severity for f in findings] == ["warning"]
    assert "both present" in findings[0].message

    strict_findings = validate_manifest(data, strict=True)
    assert [f.severity for f in strict_findings] == ["error"]


def test_validate_requires_a_distribution() -> None:
    data = _valid_manifest()
    del data["remotes"]
    findings = validate_manifest(data)
    assert any("at least one" in f.message for f in findings)


def test_validate_remote_type_and_url() -> None:
    data = _valid_manifest()
    data["remotes"] = [{"type": "websocket", "url": ""}]
    findings = validate_manifest(data)
    assert any(f.field == "remotes[0].type" for f in findings)
    assert any(f.field == "remotes[0].url" for f in findings)


def test_validate_package_transport() -> None:
    data = _valid_manifest()
    del data["remotes"]
    data["packages"] = [
        {
            "registryType": "npm",
            "identifier": "x",
            "version": "1.0.0",
            "transport": {"type": "sse"},
        }
    ]
    findings = validate_manifest(data)
    assert any("stdio" in f.message for f in findings)


def test_validate_env_entries() -> None:
    data = _valid_manifest()
    data["env"] = [
        {"name": "lower", "isRequired": False},
        {"name": "ACME_API_KEY", "isRequired": True, "value": "sk-live"},
        {"name": "ACME_API_KEY", "isRequired": True, "isSecret": True},
    ]
    findings = validate_manifest(data)
    fields = {f.field for f in findings}
    assert "env[0].name" in fields
    assert "env[1]" in fields
    assert "env[2].name" in fields


def test_validate_secret_name_heuristic_warns() -> None:
    data = _valid_manifest()
    data["env"] = [{"name": "ACME_TOKEN", "isRequired": False}]
    findings = validate_manifest(data)
    assert [f.severity for f in findings] == ["warning"]
    strict_findings = validate_manifest(data, strict=True)
    assert [f.severity for f in strict_findings] == ["error"]


def test_validate_non_object() -> None:
    findings = validate_manifest(["not", "a", "manifest"])
    assert findings and findings[0].is_error


# ---------------------------------------------------------------------------
# PyPI ownership marker
# ---------------------------------------------------------------------------


def test_validate_check_pypi_marker() -> None:
    name = "io.github.lauren-framework/lauren-mcp"
    assert check_pypi_marker(f"\nintro\n\nmcp-name: {name}\n\ntext", name)
    assert not check_pypi_marker("intro\n\nno marker here\n", name)
    # A different name does not claim this record.
    assert not check_pypi_marker("mcp-name: io.github.other/other\n", name)
