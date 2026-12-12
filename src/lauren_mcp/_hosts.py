"""Per-host MCP compatibility profiles.

Ten agent hosts, each with the file it reads, the top-level key it wants, the
transports it accepts and the capabilities it actually implements. The registry is
data, evidenced row by row, so a host quirk is a table cell rather than a branch in
the emitter.

The only thing that changes behaviour is :func:`capabilities_for`: a profile can
*subtract* a capability the host does not implement, before it is advertised. With no
profile supplied the expression is exactly today's, which is the compatibility
argument for the server half.

A host marked provisional or "not documented" upstream is treated as *unsupported*:
advertising something a host lacks strands a user with a dead URI, while degrading
something it happens to support merely costs a nicer object.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

__all__ = [
    "CONFIG_FORMAT",
    "HostProfile",
    "HOST_PROFILES",
    "TRANSPORT",
    "capabilities_for",
    "get",
    "ids",
    "matrix",
]

#: Transports a profile may declare.
TRANSPORT = Literal["stdio", "streamable-http", "websocket"]
#: How a host stores its configuration.
CONFIG_FORMAT = Literal["json", "yaml", "sheet"]


@dataclass(frozen=True, slots=True)
class HostProfile:
    """One agent host, as evidenced by the landscape matrix."""

    id: str
    display_name: str
    evidence: tuple[str, ...]
    config_format: CONFIG_FORMAT
    top_level_key: str | None
    config_paths: tuple[str, ...]
    transports: frozenset[str]
    resources: bool
    prompts: bool
    resources_subscribe: bool = False
    ui_payload: Literal["yes", "no", "unknown"] = "unknown"
    deferred_tools: bool = False
    instructions_limit: int | None = None
    description_limit: int | None = None
    output_warn_tokens: int | None = None
    output_cap_tokens: int | None = None
    #: Body shapes beyond the evidence matrix, by name.
    provisional: tuple[str, ...] = ()
    notes: str = ""


def _p(*, subscribe: bool = False, **kw: object) -> HostProfile:
    return HostProfile(resources_subscribe=subscribe, **kw)  # type: ignore[arg-type]


HOST_PROFILES: dict[str, HostProfile] = {
    "claude-desktop": HostProfile(
        id="claude-desktop",
        display_name="Claude Desktop",
        evidence=("E-190",),
        config_format="json",
        top_level_key="mcpServers",
        config_paths=("{appdata}/Claude/claude_desktop_config.json",),
        transports=frozenset({"stdio"}),
        resources=True,
        prompts=True,
    ),
    "claude-code": HostProfile(
        id="claude-code",
        display_name="Claude Code",
        evidence=("E-191", "E-191a", "E-191b", "E-191c", "E-191d"),
        config_format="json",
        top_level_key="mcpServers",
        config_paths=("{project}/.mcp.json", "{home}/.claude.json"),
        transports=frozenset({"stdio", "streamable-http", "websocket"}),
        resources=True,
        prompts=True,
        resources_subscribe=True,
        deferred_tools=True,
        instructions_limit=4096,
        description_limit=16384,
        output_warn_tokens=10000,
        output_cap_tokens=25000,
        provisional=("remote-block",),
        notes="defers tool definitions by default (E-191a)",
    ),
    "cursor": HostProfile(
        id="cursor",
        display_name="Cursor",
        evidence=("E-192",),
        config_format="json",
        top_level_key="mcpServers",
        config_paths=("{home}/.cursor/mcp.json", "{project}/.cursor/mcp.json"),
        transports=frozenset({"stdio", "streamable-http", "websocket"}),
        resources=True,
        prompts=True,
        notes="two valid locations; the project file wins",
    ),
    "vscode": HostProfile(
        id="vscode",
        display_name="VS Code (Copilot)",
        evidence=("E-193",),
        config_format="json",
        top_level_key="servers",
        config_paths=("{project}/.vscode/mcp.json",),
        transports=frozenset({"stdio", "streamable-http"}),
        resources=True,
        prompts=True,
        notes='uses "servers" and an explicit "type": "stdio" / "http"',
    ),
    "devin": HostProfile(
        id="devin",
        display_name="Devin",
        evidence=("E-194",),
        config_format="json",
        top_level_key="mcpServers",
        config_paths=(
            "{project}/.devin/mcp_config.json",
            "{project}/.devin/mcp_config.local.json",
        ),
        transports=frozenset({"stdio", "streamable-http"}),
        # Not documented upstream: treat as unsupported rather than advertise a dead URI.
        resources=False,
        prompts=False,
        notes="unspecified upstream: treat as unsupported",
    ),
    "cline": HostProfile(
        id="cline",
        display_name="Cline",
        evidence=("E-196",),
        config_format="json",
        top_level_key="mcpServers",
        config_paths=("{home}/.cline/data/settings/cline_mcp_settings.json",),
        transports=frozenset({"stdio", "streamable-http"}),
        resources=True,
        prompts=True,
    ),
    "continue": HostProfile(
        id="continue",
        display_name="Continue",
        evidence=("E-197",),
        config_format="yaml",
        top_level_key="mcpServers",
        config_paths=("{home}/.continue/config.yaml",),
        transports=frozenset({"stdio", "streamable-http"}),
        resources=True,
        prompts=True,
        provisional=("body",),
        notes="YAML, not JSON; the list body shape is not evidenced",
    ),
    "gemini-cli": HostProfile(
        id="gemini-cli",
        display_name="Gemini CLI",
        evidence=("E-199",),
        config_format="json",
        top_level_key="mcpServers",
        config_paths=("{home}/.gemini/settings.json",),
        transports=frozenset({"stdio", "streamable-http"}),
        resources=True,
        prompts=True,
        notes='the remote key is "httpUrl", not "url"',
    ),
    "zed": HostProfile(
        id="zed",
        display_name="Zed",
        evidence=("E-195",),
        config_format="json",
        top_level_key="context_servers",
        config_paths=("{project}/.zed/settings.json",),
        transports=frozenset({"stdio"}),
        resources=True,
        prompts=True,
        notes='"context_servers" with "source": "custom"',
    ),
    "chatgpt": HostProfile(
        id="chatgpt",
        display_name="ChatGPT (connectors)",
        evidence=("E-198",),
        config_format="sheet",
        top_level_key=None,
        config_paths=(),
        transports=frozenset({"streamable-http"}),
        resources=False,
        prompts=False,
        notes="connector setup only: Streamable HTTP, OAuth, no local file",
    ),
}


def get(host_id: str) -> HostProfile:
    """Return the profile for *host_id*; raises ``KeyError`` rather than guessing."""
    try:
        return HOST_PROFILES[host_id]
    except KeyError:
        known = ", ".join(sorted(HOST_PROFILES))
        raise KeyError(f"unknown host profile {host_id!r}; known: {known}") from None


def ids() -> tuple[str, ...]:
    """Every profile id, sorted."""
    return tuple(sorted(HOST_PROFILES))


def matrix() -> tuple[HostProfile, ...]:
    """Every profile, sorted by id, for ``lmcp hosts``."""
    return tuple(sorted(HOST_PROFILES.values(), key=lambda p: p.id))


def capabilities_for(host_id: str | None) -> tuple[bool, bool, bool]:
    """``(resources, prompts, resources_subscribe)`` to advertise for *host_id*.

    ``None`` means "no profile": ``(True, True, True)``, which reproduces today's
    expression exactly.  A profile can only subtract.
    """
    if host_id is None:
        return True, True, True
    profile = get(host_id)
    return profile.resources, profile.prompts, profile.resources_subscribe
