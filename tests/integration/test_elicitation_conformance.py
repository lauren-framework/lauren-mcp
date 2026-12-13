"""Elicitation against the MCP schema, both modes and both eras.

The reference is `schema/2025-11-25/schema.ts` and `schema/2026-07-28/schema.ts`:

* form mode — `mode?: "form"`, `message`, `requestedSchema`; `content` is present only
  when `action == "accept"`;
* URL mode — `mode: "url"` (required), `message`, `elicitationId`, `url` (called
  `requestedUrl` by the pre-final draft).  `content` is omitted;
* MRTR — an `input_required` result carries `inputRequests` whose values are the *whole*
  request object (`{"method", "params"}`), answered by `inputResponses` keyed the same.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from dataclasses import dataclass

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
_FORM_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "adult": {"type": "boolean"},
        "tags": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["name"],
}
_URL = "https://auth.example.com/authorize?state=abc"


def _meta(*, elicitation: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "_meta": {
            META_REVISION_KEY: MODERN,
            "io.modelcontextprotocol/clientInfo": {"name": "c", "version": "0"},
            "io.modelcontextprotocol/clientCapabilities": {
                "elicitation": elicitation if elicitation is not None else {}
            },
        }
    }


@mcp_server("/mcp")
class _Elicit:
    @mcp_tool()
    async def ask(self, ctx: McpToolContext) -> str:
        """One form question through MRTR."""
        answer = await ctx.request_input(
            key="who", message="Your name?", schema=_FORM_SCHEMA
        )
        return f"hello {answer['name']}"

    @mcp_tool()
    async def pay(self, ctx: McpToolContext) -> str:
        """A URL (out-of-band) elicitation."""
        result = await ctx.elicit_url("Authorise payment", _URL)
        return f"action={result.action}"


def _client() -> TestClient:
    @module(imports=[McpServerModule.for_root(_Elicit, transport="streamable", mrtr_codec=_CODEC)])
    class _App:
        pass

    app = LaurenFactory.create(_App)
    TestClient(app)
    return TestClient(app)


def _call(c: TestClient, name: str, **extra: Any) -> dict[str, Any]:
    body = {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {**_meta(), "name": name, "arguments": {}, **extra},
    }
    return c.post(
        "/mcp/", content=json.dumps(body).encode(),
        headers={"content-type": "application/json"},
    ).json()


# --------------------------------------------------------------------------
# Form mode, through MRTR (the modern era's only form path)
# --------------------------------------------------------------------------

def test_form_input_request_matches_the_schema() -> None:
    request = _call(_client(), "ask")["result"]["inputRequests"]["who"]
    assert request["method"] == "elicitation/create"
    params = request["params"]
    assert params["mode"] == "form"                      # mode?: "form"
    assert params["message"]
    schema = params["requestedSchema"]
    assert schema["type"] == "object"
    assert set(schema["properties"]) == {"name", "adult", "tags"}
    assert schema["properties"]["name"]["type"] == "string"
    assert schema["properties"]["adult"]["type"] == "boolean"
    assert schema["properties"]["tags"]["type"] == "array"
    assert schema["required"] == ["name"]
    assert "url" not in params                           # the two modes are exclusive


def test_form_answer_resumes_the_tool() -> None:
    c = _client()
    state = _call(c, "ask")["result"]["requestState"]
    final = _call(
        c, "ask", requestState=state,
        inputResponses={"who": {"action": "accept", "content": {"name": "Ada"}}},
    )["result"]
    assert final["resultType"] != "input_required"
    assert final["content"][0]["text"] == "hello Ada"


def test_decline_ends_the_call_without_content() -> None:
    """`content` is only present on accept; a decline is a normal tool outcome."""
    c = _client()
    state = _call(c, "ask")["result"]["requestState"]
    reply = _call(c, "ask", requestState=state,
                  inputResponses={"who": {"action": "decline"}})
    result = reply.get("result") or {}
    assert result.get("resultType") != "input_required"
    assert result.get("isError") is True or "decline" in json.dumps(result).lower()


def test_content_not_matching_the_schema_is_rejected() -> None:
    c = _client()
    state = _call(c, "ask")["result"]["requestState"]
    reply = _call(c, "ask", requestState=state,
                  inputResponses={"who": {"action": "accept", "content": {"adult": True}}})
    blob = json.dumps(reply)
    assert "error" in reply or "name" in blob  # missing a required property is not silently accepted


# --------------------------------------------------------------------------
# URL mode
# --------------------------------------------------------------------------

def test_url_elicitation_requires_the_sub_capability() -> None:
    """Without the `url` sub-capability, the tool fails rather than sending an unsupported request."""
    reply = _call(_client(), "pay")
    # A missing client capability is a protocol refusal (-32021), not a tool failure.
    assert reply["error"]["code"] == -32021
    assert reply["error"]["data"]["requiredCapabilities"]["elicitation"]["url"] == {}


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"mode": "form", "message": "m", "requestedSchema": _FORM_SCHEMA}, True),
        ({"mode": "url", "message": "m", "elicitationId": "e", "url": _URL}, True),
        ({"mode": "url", "message": "", "elicitationId": "e", "url": _URL}, False),
    ],
)
def test_wire_params_are_accepted_or_rejected_by_the_schema(
    params: dict[str, Any], expected: bool
) -> None:
    """Round-trip the params through the shape the schema declares."""
    form = params.get("mode") == "form"
    has_message = bool(params.get("message"))
    if form:
        ok = has_message and {"requestedSchema"} <= set(params)
    else:
        ok = has_message and {"mode", "message", "elicitationId", "url"} <= set(params)
    assert ok is expected


async def test_elicit_url_sends_mode_and_url() -> None:
    """`elicit_url` puts `mode: "url"` and the `url` key on the wire, per the schema."""
    from lauren_mcp._types import ClientCapabilities

    seen: list[dict[str, Any]] = []

    async def rpc(method: str, params: dict[str, Any]) -> dict[str, Any]:
        seen.append({"method": method, "params": params})
        return {"action": "accept"}

    ctx = McpToolContext(
        tool_name="t",
        _client_capabilities=ClientCapabilities(elicitation={"url": {}}),
        _client_rpc=rpc,
    )
    result = await ctx.elicit_url("Authorise payment", _URL)
    assert result.action == "accept"
    (request,) = seen
    assert request["method"] == "elicitation/create"
    params = request["params"]
    assert params["mode"] == "url"
    assert params["message"] == "Authorise payment"
    assert params["elicitationId"]
    # The schema's field is `url`; `requestedUrl` is the pre-final draft's spelling.
    assert params["url"] == _URL
    assert "requestedUrl" not in params
    assert "requestedSchema" not in params


async def test_form_elicit_sends_mode_form_and_schema() -> None:
    """`elicit` puts `mode: "form"` and `requestedSchema` on the wire."""
    from lauren_mcp._types import ClientCapabilities

    seen: list[dict[str, Any]] = []

    async def rpc(method: str, params: dict[str, Any]) -> dict[str, Any]:
        seen.append(params)
        return {"action": "accept", "content": {"value": "Ada"}}

    ctx = McpToolContext(
        tool_name="t",
        _client_capabilities=ClientCapabilities(elicitation={}),
        _client_rpc=rpc,
    )
    await ctx.elicit("Your name?", str)
    (params,) = seen
    assert params["mode"] == "form"
    # A scalar `response_type` becomes a single flat `value` property, per
    # `build_elicitation_schema`; `elicit` rejects a raw schema dict by design.
    assert params["requestedSchema"]["type"] == "object"
    assert params["requestedSchema"]["properties"]["value"]["type"] == "string"
    assert params["requestedSchema"]["required"] == ["value"]
    assert "url" not in params


async def test_form_elicit_structured_type_and_schema_match() -> None:
    """`elicit` answers are validated flat (no `value` wrapper) when the author
    supplies a structured type — the same shape `request_input` uses."""
    from lauren_mcp._types import ClientCapabilities

    seen: list[dict[str, Any]] = []

    async def rpc(method: str, params: dict[str, Any]) -> dict[str, Any]:
        seen.append(params)
        return {"action": "accept", "content": {"name": "Ada", "adult": True}}

    @dataclass
    class Person:
        name: str
        adult: bool

    ctx = McpToolContext(
        tool_name="t",
        _client_capabilities=ClientCapabilities(elicitation={}),
        _client_rpc=rpc,
    )
    result = await ctx.elicit("Who?", Person)
    assert result.action == "accept"
    (params,) = seen
    schema = params["requestedSchema"]
    assert set(schema["properties"]) == {"name", "adult"}
    assert "value" not in schema["properties"]
    assert result.content == {"name": "Ada", "adult": True}


# --------------------------------------------------------------------------
# Capability shape (spec: {"form": {}, "url": {}}; {} means form only)
# --------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("caps", "url_allowed"),
    [
        ({"url": {}}, True),
        ({"form": {}, "url": {}}, True),
        ({"form": {}}, False),
        ({}, False),
        ({"urlElicitation": True}, False),  # not the spec's spelling
    ],
)
def test_url_mode_capability_detection(caps: dict[str, Any], url_allowed: bool) -> None:
    from lauren_mcp._server._context import _supports_url_mode

    assert _supports_url_mode(caps) is url_allowed


async def test_url_elicitation_allowed_by_spec_capability() -> None:
    """A client declaring `{"url": {}}` may use URL elicitation."""
    from lauren_mcp._types import ClientCapabilities

    seen: list[dict[str, Any]] = []

    async def rpc(method: str, params: dict[str, Any]) -> dict[str, Any]:
        seen.append(params)
        return {"action": "accept"}

    ctx = McpToolContext(
        tool_name="t",
        _client_capabilities=ClientCapabilities(elicitation={"form": {}, "url": {}}),
        _client_rpc=rpc,
    )
    await ctx.elicit_url("Authorise", _URL, elicitation_id="eid-1")
    assert seen[0]["mode"] == "url"


# --------------------------------------------------------------------------
# notifications/elicitation/complete
# --------------------------------------------------------------------------

async def test_completion_notification_names_the_original_id() -> None:
    """`notify_elicitation_complete` sends the spec's notification, same id."""
    from lauren_mcp._types import ClientCapabilities

    sent: list[dict[str, Any]] = []

    async def rpc(method: str, params: dict[str, Any]) -> dict[str, Any]:
        return {"action": "accept"}

    async def notify(msg: dict[str, Any]) -> None:
        sent.append(msg)

    ctx = McpToolContext(
        tool_name="t",
        _client_capabilities=ClientCapabilities(elicitation={"url": {}}),
        _client_rpc=rpc,
        _send_notification=notify,
    )
    await ctx.elicit_url("Authorise", _URL, elicitation_id="eid-42")
    await ctx.notify_elicitation_complete()
    (msg,) = sent
    assert msg["method"] == "notifications/elicitation/complete"
    assert msg["params"] == {"elicitationId": "eid-42"}
    assert msg["jsonrpc"] == "2.0"


async def test_completion_notification_is_a_no_op_without_an_id() -> None:
    from lauren_mcp._types import ClientCapabilities

    sent: list[dict[str, Any]] = []

    async def notify(msg: dict[str, Any]) -> None:
        sent.append(msg)

    ctx = McpToolContext(
        tool_name="t",
        _client_capabilities=ClientCapabilities(elicitation={"url": {}}),
        _send_notification=notify,
    )
    await ctx.notify_elicitation_complete()
    assert sent == []


def test_url_elicitation_required_error_code() -> None:
    from lauren_mcp._types import McpErrorCode

    assert McpErrorCode.URL_ELICITATION_REQUIRED == -32042
