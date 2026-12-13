"""Lauren dependency injection on @mcp_server classes.

An ``@mcp_server`` class is a Lauren ``@injectable`` singleton, so it is
constructed by the DI container and can take constructor dependencies like any
other injectable.  These tests pin that contract down:

* constructor injection reaches the server instance the handlers run against
* a singleton dependency is shared across tool calls (same object identity)
* per-tool guards declared with ``@use_guards`` are resolved from DI and their
  denial is enforced (``FORBIDDEN``), not merely ignored
* DI-provided parameters and ``McpToolContext`` coexist in one signature, and
  ``McpToolContext`` stays out of the JSON schema
* a missing provider fails loudly at startup, and a singleton depending on a
  transient is rejected as a scope violation — the two mistakes a user is most
  likely to make.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from lauren import (
    LaurenFactory,
    Scope,
    injectable,
    module,
    set_metadata,
    use_guards,
)
from lauren.testing import TestClient, WsTestClient

from lauren_mcp import (
    McpExecutionContext,
    McpServerModule,
    McpToolContext,
    mcp_server,
    mcp_tool,
)

pytestmark = pytest.mark.asyncio


async def _handshake(conn: Any, req_id: int = 1) -> dict:
    await conn.send_json(
        {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        }
    )
    resp = await asyncio.wait_for(conn.receive_json(), timeout=5.0)
    await conn.send_json({"jsonrpc": "2.0", "method": "notifications/initialized"})
    return resp


async def _call(conn: Any, name: str, args: dict[str, Any] | None = None, req_id: int = 2) -> dict:
    await conn.send_json(
        {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": args or {}},
        }
    )
    return await asyncio.wait_for(conn.receive_json(), timeout=5.0)


async def _drain_until_response(conn: Any, req_id: int) -> dict:
    """Read until the reply with *req_id* arrives, skipping notifications.

    A tool that calls ``ctx.info`` emits ``notifications/message`` before its
    response, so a bare ``receive_json`` would return the notification.
    """
    while True:
        msg = await asyncio.wait_for(conn.receive_json(), timeout=5.0)
        if msg.get("id") == req_id:
            return msg


# ---------------------------------------------------------------------------
# Shared injectables
# ---------------------------------------------------------------------------


@injectable(scope=Scope.SINGLETON)
class Counter:
    def __init__(self) -> None:
        self.n = 0

    def bump(self) -> int:
        self.n += 1
        return self.n


@injectable(scope=Scope.TRANSIENT)
class Transient:
    """Illegal dependency for a singleton — used to prove the check fires."""

    def __init__(self) -> None:
        self.value = 1


@injectable()
class Service:
    def __init__(self) -> None:
        self.tag = "svc"

    def work(self, x: str) -> str:
        return f"{self.tag}:{x}"


@injectable()
class _MetadataGuard:
    """Denies unless the tool was marked ``allow=True`` in its metadata."""

    async def can_activate(self, ctx: McpExecutionContext) -> bool:
        return ctx.get_metadata("allow") is True


# ---------------------------------------------------------------------------
# Servers
# ---------------------------------------------------------------------------


@mcp_server("/di-probe")
class ProbeServer:
    def __init__(self, counter: Counter) -> None:
        self.counter = counter

    @mcp_tool()
    async def bump(self) -> dict:
        """Increment the injected singleton and report instance identity."""
        return {
            "count": self.counter.bump(),
            "server_id": id(self),
            "counter_id": id(self.counter),
        }


@mcp_server("/di-guard")
class GuardedServer:
    def __init__(self, service: Service) -> None:
        self.service = service

    @set_metadata("allow", False)
    @use_guards(_MetadataGuard)
    @mcp_tool()
    async def blocked(self) -> str:
        """Never runs — the guard denies."""
        return "LEAKED"

    @set_metadata("allow", True)
    @use_guards(_MetadataGuard)
    @mcp_tool()
    async def allowed(self) -> str:
        """Runs — the guard allows."""
        return "ran"

    @use_guards(_MetadataGuard)
    @set_metadata("allow", True)
    @mcp_tool()
    async def mixed(self, text: str, ctx: McpToolContext) -> dict:
        """Injected service, a declared tool input, and the tool context."""
        await ctx.info("checking")
        return {"svc": self.service.work(text), "text": text}


@mcp_server("/di-missing")
class MissingDepServer:
    def __init__(self, absent: Service) -> None:
        self.absent = absent

    @mcp_tool()
    async def ping(self) -> str:
        """Ping."""
        return "pong"


# ---------------------------------------------------------------------------
# 1. Constructor injection
# ---------------------------------------------------------------------------


class TestConstructorInjection:
    async def test_injected_singleton_is_reused_across_tool_calls(self) -> None:
        @module(imports=[McpServerModule.for_root(ProbeServer, providers=[Counter])])
        class App:
            pass

        app = LaurenFactory.create(App)
        TestClient(app)
        async with WsTestClient(app).connect("/di-probe/ws") as conn:
            await _handshake(conn)
            first = await _call(conn, "bump", req_id=2)
            second = await _call(conn, "bump", req_id=3)

        a = first["result"]["structuredContent"]
        b = second["result"]["structuredContent"]

        # The singleton counts up rather than restarting: one Counter instance.
        assert (a["count"], b["count"]) == (1, 2)
        # Same server instance and same dependency for both calls.
        assert a["server_id"] == b["server_id"]
        assert a["counter_id"] == b["counter_id"]

    async def test_missing_provider_fails_loudly_at_startup(self) -> None:
        @module(imports=[McpServerModule.for_root(MissingDepServer)])
        class App:
            pass

        from lauren.exceptions import MissingProviderError

        with pytest.raises(MissingProviderError):
            LaurenFactory.create(App)

    async def test_singleton_may_not_depend_on_transient(self) -> None:
        @mcp_server("/di-bad-scope")
        class BadScopeServer:
            def __init__(self, transient: Transient) -> None:
                self.transient = transient

            @mcp_tool()
            async def ping(self) -> str:
                """Ping."""
                return "pong"

        @module(imports=[McpServerModule.for_root(BadScopeServer, providers=[Transient])])
        class App:
            pass

        from lauren.exceptions import DIScopeViolationError

        with pytest.raises(DIScopeViolationError):
            LaurenFactory.create(App)


# ---------------------------------------------------------------------------
# 2. Guards and tool context
# ---------------------------------------------------------------------------


class TestGuardsAndContext:
    def _app(self) -> Any:
        @module(
            imports=[
                McpServerModule.for_root(
                    GuardedServer, providers=[Service, _MetadataGuard]
                )
            ]
        )
        class App:
            pass

        app = LaurenFactory.create(App)
        TestClient(app)
        return app

    async def test_di_guard_denial_is_enforced(self) -> None:
        app = self._app()
        async with WsTestClient(app).connect("/di-guard/ws") as conn:
            await _handshake(conn)
            resp = await _call(conn, "blocked", req_id=2)

        assert "result" not in resp
        assert resp["error"]["data"]["type"] == "FORBIDDEN"

    async def test_di_guard_allowance_runs_the_tool(self) -> None:
        app = self._app()
        async with WsTestClient(app).connect("/di-guard/ws") as conn:
            await _handshake(conn)
            resp = await _call(conn, "allowed", req_id=2)

        assert resp["result"]["content"][0]["text"] == "ran"

    async def test_injected_service_coexists_with_tool_context(self) -> None:
        app = self._app()
        async with WsTestClient(app).connect("/di-guard/ws") as conn:
            await _handshake(conn)
            await conn.send_json(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "mixed", "arguments": {"text": "hi"}},
                }
            )
            resp = await _drain_until_response(conn, 2)

        assert resp["result"]["structuredContent"] == {"svc": "svc:hi", "text": "hi"}

    async def test_tool_context_is_absent_from_the_input_schema(self) -> None:
        app = self._app()
        async with WsTestClient(app).connect("/di-guard/ws") as conn:
            await _handshake(conn)
            await conn.send_json({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
            listing = await asyncio.wait_for(conn.receive_json(), timeout=5.0)

        tools = {t["name"]: t for t in listing["result"]["tools"]}
        props = tools["mixed"]["inputSchema"]["properties"]
        # The declared argument is there; the injected context is not.
        assert "text" in props
        assert "ctx" not in props
