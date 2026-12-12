"""Render a host profile into the exact file that host reads.

One emitter, one shape per host, all driven by :mod:`lauren_mcp._hosts`.  The
emitter never guesses a key: a profile that does not implement a capability is told
so, and a sheet host (ChatGPT) produces instructions rather than JSON because it has
no local file.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from lauren_mcp._hosts import HostProfile

__all__ = ["Emitted", "render"]


@dataclass(frozen=True, slots=True)
class Emitted:
    """One host artefact: where it goes, its key, and its rendered text."""

    path: str | None
    top_level_key: str | None
    text: str
    fmt: str
    notes: tuple[str, ...] = ()


def _command_block(server_name: str, file_spec: str) -> dict[str, Any]:
    return {
        "command": "python",
        "args": ["-m", "lauren_mcp.cli", "run", file_spec, "--stdio"],
    }


def _servers_object(profile: HostProfile, server_name: str, body: dict[str, Any]) -> dict[str, Any]:
    key = profile.top_level_key or "mcpServers"
    return {key: {server_name: body}}


def render(
    profile: HostProfile,
    file_spec: str,
    *,
    transport: str = "stdio",
    server_name: str = "filesystem",
    url: str = "http://127.0.0.1:8000/mcp",
) -> Emitted:
    """Render *profile*'s artefact for *file_spec* and *transport*."""
    if profile.config_format == "sheet":
        text = _render_sheet(profile, url)
        return Emitted(path=None, top_level_key=None, text=text, fmt="markdown")

    if transport == "http" or transport == "streamable-http":
        body: dict[str, Any] = {"url": url}
        if profile.id == "gemini-cli":
            body = {"httpUrl": url}
        elif (
            profile.id == "vscode" or profile.id == "claude-code" or profile.id == "claude-desktop"
        ):
            body = {"type": "http", "url": url}
    else:
        body = _command_block(server_name, file_spec)
        if profile.id == "vscode":
            body = {"type": "stdio", **body}
        elif profile.id == "zed":
            body = {"source": "custom", **body, "env": {}}

    document = _servers_object(profile, server_name, body)
    notes: list[str] = []
    if not profile.resources:
        notes.append(f"{profile.id} does not document resources; they are not advertised")
    if not profile.prompts:
        notes.append(f"{profile.id} does not document prompts; they are not advertised")

    if profile.config_format == "yaml":
        return Emitted(
            path=profile.config_paths[0] if profile.config_paths else None,
            top_level_key=profile.top_level_key,
            text=_render_yaml(profile, server_name, body),
            fmt="yaml",
            notes=tuple(notes),
        )
    return Emitted(
        path=profile.config_paths[0] if profile.config_paths else None,
        top_level_key=profile.top_level_key,
        text=json.dumps(document, indent=2),
        fmt="json",
        notes=tuple(notes),
    )


def _render_yaml(profile: HostProfile, server_name: str, body: dict[str, Any]) -> str:
    """Continue's ``mcpServers`` is a list of entries with a ``name``."""
    lines = ["mcpServers:"]
    lines.append(f"  - name: {server_name}")
    for key, value in body.items():
        if isinstance(value, list):
            lines.append(f"    {key}:")
            lines.extend(f"      - {item}" for item in value)
        elif isinstance(value, dict):
            lines.append(f"    {key}: {{}}")
        else:
            lines.append(f"    {key}: {value}")
    return "\n".join(lines) + "\n"


def _render_sheet(profile: HostProfile, url: str) -> str:
    return (
        f"# {profile.display_name} — MCP setup\n\n"
        "1. Serve this MCP server over **Streamable HTTP** at the `/mcp` path. "
        "stdio is not available to a hosted connector.\n"
        f"   Example endpoint: `{url}`\n"
        "2. Register that endpoint in the host's connector settings; registration is "
        "host-managed, so there is no local file to copy.\n"
        "3. Expect an OAuth challenge: lauren-mcp serves "
        "`/.well-known/oauth-authorization-server` and "
        "`/.well-known/oauth-protected-resource`.\n\n"
        "Resources and Prompts are unavailable on this host, so a tool must not depend "
        "on them; return the data as tool content instead.\n"
    )
