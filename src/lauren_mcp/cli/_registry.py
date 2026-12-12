"""``lmcp registry-init`` and ``lmcp registry-validate``.

Thin Typer layer over :mod:`lauren_mcp.server._manifest`: derive a registry
``server.json`` from a decorated server class, or validate a checked-in one.
Nothing here publishes or talks to the registry — publishing stays with
``mcp-publisher`` (see the PRD, non-goals).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

import typer

from lauren_mcp.cli._resolve import resolve_server_class
from lauren_mcp.server._manifest import (
    Diagnostic,
    ManifestError,
    ManifestOptions,
    build_manifest,
    check_pypi_marker,
    installed_version_for_path,
    validate_manifest,
)

#: Default output path for the generated manifest.
DEFAULT_OUT = "server.json"

#: The invocation that publishes a ``server.json``; publishing is never done here.
PUBLISH_COMMAND = "mcp-publisher publish"


def init(
    file_spec: Annotated[str, typer.Argument(help="file.py or file.py:ClassName")],
    name: Annotated[
        str | None,
        typer.Option(help="Reverse-DNS name, e.g. io.github.acme/weather (derived if omitted)"),
    ] = None,
    url: Annotated[
        str | None,
        typer.Option(help="Public base URL of a remote endpoint (adds remotes[])"),
    ] = None,
    transport: Annotated[
        str | None,
        typer.Option(help="streamable | sse | all | both (default: the decorator's)"),
    ] = None,
    stdio: Annotated[
        bool, typer.Option(help="Advertise a stdio package (adds packages[])")
    ] = False,
    both: Annotated[
        bool, typer.Option(help="Allow --stdio together with --url (remote + package)")
    ] = False,
    env: Annotated[
        list[str] | None,
        typer.Option(help="Required-or-optional env var name (repeatable)"),
    ] = None,
    env_secret: Annotated[
        list[str] | None,
        typer.Option(help="Secret env var name, emitted with isSecret: true (repeatable)"),
    ] = None,
    out: Annotated[str, typer.Option(help="Output path")] = DEFAULT_OUT,
    package_identifier: Annotated[
        str | None,
        typer.Option(help="Distribution to advertise (default: the project name)"),
    ] = None,
    package_type: Annotated[str, typer.Option(help="Registry package type: pypi | npm")] = "pypi",
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Print the manifest and publish command; write nothing"),
    ] = False,
) -> None:
    """Generate a registry server.json from a decorated MCP server class."""
    server_cls = resolve_server_class(file_spec)
    opts = ManifestOptions(
        name=name,
        url=url,
        transport=transport,
        stdio=stdio,
        both=both,
        env=tuple(env or ()),
        env_secret=tuple(env_secret or ()),
        package_identifier=package_identifier,
        package_type=package_type,
    )
    try:
        manifest = build_manifest(server_cls, opts=opts)
    except ManifestError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1)  # noqa: B904

    text = json.dumps(manifest, indent=2) + "\n"
    if dry_run:
        typer.echo(_publish_block(text))
        return

    Path(out).write_text(text, encoding="utf-8")
    typer.echo(f"Wrote {out}")
    typer.echo(PUBLISH_COMMAND)


def validate(
    path: Annotated[str, typer.Argument(help="Path to server.json")] = DEFAULT_OUT,
    strict: Annotated[
        bool, typer.Option(help="Treat warnings (version drift, secret heuristics) as errors")
    ] = False,
    check_pypi: Annotated[
        bool, typer.Option(help="Check README.md for the mcp-name: ownership marker")
    ] = False,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Print the manifest and publish command")
    ] = False,
) -> None:
    """Validate a server.json offline and exit 0 (clean) or 1 (errors)."""
    manifest_path = Path(path)
    try:
        data: Any = json.loads(manifest_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        typer.echo(f"Error: {path} not found", err=True)
        raise typer.Exit(code=1)  # noqa: B904
    except (OSError, json.JSONDecodeError) as exc:
        typer.echo(f"Error: cannot read {path}: {exc}", err=True)
        raise typer.Exit(code=1)  # noqa: B904

    findings = validate_manifest(
        data,
        strict=strict,
        installed_version=installed_version_for_path(manifest_path),
    )

    if check_pypi:
        findings.extend(_check_pypi_marker(data, manifest_path.parent))

    if dry_run:
        text = json.dumps(data, indent=2) + "\n"
        typer.echo(_publish_block(text))

    had_errors = False
    for finding in findings:
        had_errors = had_errors or finding.is_error
        label = "error" if finding.is_error else "warning"
        prefix = f"{finding.field}: " if finding.field else ""
        typer.echo(f"{label}: {prefix}{finding.message}")

    if had_errors:
        raise typer.Exit(code=1)


def _publish_block(manifest_text: str) -> str:
    """The dry-run output: the manifest, then the command that would publish it."""
    return f"{manifest_text}\n{PUBLISH_COMMAND}"


def _check_pypi_marker(data: Any, search_dir: Path) -> list[Diagnostic]:
    """Return findings for a missing ``mcp-name:`` marker in README.md (E-126)."""
    name = data.get("name") if isinstance(data, dict) else None
    if not isinstance(name, str) or not name:
        return []  # the structural validator already reports a missing name

    readme = search_dir / "README.md"
    try:
        text = readme.read_text(encoding="utf-8")
    except OSError:
        text = ""
    if check_pypi_marker(text, name):
        return []
    return [
        Diagnostic(
            "name",
            f"{readme} lacks the PyPI ownership marker; add the line "
            f"'mcp-name: {name}' to the README before publishing",
        )
    ]
