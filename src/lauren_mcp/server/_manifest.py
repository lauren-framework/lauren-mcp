"""Derive and validate an MCP Registry ``server.json`` manifest.

The registry manifest is a *serialisation* problem: everything it describes is
already attached to a ``@mcp_server`` class by the decorators.  This module
reads that metadata (never building a Lauren app, never binding a socket) and
produces a body conforming to schema revision :data:`SCHEMA_REVISION`.

It knows nothing about Typer or the CLI; ``lauren_mcp.cli._registry`` is the
thin command layer on top.
"""

from __future__ import annotations

import importlib.metadata
import inspect
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TypeGuard
from urllib.parse import urlparse

from ._meta import MCP_SERVER_META, MCP_TOOL_META, McpServerMeta, McpToolMeta

#: Registry schema revision this module targets (see E-123).
SCHEMA_REVISION = "2025-12-11"

#: Reverse-DNS ``name``: namespace (letters, digits, dots, hyphens) + exactly
#: one ``/`` + server name.
_NAME_RE = re.compile(r"^[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?/[a-zA-Z0-9._-]+$")

_GITHUB_HOSTS = {"github.com", "www.github.com"}

#: ``remotes[].type`` values accepted by schema revision 2025-12-11 (E-123).
#: Server-decorator spellings ``"all"``/``"both"`` map to their HTTP transport.
_REMOTE_TYPES = {
    "streamable": "streamable-http",
    "sse": "sse",
    "all": "streamable-http",
    "both": "sse",
}

#: Environment variable names accepted in ``env[]`` entries.
_ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")

#: Name heuristic for env entries that should be declared ``isSecret``.
_SECRET_HINT_RE = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)")

#: ``remotes[].type`` values accepted by the validator.
_VALID_REMOTE_TYPES = frozenset({"streamable-http", "sse"})


class ManifestError(ValueError):
    """Raised when derived or supplied metadata cannot form a valid record."""


@dataclass(frozen=True)
class Diagnostic:
    """One finding from :func:`validate_manifest`.

    ``severity`` is ``"error"`` (fails validation) or ``"warning"`` (reported
    but exit code 0).  ``--strict`` promotes warnings to errors.
    """

    field: str
    message: str
    severity: Literal["error", "warning"] = "error"

    @property
    def is_error(self) -> bool:
        """Whether this finding fails validation."""
        return self.severity == "error"


@dataclass(frozen=True)
class ManifestOptions:
    """Explicit inputs to :func:`build_manifest`.

    Everything unspecified is derived from the decorated class and the
    surrounding ``pyproject.toml``.  ``version``, ``homepage``,
    ``project_name`` and ``namespace`` exist so tests and callers can pin or
    override derivation; the CLI exposes the rest as flags.
    """

    name: str | None = None
    url: str | None = None
    transport: str | None = None
    stdio: bool = False
    both: bool = False
    env: tuple[str, ...] = ()
    env_secret: tuple[str, ...] = ()
    package_identifier: str | None = None
    package_type: str = "pypi"
    homepage: str | None = None
    namespace: str | None = None
    version: str | None = None
    project_name: str | None = None


# ---------------------------------------------------------------------------
# Name derivation
# ---------------------------------------------------------------------------


def check_name(name: str) -> str:
    """Validate a reverse-DNS server name; never silently repairs it."""
    parts = name.split("/")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ManifestError(
            f"server name {name!r} must contain exactly one '/' "
            f"(namespace + '/' + server), e.g. 'io.github.acme/weather'"
        )
    if not _NAME_RE.match(name):
        raise ManifestError(f"server name {name!r} contains invalid characters")
    return name


def derive_name(homepage: str | None, namespace: str | None = None) -> str:
    """Derive ``io.github.<owner>/<repo>``; a wrong name is immutable (E-127)."""
    if homepage is None:
        raise ManifestError("cannot derive a name without a project URL; pass --name")
    parsed = urlparse(homepage)
    parts = [p for p in parsed.path.split("/") if p]
    if parsed.netloc in _GITHUB_HOSTS and len(parts) >= 2:
        return check_name(f"io.github.{parts[0]}/{parts[1].removesuffix('.git')}")
    if namespace:  # caller-supplied namespace, verifiable by dns/http (E-125)
        leaf = parts[-1].removesuffix(".git") if parts else "server"
        return check_name(f"{namespace}/{leaf}")
    raise ManifestError(
        f"cannot derive a reverse-DNS name from {homepage!r}; pass --name "
        f"<namespace>/<server> with a namespace you control (E-125), "
        "or pass --namespace to claim the host yourself"
    )


# ---------------------------------------------------------------------------
# Project metadata discovery
# ---------------------------------------------------------------------------


def _find_pyproject(start: Path) -> tuple[Path | None, dict[str, Any]]:
    """Walk up from *start* to the nearest readable ``pyproject.toml``."""
    for parent in (start, *start.parents):
        candidate = parent / "pyproject.toml"
        if not candidate.is_file():
            continue
        try:
            with candidate.open("rb") as fh:
                return parent, tomllib.load(fh)
        except (OSError, tomllib.TOMLDecodeError):
            return parent, {}
    return None, {}


def _start_directory(server_cls: type) -> Path:
    """Directory of the module defining *server_cls* (``cwd`` when unavailable)."""
    try:
        module = inspect.getmodule(server_cls)
        module_file = getattr(module, "__file__", None)
        if module_file:
            return Path(module_file).resolve().parent
    except (TypeError, ValueError):
        pass
    return Path.cwd()


def _project_table(data: dict[str, Any]) -> dict[str, Any]:
    project = data.get("project")
    return project if isinstance(project, dict) else {}


def _homepage(project: dict[str, Any]) -> str | None:
    urls = project.get("urls")
    if not isinstance(urls, dict):
        return None
    for key in ("Homepage", "Repository", "Source", "Source Code"):
        value = urls.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _installed_version(distribution: str | None) -> str | None:
    if not distribution:
        return None
    try:
        return importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        return None


def installed_version_for_path(path: Path) -> str | None:
    """Return the installed version of the project nearest *path*, if any.

    Used by ``registry-validate`` to detect version drift in a checkout: the
    nearest ``pyproject.toml`` names the distribution, and
    :func:`importlib.metadata.version` reports the installed build of it.
    """
    _, data = _find_pyproject(path.resolve() if path.is_dir() else path.resolve().parent)
    name = _project_table(data).get("name")
    return _installed_version(name if isinstance(name, str) else None)


# ---------------------------------------------------------------------------
# Derivation
# ---------------------------------------------------------------------------


def _collect_tools(server_cls: type) -> list[McpToolMeta]:
    tools: list[McpToolMeta] = []
    for attr_name in dir(server_cls):
        try:
            attr = getattr(server_cls, attr_name)
        except AttributeError:
            continue
        meta: McpToolMeta | None = getattr(attr, MCP_TOOL_META, None)
        if meta is not None:
            tools.append(meta)
    return tools


def _first_paragraph(docstring: str | None) -> str:
    """Return the first paragraph of *docstring*, indentation and newlines collapsed."""
    if not docstring:
        return ""
    cleaned = inspect.cleandoc(docstring)
    for paragraph in re.split(r"\n\s*\n", cleaned):
        collapsed = " ".join(paragraph.split())
        if collapsed:
            return collapsed
    return ""


#: Schema revision 2025-12-11 caps ``description`` at 100 characters.
_DESCRIPTION_MAX = 100


def _description(server_cls: type, tools: list[McpToolMeta]) -> str:
    base = _first_paragraph(server_cls.__doc__) or f"{server_cls.__name__} MCP server."
    titles = [tool.title or tool.name for tool in tools]
    if not titles:
        description = base
    else:
        noun = "tool" if len(titles) == 1 else "tools"
        description = f"{base} Exposes {len(titles)} {noun}: {', '.join(titles[:3])}."
    if len(description) <= _DESCRIPTION_MAX:
        return description
    truncated = description[: _DESCRIPTION_MAX - 1].rstrip()
    return f"{truncated}…"


def _remotes(url: str | None, transport: str, mount_path: str) -> list[dict[str, str]]:
    if url is None:
        return []
    remote_type = _REMOTE_TYPES.get(transport)
    if remote_type is None:
        raise ManifestError(f"{transport!r} is not a remote transport; pass --stdio instead")
    stripped = url.rstrip("/")
    if stripped.endswith(mount_path) and stripped != mount_path:
        url = stripped
    else:
        url = stripped + mount_path
    return [{"type": remote_type, "url": url}]


def _packages(
    stdio: bool, package_type: str, identifier: str | None, version: str
) -> list[dict[str, Any]]:
    if not stdio:
        return []
    if not identifier:
        raise ManifestError("cannot determine the distribution name; pass --package-identifier")
    return [
        {
            "registryType": package_type,
            "identifier": identifier,
            "version": version,
            "transport": {"type": "stdio"},
        }
    ]


def _env_entry(key: str, *, secret: bool) -> dict[str, Any]:
    if "=" in key:
        raise ManifestError(
            f"environment variable {key!r} must be a bare name, not KEY=value; "
            "put the value in .env and pass only the key"
        )
    if not _ENV_NAME_RE.match(key):
        raise ManifestError(
            f"environment variable {key!r} is not a valid name; expected ^[A-Z][A-Z0-9_]*$"
        )
    if secret:
        return {"name": key, "isRequired": True, "isSecret": True}
    return {"name": key, "isRequired": False}


def _env_entries(env: tuple[str, ...], env_secret: tuple[str, ...]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for key in env:
        if key in seen:
            raise ManifestError(f"environment variable {key!r} is declared more than once")
        seen.add(key)
        entries.append(_env_entry(key, secret=False))
    for key in env_secret:
        if key in seen:
            raise ManifestError(f"environment variable {key!r} is declared more than once")
        seen.add(key)
        entries.append(_env_entry(key, secret=True))
    return entries


def build_manifest(server_cls: type, *, opts: ManifestOptions) -> dict[str, Any]:
    """Build a schema-2025-12-11 ``server.json`` body from a decorated class.

    Raises :class:`ManifestError` when the requested combination cannot form a
    valid record (a bad name, a non-existent package, a duplicated env key).
    """
    server_meta: McpServerMeta | None = getattr(server_cls, MCP_SERVER_META, None)
    if server_meta is None:
        raise ManifestError(
            f"{server_cls!r} is not decorated with @mcp_server; pass a server class"
        )

    _, project_data = _find_pyproject(_start_directory(server_cls))
    project = _project_table(project_data)
    if opts.project_name is not None:
        project_name: str | None = opts.project_name
    else:
        project_name = project.get("name") if isinstance(project.get("name"), str) else None
    homepage = opts.homepage or _homepage(project)
    version = opts.version or _installed_version(project_name) or "0.0.0+unknown"
    name = check_name(opts.name) if opts.name is not None else derive_name(homepage, opts.namespace)

    transport = opts.transport or server_meta.transport
    if opts.stdio and opts.url is not None and not opts.both:
        raise ManifestError(
            "--stdio with --url would advertise both a package and a remote "
            "endpoint; pass --both if that is deliberate"
        )
    mount_path = server_meta.path.rstrip("/") or "/"
    remotes = _remotes(opts.url, transport, mount_path) if opts.url is not None else []
    packages = _packages(
        opts.stdio,
        opts.package_type,
        opts.package_identifier or project_name,
        version,
    )
    if not remotes and not packages:
        raise ManifestError(
            f"the server declares transport {transport!r} but no distribution was "
            "requested; pass --url for a remote endpoint or --stdio for a package"
        )

    tools = _collect_tools(server_cls)
    manifest: dict[str, Any] = {
        "name": name,
        "description": _description(server_cls, tools),
        "version": version,
    }
    if remotes:
        manifest["remotes"] = remotes
    if packages:
        manifest["packages"] = packages
    env_entries = _env_entries(opts.env, opts.env_secret)
    if env_entries:
        manifest["env"] = env_entries
    return manifest


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _is_non_empty_string(value: Any) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value.strip())


def validate_manifest(
    data: Any,
    *,
    strict: bool = False,
    installed_version: str | None = None,
) -> list[Diagnostic]:
    """Structurally validate a parsed ``server.json`` body.

    Returns findings in field order.  ``strict`` promotes warnings (version
    drift and the secret-name heuristic) to errors; schema-level problems are
    always errors.
    """
    findings: list[Diagnostic] = []

    def add(field_name: str, message: str, severity: Literal["error", "warning"] = "error") -> None:
        promoted = "error" if strict and severity == "warning" else severity
        findings.append(Diagnostic(field_name, message, promoted))

    if not isinstance(data, dict):
        add("", "manifest must be a JSON object")
        return findings

    for required in ("name", "description", "version"):
        if not _is_non_empty_string(data.get(required)):
            add(required, f"{required} is required and must be a non-empty string")

    raw_name = data.get("name")
    if _is_non_empty_string(raw_name):
        try:
            check_name(raw_name)
        except ManifestError as exc:
            add("name", str(exc))

    remotes = data.get("remotes", [])
    packages = data.get("packages", [])
    if remotes is None:
        remotes = []
    if packages is None:
        packages = []
    if not isinstance(remotes, list):
        add("remotes", "remotes must be an array")
        remotes = []
    if not isinstance(packages, list):
        add("packages", "packages must be an array")
        packages = []

    if not remotes and not packages:
        add("remotes", "manifest must declare at least one of remotes[] or packages[]")
    if remotes and packages:
        # ``registry-init --both`` can emit both deliberately, so mixing is a
        # warning here and only an error under --strict.
        add(
            "packages",
            "remotes[] and packages[] are both present; declare one unless this is deliberate",
            "warning",
        )

    for index, remote in enumerate(remotes):
        if not isinstance(remote, dict):
            add(f"remotes[{index}]", "each remote must be an object")
            continue
        if remote.get("type") not in _VALID_REMOTE_TYPES:
            add(
                f"remotes[{index}].type",
                f"type must be one of {sorted(_VALID_REMOTE_TYPES)}",
            )
        if not _is_non_empty_string(remote.get("url")):
            add(f"remotes[{index}].url", "url is required")

    for index, package in enumerate(packages):
        if not isinstance(package, dict):
            add(f"packages[{index}]", "each package must be an object")
            continue
        for key in ("registryType", "identifier", "version"):
            if not _is_non_empty_string(package.get(key)):
                add(f"packages[{index}].{key}", f"{key} is required")
        transport = package.get("transport")
        if not isinstance(transport, dict) or transport.get("type") != "stdio":
            add(f"packages[{index}].transport.type", "package transport must be 'stdio'")

    env = data.get("env", [])
    if env is None:
        env = []
    if not isinstance(env, list):
        add("env", "env must be an array")
        env = []
    seen: set[str] = set()
    for index, entry in enumerate(env):
        if not isinstance(entry, dict):
            add(f"env[{index}]", "each env entry must be an object")
            continue
        env_key = entry.get("name")
        if not isinstance(env_key, str) or not _ENV_NAME_RE.match(env_key):
            add(f"env[{index}].name", "name must match ^[A-Z][A-Z0-9_]*$")
            continue
        if env_key in seen:
            add(f"env[{index}].name", f"{env_key!r} is declared more than once")
        seen.add(env_key)
        if entry.get("isSecret") and "value" in entry:
            add(f"env[{index}]", f"{env_key!r} is secret; remove its value from the manifest")
        elif not entry.get("isSecret") and _SECRET_HINT_RE.search(env_key):
            add(
                f"env[{index}]",
                f'{env_key!r} looks like a secret; set "isSecret": true',
                "warning",
            )

    version = data.get("version")
    if installed_version and _is_non_empty_string(version) and version != installed_version:
        add(
            "version",
            f"manifest version {version!r} does not match the installed "
            f"distribution version {installed_version!r}; registry versions are immutable",
            "warning",
        )

    return findings


def check_pypi_marker(readme_text: str, name: str) -> bool:
    """Whether *readme_text* carries the ``mcp-name: <name>`` ownership marker.

    The marker is what lets a PyPI package claim its registry record (E-126).
    """
    return re.search(rf"^mcp-name:\s*{re.escape(name)}\s*$", readme_text, re.MULTILINE) is not None
