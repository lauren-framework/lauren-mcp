"""Templated resources are advertised as templates, not as concrete resources.

``Resource.uri`` must be a concrete URI; a URI with a placeholder belongs in
``ResourceTemplate.uriTemplate`` served by ``resources/templates/list``.  A client
that reads a template out of ``resources/list`` renders a resource it cannot read,
and cannot discover the template that would let it construct a valid URI.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from lauren import LaurenFactory, module
from lauren.testing import TestClient, WsTestClient

from lauren_mcp import McpServerModule, mcp_resource, mcp_server
from lauren_mcp._era import META_REVISION_KEY
from lauren_mcp._mcp_version import MODERN

pytestmark = pytest.mark.asyncio

_INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "t", "version": "0"},
    },
}
_INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}


@mcp_server("/mcp")
class _TemplatedServer:
    @mcp_resource("mem://conversations/{conversation_id}")
    async def conversation(self, conversation_id: str) -> str:
        """One conversation, selected by id."""
        return f"conversation {conversation_id}"

    @mcp_resource("mem://summary", name="summary")
    async def summary(self) -> str:
        """A concrete resource."""
        return "all conversations"


@mcp_server("/mcp-concrete")
class _ConcreteServer:
    @mcp_resource("mem://note/1")
    async def note(self) -> str:
        """A fixed note."""
        return "note"


def _build(server_cls: type, *, stateless: bool = False) -> object:
    app_module = type(  # a distinct name per app: Lauren keys modules by name
        f"_{server_cls.__name__}App",
        (),
        {},
    )
    app_module = module(
        imports=[
            McpServerModule.for_root(
                server_cls, transport="all", stateless_http=stateless
            )
        ]
    )(app_module)

    app = LaurenFactory.create(app_module)
    TestClient(app)  # trigger @post_construct before any transport is used
    return app


@pytest.fixture(scope="module")
def templated_app() -> object:
    return _build(_TemplatedServer, stateless=True)


@pytest.fixture(scope="module")
def concrete_app() -> object:
    return _build(_ConcreteServer, stateless=True)


async def _ws_rpc(
    app: object, method: str, req_id: int = 2, path: str = "/mcp/ws"
) -> dict:  # type: ignore[type-arg]
    async with WsTestClient(app).connect(path) as conn:  # type: ignore[arg-type]
        await conn.send_json(_INIT)
        await conn.receive_json()
        await conn.send_json(_INITIALIZED)
        await conn.send_json({"jsonrpc": "2.0", "id": req_id, "method": method})
        return await asyncio.wait_for(conn.receive_json(), timeout=5.0)


def _http(app: object, method: str, params: dict | None = None) -> dict:  # type: ignore[type-arg]
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
        "params": {
            **(params or {}),
            "_meta": {
                META_REVISION_KEY: MODERN,
                "io.modelcontextprotocol/clientInfo": {"name": "t", "version": "0"},
                "io.modelcontextprotocol/clientCapabilities": {},
            },
        },
    }
    return TestClient(app).post(  # type: ignore[arg-type]
        "/mcp/",
        content=json.dumps(body).encode(),
        headers={"content-type": "application/json"},
    ).json()


class TestResourcesList:
    async def test_templates_do_not_appear(self, templated_app: object) -> None:
        resp = await _ws_rpc(templated_app, "resources/list")
        uris = [r["uri"] for r in resp["result"]["resources"]]
        assert all("{" not in uri for uri in uris)
        assert "mem://conversations/{conversation_id}" not in uris

    async def test_concrete_resource_still_listed(self, templated_app: object) -> None:
        resp = await _ws_rpc(templated_app, "resources/list")
        assert [r["uri"] for r in resp["result"]["resources"]] == ["mem://summary"]

    async def test_concrete_only_server_is_unchanged(self, concrete_app: object) -> None:
        resp = await _ws_rpc(concrete_app, "resources/list", path="/mcp-concrete/ws")
        assert [r["uri"] for r in resp["result"]["resources"]] == ["mem://note/1"]


class TestResourceTemplatesList:
    async def test_method_exists(self, templated_app: object) -> None:
        resp = await _ws_rpc(templated_app, "resources/templates/list")
        assert "error" not in resp, resp
        assert "resourceTemplates" in resp["result"]

    async def test_template_is_unrendered(self, templated_app: object) -> None:
        resp = await _ws_rpc(templated_app, "resources/templates/list")
        templates = resp["result"]["resourceTemplates"]
        assert [t["uriTemplate"] for t in templates] == ["mem://conversations/{conversation_id}"]
        assert templates[0]["name"] == "conversation"
        assert "uri" not in templates[0]

    async def test_empty_for_concrete_only_server(self, concrete_app: object) -> None:
        resp = await _ws_rpc(
            concrete_app, "resources/templates/list", path="/mcp-concrete/ws"
        )
        assert resp["result"] == {"resourceTemplates": []}

    async def test_read_resolves_a_rendered_uri(self, templated_app: object) -> None:
        async with WsTestClient(templated_app).connect("/mcp/ws") as conn:  # type: ignore[arg-type]
            await conn.send_json(_INIT)
            await conn.receive_json()
            await conn.send_json(_INITIALIZED)
            await conn.send_json(
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "resources/read",
                    "params": {"uri": "mem://conversations/abc"},
                }
            )
            resp = await asyncio.wait_for(conn.receive_json(), timeout=5.0)
        assert resp["result"]["contents"][0]["text"] == "conversation abc"


class TestEraParity:
    async def test_modern_peer_gets_the_template(self, templated_app: object) -> None:
        body = _http(templated_app, "resources/templates/list")
        assert "error" not in body, body
        result = body["result"]
        assert result["resultType"] == "complete"
        assert [t["uriTemplate"] for t in result["resourceTemplates"]] == [
            "mem://conversations/{conversation_id}"
        ]

    async def test_modern_resources_list_has_no_template(self, templated_app: object) -> None:
        body = _http(templated_app, "resources/list")
        assert all("{" not in r["uri"] for r in body["result"]["resources"])
