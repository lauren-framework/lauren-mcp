"""Every result a modern peer receives carries the fields its type requires.

The reference is the 2026-07-28 schema's required (non-optional) members:
``CallToolResult.content``, ``GetPromptResult.messages``, ``ReadResourceResult.contents``,
``ListToolsResult.tools``, ``ListResourcesResult.resources``, ``ListPromptsResult.prompts``,
``CompleteResult.completion.values``, ``DiscoverResult.supportedVersions`` and
``CacheableResult.ttlMs``/``cacheScope`` on every cacheable result (the four list
methods and ``resources/read``), plus ``Result.resultType`` on every one.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from lauren import LaurenFactory, module
from lauren.testing import TestClient

from lauren_mcp import (
    Implementation,
    McpServerModule,
    ResourceAnnotations,
    TextContent,
    ToolAnnotations,
    mcp_completion,
    mcp_prompt,
    mcp_resource,
    mcp_server,
    mcp_tool,
)
from lauren_mcp._era import META_REVISION_KEY
from lauren_mcp._mcp_version import MODERN

_REQUIRED = {
    "tools/list": {"tools"},
    "resources/list": {"resources"},
    "prompts/list": {"prompts"},
    "resources/read": {"contents", "ttlMs", "cacheScope"},
    "prompts/get": {"messages"},
    "tools/call": {"content"},
    "completion/complete": {"completion"},
    "server/discover": {"supportedVersions", "capabilities", "ttlMs", "cacheScope"},
}

#: ``ReadResourceResult extends CacheableResult``, so the cache fields are required.
#: With no policy declared, a read advertises "do not cache" / private: a resource
#: body is per-caller and ``ttlMs`` must still be present (``0``), not omitted.
_CACHEABLE = {
    "tools/list": ("ttlMs", "cacheScope"),
    "resources/list": ("ttlMs", "cacheScope"),
    "prompts/list": ("ttlMs", "cacheScope"),
    "resources/read": ("ttlMs", "cacheScope"),
}


@mcp_server("/mcp")
class _Shapes:
    @mcp_tool()
    async def echo(self, text: str = "hi") -> str:
        """Echo."""
        return text

    @mcp_tool(annotations=ToolAnnotations(title="Titled Echo"))
    async def titled(self, text: str = "hi") -> str:
        """Echo, with a display title hint."""
        return text

    @mcp_tool(structured_output=False)
    async def annotated(self) -> TextContent:
        """Return one text block carrying annotations."""
        return TextContent(
            text="for the assistant",
            annotations=ResourceAnnotations(
                audience=["assistant"],
                priority=0.9,
                lastModified="2025-01-12T15:00:58Z",
            ),
        )

    @mcp_tool(task=True)
    async def reindex(self, path: str = ".") -> str:
        """May run as a task; the peer must ask."""
        return path

    @mcp_resource("mem://shapes/one")
    async def one(self) -> str:
        """A resource."""
        return "value"

    @mcp_prompt()
    async def ask(self, topic: str = "x") -> str:
        """A prompt."""
        return f"about {topic}"

    @mcp_completion(target="ref/prompt", argument="topic")
    async def topics(self, value: str) -> list[str]:
        """Complete the prompt's argument."""
        return [v for v in ("mcp", "lauren", "websockets") if v.startswith(value)]


@pytest.fixture(scope="module")
def client() -> TestClient:
    @module(imports=[McpServerModule.for_root(_Shapes, transport="streamable", stateless_http=True)])
    class _App:
        pass

    app = LaurenFactory.create(_App)
    TestClient(app)
    return TestClient(app)


def _modern(client: TestClient, method: str, params: dict[str, Any]) -> dict[str, Any]:
    body = {
        "jsonrpc": "2.0", "id": 1, "method": method,
        "params": {
            **params,
            "_meta": {
                META_REVISION_KEY: MODERN,
                "io.modelcontextprotocol/clientInfo": {"name": "t", "version": "0"},
                "io.modelcontextprotocol/clientCapabilities": {
                    "roots": {}, "elicitation": {}
                },
            },
        },
    }
    return client.post(
        "/mcp/", content=json.dumps(body).encode(),
        headers={"content-type": "application/json"},
    ).json()


_CALLS = [
    ("tools/list", {}),
    ("resources/list", {}),
    ("prompts/list", {}),
    ("resources/read", {"uri": "mem://shapes/one"}),
    ("prompts/get", {"name": "ask", "arguments": {"topic": "mcp"}}),
    ("tools/call", {"name": "echo", "arguments": {"text": "x"}}),
    ("completion/complete", {
        "ref": {"type": "ref/prompt", "name": "ask"},
        "argument": {"name": "topic", "value": "m"},
    }),
    ("server/discover", {}),
]


@pytest.mark.parametrize(("method", "params"), _CALLS, ids=[c[0] for c in _CALLS])
def test_result_has_its_required_fields(client: TestClient, method: str, params: dict[str, Any]) -> None:
    body = _modern(client, method, params)
    assert "result" in body, body
    result = body["result"]
    missing = _REQUIRED[method] - set(result)
    assert not missing, f"{method}: missing {sorted(missing)} (got {sorted(result)})"


@pytest.mark.parametrize(("method", "params"), _CALLS, ids=[c[0] for c in _CALLS])
def test_every_result_carries_result_type(client: TestClient, method: str, params: dict[str, Any]) -> None:
    """"Servers implementing this protocol version MUST include this field"."""
    body = _modern(client, method, params)
    assert "result" in body, body
    assert body["result"].get("resultType") == "complete"


def test_completion_values_is_a_list(client: TestClient) -> None:
    body = _modern(
        client,
        "completion/complete",
        {
            "ref": {"type": "ref/prompt", "name": "ask"},
            "argument": {"name": "topic", "value": "m"},
        },
    )
    assert "result" in body, body
    completion = body["result"]["completion"]
    assert isinstance(completion["values"], list)
    assert all(isinstance(v, str) for v in completion["values"])


@pytest.mark.parametrize("method", sorted(_CACHEABLE))
def test_cacheable_results_carry_cache_fields(client: TestClient, method: str) -> None:
    """``CacheableResult`` requires ``ttlMs`` and ``cacheScope``; both must be present."""
    params = {"uri": "mem://shapes/one"} if method == "resources/read" else {}
    body = _modern(client, method, params)
    assert "result" in body, body
    result = body["result"]
    assert set(_CACHEABLE[method]) <= set(result), result
    assert isinstance(result["ttlMs"], int) and not isinstance(result["ttlMs"], bool)
    assert result["cacheScope"] in ("public", "private")


def test_undeclared_read_advertises_no_cache_and_private(client: TestClient) -> None:
    """Default: a resource body is per-caller, so "do not cache" and ``private``."""
    body = _modern(client, "resources/read", {"uri": "mem://shapes/one"})
    assert "result" in body, body
    assert body["result"]["ttlMs"] == 0
    assert body["result"]["cacheScope"] == "private"


def test_modern_results_carry_server_info(client: TestClient) -> None:
    """The spec's SHOULD: every result names the server software in ``_meta``."""
    calls = (
        ("tools/list", {}),
        ("tools/call", {"name": "echo", "arguments": {"text": "x"}}),
    )
    for method, params in calls:
        result = _modern(client, method, params)["result"]
        assert result["_meta"]["io.modelcontextprotocol/serverInfo"] == {
            "name": "_Shapes",
            "version": "1.0.0",
        }, method


def test_modern_tools_list_keeps_handler_meta(client: TestClient) -> None:
    result = _modern(client, "tools/list", {})["result"]
    assert "lauren-mcp/toolsetDigest" in result["_meta"]


@mcp_server("/quiet")
class _Quiet:
    @mcp_tool()
    async def ping(self) -> str:
        """Ping."""
        return "pong"


def test_advertise_server_info_opt_out() -> None:
    @module(
        imports=[
            McpServerModule.for_root(
                _Quiet, transport="streamable", stateless_http=True, advertise_server_info=False
            )
        ]
    )
    class _QuietApp:
        pass

    app = LaurenFactory.create(_QuietApp)
    TestClient(app)
    quiet_client = TestClient(app)

    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/list",
        "params": {"_meta": {META_REVISION_KEY: MODERN}},
    }
    result = quiet_client.post(
        "/quiet/", content=json.dumps(body).encode(), headers={"content-type": "application/json"}
    ).json()["result"]
    assert "io.modelcontextprotocol/serverInfo" not in result.get("_meta", {})

def test_tools_list_advertises_task_support(client: TestClient) -> None:
    """``Tool.execution.taskSupport`` lets a peer discover task-capable tools."""
    body = _modern(client, "tools/list", {})
    assert "result" in body, body
    tools = {t["name"]: t for t in body["result"]["tools"]}
    # ``task=True`` may run as a task but does not require one.
    assert tools["reindex"]["execution"] == {"taskSupport": "optional"}
    # A plain tool omits ``execution``: the spec's default when absent is "forbidden".
    assert "execution" not in tools["echo"]


# ---------------------------------------------------------------------------
# Metadata fields the 2025-11-25 schema defines that we used to omit
# ---------------------------------------------------------------------------


def test_tool_annotations_title_serialises_when_set() -> None:
    """``ToolAnnotations.title`` is a valid spec field; emit it only when set."""
    assert ToolAnnotations(title="Search", readOnlyHint=True).to_dict() == {
        "title": "Search",
        "readOnlyHint": True,
        "destructiveHint": True,
        "idempotentHint": False,
        "openWorldHint": True,
    }
    # Unset: no key at all, so the wire shape is byte-identical to before.
    assert "title" not in ToolAnnotations(readOnlyHint=True).to_dict()


def test_tool_annotations_title_in_tools_list(client: TestClient) -> None:
    """A ``title=`` hint reaches ``tools/list`` under ``annotations``."""
    body = _modern(client, "tools/list", {})
    tools = {t["name"]: t for t in body["result"]["tools"]}
    assert tools["titled"]["annotations"]["title"] == "Titled Echo"


def test_implementation_description_and_website_url_serialise() -> None:
    """Both Implementation fields emit when set and are omitted otherwise."""
    full = Implementation(
        name="srv", version="1.2.3", description="A server", websiteUrl="https://example.test"
    ).to_dict()
    assert full["description"] == "A server"
    assert full["websiteUrl"] == "https://example.test"
    bare = Implementation(name="srv", version="1.2.3").to_dict()
    assert "description" not in bare and "websiteUrl" not in bare


def test_initialize_emits_server_description_and_website() -> None:
    """``initialize`` carries the server's own description/websiteUrl."""
    @mcp_server("/described")
    class _Described:
        @mcp_tool()
        async def ping(self) -> str:
            """Ping."""
            return "pong"

    @module(
        imports=[
            McpServerModule.for_root(
                _Described,
                transport="streamable",
                stateless_http=True,
                server_info=Implementation(
                    name="described",
                    version="2.0.0",
                    description="Does things",
                    websiteUrl="https://described.test",
                ),
            )
        ]
    )
    class _DescribedApp:
        pass

    app = LaurenFactory.create(_DescribedApp)
    TestClient(app)
    described_client = TestClient(app)
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "c", "version": "0"},
        },
    }
    server_info = described_client.post(
        "/described/",
        content=json.dumps(body).encode(),
        headers={"content-type": "application/json"},
    ).json()["result"]["serverInfo"]
    assert server_info["description"] == "Does things"
    assert server_info["websiteUrl"] == "https://described.test"


def test_content_block_annotations_round_trip(client: TestClient) -> None:
    """``annotations`` on a content block survive a real ``tools/call``."""
    body = _modern(client, "tools/call", {"name": "annotated", "arguments": {}})
    assert "result" in body, body
    block = body["result"]["content"][0]
    assert block["type"] == "text"
    assert block["annotations"] == {
        "audience": ["assistant"],
        "priority": 0.9,
        "lastModified": "2025-01-12T15:00:58Z",
    }


def test_content_block_without_annotations_omits_key(client: TestClient) -> None:
    body = _modern(client, "tools/call", {"name": "echo", "arguments": {"text": "x"}})
    block = body["result"]["content"][0]
    assert "annotations" not in block
