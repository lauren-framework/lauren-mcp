"""Serve the fixture: ``python -m tests.conformance._serve --transport stdio|streamable``."""

from __future__ import annotations

import argparse
import asyncio


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--transport", choices=["stdio", "streamable"], required=True)
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()

    from lauren import LaurenFactory, module

    from lauren_mcp.server._module import McpServerModule
    from tests.conformance._fixture_server import ConformanceServer

    # stdio is a process-level gateway over the same Lauren module; like `lmcp run
    # --stdio` it builds the app with the default ("ws") transport registration.
    transport = "ws" if args.transport == "stdio" else args.transport

    @module(imports=[McpServerModule.for_root(ConformanceServer, transport=transport)])
    class _AppModule:
        pass

    app = LaurenFactory.create(_AppModule)
    if args.transport == "stdio":
        from lauren_mcp._server._stdio import run_stdio_server

        asyncio.run(run_stdio_server(app))
    else:
        import uvicorn

        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
