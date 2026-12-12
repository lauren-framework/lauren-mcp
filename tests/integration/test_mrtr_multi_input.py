"""Several questions answered in one ``input_required`` round trip."""

from __future__ import annotations

import json
from typing import Any

from lauren import LaurenFactory, module
from lauren.testing import TestClient

from lauren_mcp import (
    McpServerModule,
    McpToolContext,
    MrtrStateCodec,
    mcp_server,
    mcp_tool,
)
from lauren_mcp._era import META_REVISION_KEY
from lauren_mcp._mcp_version import MODERN

_CODEC = MrtrStateCodec(secret=b"k" * 32)
_SCHEMA = {
    "type": "object",
    "properties": {"v": {"type": "string"}},
    "required": ["v"],
}


def _meta() -> dict[str, Any]:
    return {
        "_meta": {
            META_REVISION_KEY: MODERN,
            "io.modelcontextprotocol/clientInfo": {"name": "t", "version": "0"},
            "io.modelcontextprotocol/clientCapabilities": {"elicitation": {}},
        }
    }


@mcp_server("/mcp")
class _Batch:
    @mcp_tool()
    async def survey(self, ctx: McpToolContext) -> str:
        """Ask three questions as one round trip."""
        answers = await ctx.request_inputs(
            [
                {"key": "name", "message": "Name?", "schema": _SCHEMA},
                {"key": "city", "message": "City?", "schema": _SCHEMA},
                {"key": "job", "message": "Job?", "schema": _SCHEMA},
            ]
        )
        return "|".join(a["v"] for a in answers)


def _client() -> TestClient:
    @module(imports=[McpServerModule.for_root(_Batch, transport="streamable", mrtr_codec=_CODEC)])
    class _App:
        pass

    return TestClient(LaurenFactory.create(_App))


def _call(c: TestClient, **extra: Any) -> dict[str, Any]:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {**_meta(), "name": "survey", "arguments": {}, **extra}}
    return c.post("/mcp/", content=json.dumps(body).encode(),
                  headers={"content-type": "application/json"}).json()


def test_three_questions_arrive_in_one_round_trip() -> None:
    result = _call(_client())["result"]
    assert result["resultType"] == "input_required"
    assert set(result["inputRequests"]) == {"name", "city", "job"}
    assert len(result["requestState"]) > 0


def test_one_retry_answers_all_three() -> None:
    c = _client()
    first = _call(c)["result"]
    responses = {
        key: {"action": "accept", "content": {"v": value}}
        for key, value in (("name", "Ada"), ("city", "Lisbon"), ("job", "Engineer"))
    }
    final = _call(c, requestState=first["requestState"], inputResponses=responses)["result"]
    assert final["content"][0]["text"] == "Ada|Lisbon|Engineer"


def test_a_partial_answer_re_asks_only_the_missing_ones() -> None:
    c = _client()
    first = _call(c)["result"]
    second = _call(
        c,
        requestState=first["requestState"],
        inputResponses={"name": {"action": "accept", "content": {"v": "Ada"}}},
    )["result"]
    assert second["resultType"] == "input_required"
    assert set(second["inputRequests"]) == {"city", "job"}
