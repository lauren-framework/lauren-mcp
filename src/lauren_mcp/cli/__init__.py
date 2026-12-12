"""Lauren MCP CLI entry point.

Install with ``pip install 'lauren-mcp[cli]'`` then run ``lmcp --help``.
"""

from __future__ import annotations

import typer

app = typer.Typer(
    name="lmcp",
    help="lauren-mcp development CLI.",
    no_args_is_help=True,
)

from lauren_mcp.cli._commands import (  # noqa: E402, F401
    call,
    conformance,
    dev,
    hosts_cmd,
    init_cmd,
    inspect_cmd,
    install,
    run,
)

app.command("run")(run)
app.command("dev")(dev)
app.command("inspect")(inspect_cmd)
app.command("call")(call)
app.command("install")(install)
app.command("conformance")(conformance)
app.command("hosts")(hosts_cmd)
app.command("init")(init_cmd)
from lauren_mcp.cli._registry import init as _registry_init  # noqa: E402, F401
from lauren_mcp.cli._registry import validate as _registry_validate  # noqa: E402, F401

app.command("registry-init")(_registry_init)
app.command("registry-validate")(_registry_validate)
