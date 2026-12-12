"""Sub-command implementations for the ``lmcp`` CLI.

Each public function (``run``, ``dev``, ``inspect_cmd``, ``call``, ``install``) is
registered on the Typer app in ``cli/__init__.py``.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Annotated, Any

import typer

from lauren_mcp.cli._resolve import resolve_server_class

# ---------------------------------------------------------------------------
# lmcp run
# ---------------------------------------------------------------------------


def run(
    file_spec: Annotated[str, typer.Argument(help="file.py or file.py:ClassName")],
    transport: Annotated[str, typer.Option(help="ws | sse | streamable | all")] = "ws",
    host: Annotated[str, typer.Option(help="Bind host")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Bind port")] = 8000,
    env_file: Annotated[str | None, typer.Option(help=".env file path")] = None,
    reload: Annotated[bool, typer.Option(help="Hot-reload (not yet implemented)")] = False,
    stdio: Annotated[bool, typer.Option(help="Serve MCP over stdin/stdout")] = False,
    host_profile: Annotated[
        str | None,
        typer.Option("--host-profile", help="Host profile id; subtracts unsupported caps"),
    ] = None,
) -> None:
    """Start an MCP server from a Python source file."""
    _load_env(env_file)
    if reload:
        typer.echo("Warning: --reload is not yet implemented; running without reload.")
    server_cls = resolve_server_class(file_spec)
    if stdio:
        _start_stdio_server(server_cls, transport=transport, host_profile=host_profile)
    else:
        _start_server(
            server_cls, transport=transport, host=host, port=port, host_profile=host_profile
        )


# ---------------------------------------------------------------------------
# lmcp dev
# ---------------------------------------------------------------------------


def dev(
    file_spec: Annotated[str, typer.Argument(help="file.py or file.py:ClassName")],
    transport: Annotated[str, typer.Option()] = "ws",
    host: Annotated[str, typer.Option()] = "127.0.0.1",
    port: Annotated[int, typer.Option()] = 8000,
    env_file: Annotated[str | None, typer.Option()] = None,
) -> None:
    """Start an MCP server in development mode (debug logging + verbose output)."""
    import logging  # noqa: PLC0415

    logging.basicConfig(level=logging.DEBUG)
    _load_env(env_file)
    server_cls = resolve_server_class(file_spec)
    typer.echo(f"[lmcp dev] Starting {server_cls.__name__} on {host}:{port} ({transport})")
    _start_server(server_cls, transport=transport, host=host, port=port, log_level="debug")


# ---------------------------------------------------------------------------
# lmcp inspect
# ---------------------------------------------------------------------------


def inspect_cmd(
    file_spec_or_url: Annotated[
        str,
        typer.Argument(
            help="file.py, file.py:ClassName, or ws://host:port/path/ws (omit with --features)"
        ),
    ] = "",
    transport: Annotated[str, typer.Option()] = "ws",
    features: Annotated[
        bool,
        typer.Option("--features", help="Print the feature lifecycle table and exit"),
    ] = False,
    presentation: Annotated[
        bool,
        typer.Option(
            "--presentation", help="Show the bytes and estimated tokens a host would receive"
        ),
    ] = False,
    mode: Annotated[str | None, typer.Option("--mode", help="full | compact")] = None,
    chars_per_token: Annotated[
        float, typer.Option("--chars-per-token", help="Estimator ratio (default 3.6)")
    ] = 3.6,
    as_json: Annotated[bool, typer.Option("--json", help="Emit the presentation as JSON")] = False,
) -> None:
    """Connect to an MCP server and list its tools, resources, and prompts."""
    if features:
        from lauren_mcp.lifecycle import FEATURES  # noqa: PLC0415

        typer.echo("Feature lifecycle (deprecated features keep working):")
        for record in sorted(FEATURES.values(), key=lambda r: r.key):
            state = record.status.value
            if record.is_deprecated:
                state = f"deprecated since {record.deprecated_in}"
            typer.echo(f"  {record.key}: {state} — {record.title}")
        return
    if presentation:
        asyncio.run(
            _inspect_presentation(
                file_spec_or_url,
                transport,
                mode=mode,
                chars_per_token=chars_per_token,
                as_json=as_json,
            )
        )
        return
    if not file_spec_or_url:
        raise typer.BadParameter("a server file or URL is required unless --features is given")
    asyncio.run(_inspect_async(file_spec_or_url, transport))


async def _inspect_async(file_spec_or_url: str, transport: str) -> None:
    from lauren_mcp._client._factory import McpServer  # noqa: PLC0415

    if file_spec_or_url.startswith(("ws://", "wss://", "http://", "https://")):
        client = _make_remote_client(McpServer, file_spec_or_url, transport)
    else:
        # Local file spec: run server in subprocess and connect via stdio.
        server_cls = resolve_server_class(file_spec_or_url)
        script = _make_stdio_script(server_cls, transport)
        client = McpServer.stdio([sys.executable, "-c", script], max_retries=0)
    try:
        await client.connect()

        tools = await client.list_tools()
        resources = await client.list_resources()
        prompts = await client.list_prompts()

        typer.echo(f"\nTools ({len(tools)}):")
        for t in tools:
            typer.echo(f"  {t.name}: {t.description}")

        typer.echo(f"\nResources ({len(resources)}):")
        for r in resources:
            typer.echo(f"  {r.uri}: {r.name}")

        typer.echo(f"\nPrompts ({len(prompts)}):")
        for p in prompts:
            typer.echo(f"  {p.name}: {p.description}")
    finally:
        await client.close()


# ---------------------------------------------------------------------------
# lmcp call
# ---------------------------------------------------------------------------


def call(
    file_spec_or_url: Annotated[
        str,
        typer.Argument(help="file.py, file.py:ClassName, or ws://host:port/path/ws"),
    ],
    tool_name: Annotated[str, typer.Argument(help="Tool name to invoke")],
    arg: Annotated[
        list[str] | None,
        typer.Option(help="KEY=VALUE arguments (repeatable)"),
    ] = None,
    transport: Annotated[str, typer.Option()] = "ws",
) -> None:
    """Call a tool by name and print the result as JSON."""
    kwargs: dict[str, object] = {}
    for kv in arg or []:
        if "=" not in kv:
            typer.echo(f"Error: argument {kv!r} must be KEY=VALUE", err=True)
            raise typer.Exit(code=1)
        k, v = kv.split("=", 1)
        # Try JSON-parsing the value so users can pass integers/booleans.
        try:
            parsed: object = json.loads(v)
        except (json.JSONDecodeError, ValueError):
            parsed = v
        kwargs[k] = parsed
    asyncio.run(_call_async(file_spec_or_url, tool_name, kwargs, transport))


async def _call_async(
    file_spec_or_url: str,
    tool_name: str,
    arguments: dict[str, object],
    transport: str,
) -> None:
    from lauren_mcp._client._factory import McpServer  # noqa: PLC0415

    if file_spec_or_url.startswith(("ws://", "wss://", "http://", "https://")):
        client = _make_remote_client(McpServer, file_spec_or_url, transport)
    else:
        server_cls = resolve_server_class(file_spec_or_url)
        script = _make_stdio_script(server_cls, transport)
        client = McpServer.stdio([sys.executable, "-c", script], max_retries=0)
    try:
        await client.connect()

        result = await client.call_tool(tool_name, arguments)
        typer.echo(json.dumps(result, indent=2, default=str))
    finally:
        await client.close()


def _make_remote_client(factory: Any, url: str, transport: str) -> Any:
    """Create the client matching a remote URL and requested transport."""

    if url.startswith(("ws://", "wss://")):
        return factory.ws(url)
    if transport == "sse":
        return factory.http(url)
    return factory.streamable_http(url)


# ---------------------------------------------------------------------------
# lmcp install
# ---------------------------------------------------------------------------


def install(
    file_spec: Annotated[str, typer.Argument(help="file.py or file.py:ClassName")],
    name: Annotated[str | None, typer.Option(help="Server name in config")] = None,
    client: Annotated[str, typer.Option(help="claude | cursor")] = "claude",
) -> None:
    """Register this server in Claude Desktop's or Cursor's MCP config."""
    server_cls = resolve_server_class(file_spec)
    server_name = name or server_cls.__name__
    config_path = _get_config_path(client)
    _write_mcp_config(config_path, server_name, _absolute_file_spec(file_spec))
    typer.echo(f"Registered {server_name!r} in {config_path}")


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _load_env(env_file: str | None) -> None:
    if env_file is None:
        return
    try:
        from dotenv import load_dotenv  # noqa: PLC0415

        load_dotenv(env_file)
    except ImportError:
        typer.echo(
            "Warning: python-dotenv not installed; --env-file ignored.\n"
            "Install with: pip install 'lauren-mcp[cli]'",
            err=True,
        )


def _start_server(
    server_cls: type,  # type: ignore[type-arg]
    *,
    transport: str,
    host: str,
    port: int,
    log_level: str = "info",
    host_profile: str | None = None,
) -> None:
    try:
        import uvicorn  # noqa: PLC0415
    except ImportError:
        typer.echo("uvicorn is required; install with: pip install 'lauren-mcp[cli]'", err=True)
        raise typer.Exit(code=1)  # noqa: B904

    from lauren import LaurenFactory, module  # noqa: PLC0415

    from lauren_mcp.server._module import McpServerModule  # noqa: PLC0415

    @module(
        imports=[
            McpServerModule.for_root(server_cls, transport=transport, host_profile=host_profile)
        ]
    )
    class _AppModule:
        pass

    app = LaurenFactory.create(_AppModule)
    uvicorn.run(app, host=host, port=port, log_level=log_level)


def _start_stdio_server(
    server_cls: type,  # type: ignore[type-arg]
    *,
    transport: str,
    host_profile: str | None = None,
) -> None:
    """Build a Lauren app and serve it over MCP's stdio protocol."""

    from lauren import LaurenFactory, module  # noqa: PLC0415

    from lauren_mcp._server._stdio import run_stdio_server  # noqa: PLC0415
    from lauren_mcp.server._module import McpServerModule  # noqa: PLC0415

    @module(
        imports=[
            McpServerModule.for_root(server_cls, transport=transport, host_profile=host_profile)
        ]
    )
    class _AppModule:
        pass

    app = LaurenFactory.create(_AppModule)
    asyncio.run(run_stdio_server(app))


def _make_stdio_script(server_cls: type, transport: str) -> str:  # type: ignore[type-arg]
    """Build a ``python -c`` script string that runs *server_cls* over stdio."""
    module_name = server_cls.__module__
    class_name = server_cls.__name__
    module = sys.modules.get(module_name)
    module_file = getattr(module, "__file__", None)
    module_path = Path(module_file).resolve().parent if module_file else None
    path_setup = f"sys.path.insert(0, {str(module_path)!r})\n" if module_path is not None else ""
    return (
        "import sys\n"
        f"{path_setup}"
        "import importlib\n"
        f"_m = importlib.import_module({module_name!r})\n"
        f"from lauren import LaurenFactory, module\n"
        f"from lauren_mcp.server._module import McpServerModule\n"
        f"@module(imports=[McpServerModule.for_root(_m.{class_name}, transport='{transport}')])\n"
        f"class _App: pass\n"
        f"import asyncio\n"
        f"from lauren_mcp._server._stdio import run_stdio_server\n"
        f"asyncio.run(run_stdio_server(LaurenFactory.create(_App)))\n"
    )


def _get_config_path(client_name: str) -> str:
    import os  # noqa: PLC0415
    import platform  # noqa: PLC0415

    system = platform.system()
    if client_name == "claude":
        if system == "Darwin":
            base = os.path.expanduser("~/Library/Application Support/Claude")
        elif system == "Windows":
            base = os.environ.get("APPDATA", os.path.expanduser("~"))
            base = os.path.join(base, "Claude")
        else:
            # Linux / WSL
            base = os.path.expanduser("~/.config/claude")
        return os.path.join(base, "claude_desktop_config.json")
    elif client_name == "cursor":
        if system == "Darwin":
            base = os.path.expanduser("~/Library/Application Support/Cursor")
        elif system == "Windows":
            base = os.environ.get("APPDATA", "")
            base = os.path.join(base, "Cursor")
        else:
            base = os.path.expanduser("~/.config/Cursor")
        return os.path.join(base, "mcp.json")
    else:
        typer.echo(f"Unknown client {client_name!r}; expected 'claude' or 'cursor'", err=True)
        raise typer.Exit(code=1)


def _write_mcp_config(config_path: str, server_name: str, file_spec: str) -> None:
    import json as _json  # noqa: PLC0415
    from pathlib import Path as _Path  # noqa: PLC0415

    path = _Path(config_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    existing: dict[str, object] = {}
    if path.exists():
        try:  # noqa: SIM105
            existing = _json.loads(path.read_text())
        except Exception:
            pass

    servers = existing.setdefault("mcpServers", {})
    assert isinstance(servers, dict)
    servers[server_name] = {
        "command": sys.executable,
        "args": ["-m", "lauren_mcp.cli", "run", file_spec, "--stdio"],
    }
    path.write_text(_json.dumps(existing, indent=2))


def _absolute_file_spec(file_spec: str) -> str:
    """Make a file spec independent of the MCP host client's working directory."""

    if ":" in file_spec:
        file_part, class_name = file_spec.rsplit(":", 1)
        return f"{Path(file_part).resolve()}:{class_name}"
    return str(Path(file_spec).resolve())


def conformance(
    scenario: Annotated[list[str] | None, typer.Option(help="Scenario id; repeatable")] = None,
    transport: Annotated[str, typer.Option(help="stdio | streamable | all")] = "all",
    era: Annotated[str, typer.Option(help="legacy | modern | all")] = "legacy",
    official: Annotated[
        bool,
        typer.Option(
            "--official/--no-official",
            help="Also run the official suite via npx (needs network + Node; LMCP_NETWORK_TESTS=1)",
        ),
    ] = False,
    update_baseline: Annotated[
        bool, typer.Option("--update-baseline", help="Rewrite tests/conformance/baseline.json")
    ] = False,
    list_only: Annotated[bool, typer.Option("--list", help="List scenario ids and exit")] = False,
) -> None:
    """Run the repo conformance scenarios and compare against the baseline.

    Needs a source checkout (the scenarios live in tests/conformance).

    Exit codes: 0 gate passed, 1 gate failed, 2 environment problem
    (missing Node with --official, unreadable baseline).
    """
    from lauren_mcp.conformance import run_cli  # noqa: PLC0415

    raise typer.Exit(
        code=run_cli(
            scenarios=scenario or [],
            transport=transport,
            era=era,
            official=official,
            update_baseline=update_baseline,
            list_only=list_only,
        )
    )


async def _inspect_presentation(
    file_spec_or_url: str,
    transport: str,
    *,
    mode: str | None,
    chars_per_token: float,
    as_json: bool,
) -> None:
    """Render the catalogue as a host would receive it, with byte/token totals."""
    import json as _json  # noqa: PLC0415

    from lauren_mcp._client._factory import McpServer  # noqa: PLC0415
    from lauren_mcp.server._presentation import (  # noqa: PLC0415
        PresentationHint,
        PresentationPolicy,
        chars_over_four,
        project_entry,
        toolset_digest,
    )

    policy = PresentationPolicy(
        mode="compact" if mode == "compact" else "full",
        chars_per_token=chars_per_token,
        estimator=lambda text: chars_over_four(text, chars_per_token),
    )
    if file_spec_or_url.startswith(("ws://", "wss://", "http://", "https://")):
        client = _make_remote_client(McpServer, file_spec_or_url, transport)
    else:
        server_cls = resolve_server_class(file_spec_or_url)
        script = _make_stdio_script(server_cls, transport)
        client = McpServer.stdio([sys.executable, "-c", script], max_retries=0)

    await client.connect()
    try:
        tools = await client.list_tools()
    finally:
        await client.close()

    rows: list[dict[str, Any]] = []
    entries: list[dict[str, Any]] = []
    for tool in tools:
        entry = {
            "name": tool.name,
            "description": tool.description,
            "inputSchema": tool.inputSchema,
        }
        projected = project_entry(entry, PresentationHint(), policy, mode=policy.mode)
        text = _json.dumps(projected, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        entries.append(projected)
        rows.append(
            {
                "name": tool.name,
                "bytes": len(text.encode()),
                "est_tokens": policy.estimator(text),
                "desc_chars": len(str(projected.get("description") or "")),
            }
        )
    payload = _json.dumps(entries, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    summary = {
        "mode": policy.mode,
        "tools": rows,
        "total_bytes": len(payload.encode()),
        "total_est_tokens": policy.estimator(payload),
        "digest": toolset_digest(entries, policy=policy),
    }
    if as_json:
        typer.echo(_json.dumps(summary, indent=2))
        return
    typer.echo(f"mode    {summary['mode']}")
    typer.echo("tool                 bytes  est_tokens  desc_chars")
    for row in rows:
        typer.echo(
            f"{row['name']:<20} {row['bytes']:>6} {row['est_tokens']:>11} {row['desc_chars']:>11}"
        )
    typer.echo(f"tools/list total     {summary['total_bytes']:,} bytes  digest {summary['digest']}")
    typer.echo(
        f"footnote: est_tokens is chars/{chars_per_token} - approximate, "
        "+/-20% on mixed prose/JSON."
    )


# ---------------------------------------------------------------------------
# lmcp hosts
# ---------------------------------------------------------------------------


def hosts_cmd(
    as_json: Annotated[bool, typer.Option("--json", help="Dump the registry as JSON")] = False,
    include_unverified: Annotated[
        bool, typer.Option("--include-unverified", help="Also list hosts with no profile")
    ] = False,
) -> None:
    """List the per-host MCP compatibility profiles."""
    from dataclasses import asdict  # noqa: PLC0415

    from lauren_mcp._hosts import HOST_PROFILES, matrix  # noqa: PLC0415

    if as_json:
        typer.echo(json.dumps([asdict(p) for p in matrix()], default=list, indent=2))
        return
    for p in matrix():
        caps = "R" if p.resources else "-"
        caps += "P" if p.prompts else "-"
        transports = ",".join(sorted(p.transports))
        path = p.config_paths[0] if p.config_paths else "(sheet)"
        typer.echo(
            f"{p.id:<15} {p.display_name:<22} {path:<48} "
            f"{p.top_level_key or '-':<17} {transports:<28} {caps} "
            f"{','.join(p.evidence)}"
        )
    if include_unverified:
        typo = "jetbrains"
        typer.echo(f"{typo} — no profile: evidence marked [U]", err=False)
    else:
        typer.echo("\njetbrains — no profile: evidence marked [U] (E-199b)", err=False)
    if not HOST_PROFILES:
        raise typer.Exit(code=1)


def init_cmd(
    file_spec: Annotated[str, typer.Argument(help="file.py or file.py:ClassName")],
    host: Annotated[str | None, typer.Option("--host", help="Host profile id")] = None,
    all_hosts: Annotated[
        bool, typer.Option("--all-hosts", help="Write every host's artefact")
    ] = False,
    transport: Annotated[str, typer.Option(help="stdio | http")] = "stdio",
    name: Annotated[str | None, typer.Option(help="Server name in the config")] = None,
    print_only: Annotated[bool, typer.Option("--print", help="Print, do not write")] = False,
    out: Annotated[
        str | None, typer.Option("--out", help="Directory for --all-hosts trees")
    ] = None,
    force: Annotated[bool, typer.Option("--force", help="Overwrite an unparsable file")] = False,
) -> None:
    """Emit this server's configuration for one host (or all of them)."""
    from lauren_mcp._host_emit import render  # noqa: PLC0415
    from lauren_mcp._hosts import HOST_PROFILES, get, matrix  # noqa: PLC0415

    spec = _absolute_file_spec(file_spec)
    server_name = name or "filesystem"

    if all_hosts:
        target = Path(out or ".")
        target.mkdir(parents=True, exist_ok=True)
        written = 0
        for profile in matrix():
            emitted = render(profile, spec, transport=transport, server_name=server_name)
            if emitted.path is None:
                (target / f"{profile.id}.md").write_text(emitted.text)
                continue
            relative = emitted.path.lstrip("/").replace("{project}/", "").replace("{home}/", "")
            dest = target / profile.id / relative
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(emitted.text)
            written += 1
        sheets = len(HOST_PROFILES) - written
        typer.echo(f"Wrote {written} host artefacts and {sheets} sheet(s) to {target}")
        return

    if not host:
        typer.echo("Either --host PROFILE or --all-hosts is required", err=True)
        raise typer.Exit(code=2)
    profile = get(host)
    emitted = render(profile, spec, transport=transport, server_name=server_name)

    if print_only or emitted.path is None:
        typer.echo(emitted.text)
    else:
        dest = Path(emitted.path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists() and not force:
            existing = _load_json_object(dest)
            if existing is None:
                typer.echo(
                    f"{dest} exists and does not parse; pass --force to overwrite it", err=True
                )
                raise typer.Exit(code=1)
            existing.update(json.loads(emitted.text))
            dest.write_text(json.dumps(existing, indent=2))
        else:
            dest.write_text(emitted.text)
        typer.echo(f"Wrote {dest}")
    for note in emitted.notes:
        typer.echo(f"note: {note}")


def _load_json_object(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text())
    except Exception:
        return None
    return data if isinstance(data, dict) else None
