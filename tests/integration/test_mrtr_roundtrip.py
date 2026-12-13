"""Multi round-trip requests (``input_required``) end to end, both eras."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from lauren import LaurenFactory, interceptor, module, use_interceptors
from lauren.testing import TestClient, WsTestClient

from lauren_mcp import (
    McpServerModule,
    McpToolContext,
    MrtrStateCodec,
    mcp_prompt,
    mcp_resource,
    mcp_server,
    mcp_tool,
)
from lauren_mcp._era import META_REVISION_KEY
from lauren_mcp._server._exec_context import McpExecutionContext
from lauren_mcp.server._handlers import McpCallHandler
from lauren_mcp._mcp_version import MODERN

_CLOCK = [1_000_000.0]
_CODEC = MrtrStateCodec(secret=b"k" * 32, max_age=300.0, clock=lambda: _CLOCK[0])

_NAME_SCHEMA = {
    "type": "object",
    "properties": {"name": {"type": "string"}},
    "required": ["name"],
}
_CONFIRM_SCHEMA = {
    "type": "object",
    "properties": {"confirm": {"type": "boolean"}},
    "required": ["confirm"],
}


def _meta(**caps: Any) -> dict[str, Any]:
    capabilities = caps if caps else {"elicitation": {}}
    return {
        "_meta": {
            META_REVISION_KEY: MODERN,
            "io.modelcontextprotocol/clientInfo": {"name": "t", "version": "0"},
            "io.modelcontextprotocol/clientCapabilities": capabilities,
        }
    }


@mcp_server("/mcp")
class _Flights:
    calls = 0

    @mcp_tool()
    async def book_flight(self, dest: str, ctx: McpToolContext) -> str:
        """Ask twice, then book."""
        type(self).calls += 1
        who = await ctx.request_input(key="who", message="Your name?", schema=_NAME_SCHEMA)
        ok = await ctx.request_input(
            key="confirm",
            message=f"Confirm {dest} for {who['name']}?",
            schema=_CONFIRM_SCHEMA,
            data={"dest": dest},
        )
        if not ok["confirm"]:
            return "not booked"
        return f"booked {dest} for {who['name']}"

    @mcp_tool()
    async def swallow(self, ctx: McpToolContext) -> str:
        """A tool body with a blanket ``except Exception`` must not break MRTR."""
        try:
            await ctx.request_input(key="x", message="?", schema=_NAME_SCHEMA)
        except Exception:
            return "swallowed"
        return "done"

    @mcp_tool()
    async def pick_color(self, ctx: McpToolContext) -> str:
        """Sampling."""
        r = await ctx.request_sample(key="color", messages="Name a colour", max_tokens=5)
        return f"colour={r.text}"

    @mcp_tool()
    async def other(self, dest: str, ctx: McpToolContext) -> str:
        """Another tool, to present a foreign token to."""
        await ctx.request_input(key="who", message="?", schema=_NAME_SCHEMA)
        return "other"

    @mcp_tool()
    async def with_data(self, ctx: McpToolContext) -> str:
        """Carry data across the round trip."""
        await ctx.request_input(key="go", message="?", schema=_NAME_SCHEMA, data={"n": 7})
        return f"n={ctx.resume_data['n']}"


def _client() -> TestClient:
    @module(imports=[McpServerModule.for_root(_Flights, transport="streamable", mrtr_codec=_CODEC)])
    class _App:
        pass

    return TestClient(LaurenFactory.create(_App))


def _rpc(c: TestClient, params: dict[str, Any], method: str = "tools/call") -> dict[str, Any]:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    r = c.post(
        "/mcp/",
        content=json.dumps(body).encode(),
        headers={"content-type": "application/json"},
    )
    assert r.status_code == 200
    out: dict[str, Any] = r.json()
    return out


def _call(c: TestClient, name: str = "book_flight", **extra: Any) -> dict[str, Any]:
    args = extra.pop("arguments", {"dest": "LIS"})
    return _rpc(c, {**_meta(), "name": name, "arguments": args, **extra})


@pytest.fixture(autouse=True)
def _reset() -> None:
    _CLOCK[0] = 1_000_000.0
    _Flights.calls = 0


def test_result_shape_matches_schema() -> None:
    res = _call(_client())["result"]
    # `InputRequiredResult extends Result`, so `_meta` is a legitimate member; the
    # shape's own fields are what this asserts.
    assert {"resultType", "inputRequests", "requestState"} <= set(res)
    assert set(res) - {"_meta"} == {"resultType", "inputRequests", "requestState"}
    assert res["resultType"] == "input_required"
    assert isinstance(res["requestState"], str) and res["requestState"]
    assert res["inputRequests"] == {
        "who": {
            "method": "elicitation/create",
            "params": {"mode": "form", "message": "Your name?", "requestedSchema": _NAME_SCHEMA},
        }
    }


def test_two_round_trip_resume() -> None:
    c = _client()
    first = _call(c)["result"]
    second = _call(
        c,
        requestState=first["requestState"],
        inputResponses={"who": {"action": "accept", "content": {"name": "Ada"}}},
    )["result"]
    assert second["resultType"] == "input_required"
    assert list(second["inputRequests"]) == ["confirm"]
    assert second["inputRequests"]["confirm"]["params"]["message"] == "Confirm LIS for Ada?"
    final = _call(
        c,
        requestState=second["requestState"],
        inputResponses={"confirm": {"action": "accept", "content": {"confirm": True}}},
    )["result"]
    assert final["resultType"] == "complete"
    assert final["content"][0]["text"] == "booked LIS for Ada"
    assert _Flights.calls == 3  # re-entered from the top each round


def test_resume_data_survives_the_round_trip() -> None:
    c = _client()
    first = _call(c, name="with_data", arguments={})["result"]
    final = _call(
        c,
        name="with_data",
        arguments={},
        requestState=first["requestState"],
        inputResponses={"go": {"action": "accept", "content": {"name": "x"}}},
    )["result"]
    assert final["content"][0]["text"] == "n=7"


def test_missing_answer_asks_again() -> None:
    c = _client()
    first = _call(c)["result"]
    again = _call(c, requestState=first["requestState"], inputResponses={})["result"]
    assert again["resultType"] == "input_required"
    assert list(again["inputRequests"]) == ["who"]


def test_unrequested_keys_are_ignored() -> None:
    c = _client()
    first = _call(c)["result"]
    res = _call(
        c,
        requestState=first["requestState"],
        inputResponses={
            "who": {"action": "accept", "content": {"name": "Ada"}},
            "confirm": {"action": "accept", "content": {"confirm": True}},  # not asked yet
        },
    )["result"]
    assert list(res["inputRequests"]) == ["confirm"]


def test_decline_is_a_tool_error() -> None:
    c = _client()
    first = _call(c)["result"]
    res = _call(
        c, requestState=first["requestState"], inputResponses={"who": {"action": "decline"}}
    )["result"]
    assert res["isError"] is True
    assert "'who' was decline" in res["content"][0]["text"]


def test_answer_violating_schema_is_invalid_params() -> None:
    c = _client()
    first = _call(c)["result"]
    err = _call(
        c,
        requestState=first["requestState"],
        inputResponses={"who": {"action": "accept", "content": {"name": 5}}},
    )["error"]
    assert err["code"] == -32602
    assert err["data"]["field"] == "inputResponses"


def test_input_responses_must_be_an_object() -> None:
    err = _call(_client(), inputResponses=["nope"])["error"]
    assert (err["code"], err["data"]["field"]) == (-32602, "inputResponses")


def test_expired_state_is_minus_32602() -> None:
    c = _client()
    first = _call(c)["result"]
    _CLOCK[0] += 301
    err = _call(c, requestState=first["requestState"])["error"]
    assert err["code"] == -32602
    assert err["data"]["field"] == "requestState"
    assert "expired" in err["data"]["message"]


def test_forged_state_is_rejected() -> None:
    c = _client()
    token = _call(c)["result"]["requestState"]
    flipped = token[:-2] + ("A" if token[-2] != "A" else "B") + token[-1]
    for bad in (flipped, "garbage", "v1..", "v9.a.b", 123):
        err = _call(c, requestState=bad)["error"]
        assert (err["code"], err["data"]["field"]) == (-32602, "requestState"), bad


def test_state_is_bound_to_tool_and_arguments() -> None:
    c = _client()
    token = _call(c)["result"]["requestState"]
    foreign_tool = _call(c, name="other", requestState=token)["error"]
    assert foreign_tool["data"]["field"] == "requestState"
    assert "this tool" in foreign_tool["data"]["message"]
    other_args = _call(c, arguments={"dest": "OPO"}, requestState=token)["error"]
    assert "these arguments" in other_args["data"]["message"]


def test_blanket_except_exception_does_not_swallow_the_round_trip() -> None:
    res = _call(_client(), name="swallow", arguments={})["result"]
    assert res["resultType"] == "input_required"


def test_modern_client_without_elicitation_capability_is_refused() -> None:
    # The schema pins `MissingRequiredClientCapabilityError` to HTTP 400, so a helper
    # that asserts 200 everywhere cannot measure this case: post directly.
    c = _client()
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            **_meta(sampling={}),
            "name": "book_flight",
            "arguments": {"dest": "LIS"},
        },
    }
    r = c.post(
        "/mcp/",
        content=json.dumps(body).encode(),
        headers={"content-type": "application/json"},
    )
    assert r.status_code == 400
    reply = r.json()
    # Spec `MissingRequiredClientCapabilityError`: -32021 with requiredCapabilities.
    assert reply["error"]["code"] == -32021
    assert reply["error"]["data"]["requiredCapabilities"] == {"elicitation": {}}


def test_sampling_round_trip() -> None:
    c = _client()
    first = _rpc(c, {**_meta(sampling={}), "name": "pick_color", "arguments": {}})["result"]
    request = first["inputRequests"]["color"]
    assert request["method"] == "sampling/createMessage"
    assert request["params"]["maxTokens"] == 5
    final = _rpc(
        c,
        {
            **_meta(sampling={}),
            "name": "pick_color",
            "arguments": {},
            "requestState": first["requestState"],
            "inputResponses": {
                "color": {
                    "role": "assistant",
                    "content": {"type": "text", "text": "teal"},
                    "model": "m",
                }
            },
        },
    )["result"]
    assert final["content"][0]["text"] == "colour=teal"


# ---------------------------------------------------------------------------
# Legacy peer over WebSocket keeps the nested elicitation/create request
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_legacy_peer_still_gets_elicitation_create() -> None:
    @module(imports=[McpServerModule.for_root(_Flights, transport="ws", mrtr_codec=_CODEC)])
    class _App:
        pass

    app = LaurenFactory.create(_App)
    TestClient(app)
    async with WsTestClient(app).connect("/mcp/ws") as ws:
        await ws.send_json(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {"elicitation": {}},
                    "clientInfo": {"name": "legacy", "version": "0"},
                },
            }
        )
        await asyncio.wait_for(ws.receive_json(), timeout=5)
        await ws.send_json({"jsonrpc": "2.0", "method": "notifications/initialized"})
        await ws.send_json(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "book_flight",
                    "arguments": {"dest": "LIS"},
                    # a legacy peer sending MRTR fields must have them ignored
                    "requestState": "ignored",
                },
            }
        )
        seen: list[str] = []
        while True:
            msg = await asyncio.wait_for(ws.receive_json(), timeout=5)
            if msg.get("method") == "elicitation/create":
                seen.append(msg["params"]["message"])
                assert msg["params"]["requestedSchema"] in (_NAME_SCHEMA, _CONFIRM_SCHEMA)
                # `mode` is the schema's discriminator between form and URL elicitation.
                assert msg["params"]["mode"] == "form"
                content = (
                    {"name": "Ada"}
                    if msg["params"]["message"] == "Your name?"
                    else {"confirm": True}
                )
                await ws.send_json(
                    {
                        "jsonrpc": "2.0",
                        "id": msg["id"],
                        "result": {"action": "accept", "content": content},
                    }
                )
            elif msg.get("id") == 2:
                result = msg["result"]
                break
    assert seen == ["Your name?", "Confirm LIS for Ada?"]
    assert "resultType" not in result
    assert result["content"][0]["text"] == "booked LIS for Ada"


# ---------------------------------------------------------------------------
# MRTR on prompts/get and resources/read
# ---------------------------------------------------------------------------


@mcp_server("/mcp")
class _Docs:
    @mcp_prompt()
    async def summarise(self, topic: str, ctx: McpToolContext) -> str:
        """Ask for a tone, then build the prompt."""
        answer = await ctx.request_input(key="tone", message="Tone?", schema=_NAME_SCHEMA)
        return f"Summarise {topic} in a {answer['name']} tone."

    @mcp_resource("mem://doc/{name}")
    async def read_doc(self, name: str, ctx: McpToolContext) -> str:
        """A document; asks for a key first."""
        answer = await ctx.request_input(key="key", message="Key?", schema=_NAME_SCHEMA)
        return f"{name}:{answer['name']}"


def _docs_client() -> TestClient:
    @module(imports=[McpServerModule.for_root(_Docs, transport="streamable", mrtr_codec=_CODEC)])
    class _App:
        pass

    return TestClient(LaurenFactory.create(_App))


def test_prompts_get_returns_input_required_then_resumes() -> None:
    c = _docs_client()
    first = _rpc(
        c, {**_meta(), "name": "summarise", "arguments": {"topic": "cats"}}, method="prompts/get"
    )
    res = first["result"]
    assert res["resultType"] == "input_required"
    assert list(res["inputRequests"]) == ["tone"]

    second = _rpc(
        c,
        {
            **_meta(),
            "name": "summarise",
            "arguments": {"topic": "cats"},
            "requestState": res["requestState"],
            "inputResponses": {"tone": {"action": "accept", "content": {"name": "wry"}}},
        },
        method="prompts/get",
    )["result"]
    assert second["messages"][0]["content"]["text"] == "Summarise cats in a wry tone."


def test_resources_read_returns_input_required_then_resumes() -> None:
    c = _docs_client()
    first = _rpc(c, {**_meta(), "uri": "mem://doc/a"}, method="resources/read")["result"]
    assert first["resultType"] == "input_required"
    assert list(first["inputRequests"]) == ["key"]

    second = _rpc(
        c,
        {
            **_meta(),
            "uri": "mem://doc/a",
            "requestState": first["requestState"],
            "inputResponses": {"key": {"action": "accept", "content": {"name": "xyz"}}},
        },
        method="resources/read",
    )["result"]
    assert second["contents"][0]["text"] == "a:xyz"


def test_a_tools_call_token_is_refused_by_prompts_get() -> None:
    """The token is method-bound: a ``tools/call`` state cannot resume a ``prompts/get``."""
    token = _call(_client())["result"]["requestState"]
    out = _rpc(
        _docs_client(),
        {**_meta(), "name": "summarise", "arguments": {"topic": "cats"}, "requestState": token},
        method="prompts/get",
    )
    assert out["error"]["code"] == -32602


def test_a_prompts_get_token_is_refused_by_resources_read() -> None:
    token = _rpc(
        _docs_client(),
        {**_meta(), "name": "summarise", "arguments": {"topic": "cats"}},
        method="prompts/get",
    )["result"]["requestState"]
    out = _rpc(
        _docs_client(),
        {**_meta(), "uri": "mem://doc/a", "requestState": token},
        method="resources/read",
    )
    assert out["error"]["code"] == -32602


def test_a_token_cannot_be_replayed_against_another_uri() -> None:
    c = _docs_client()
    token = _rpc(c, {**_meta(), "uri": "mem://doc/a"}, method="resources/read")["result"][
        "requestState"
    ]
    out = _rpc(
        c,
        {
            **_meta(),
            "uri": "mem://doc/b",
            "requestState": token,
            "inputResponses": {"key": {"action": "accept", "content": {"name": "x"}}},
        },
        method="resources/read",
    )
    assert out["error"]["code"] == -32602


@interceptor()
class _PassthroughInterceptor:
    """Passes through; exists only to exercise the resource interceptor path."""

    async def intercept(self, ctx: McpExecutionContext, call_handler: McpCallHandler) -> dict:
        return await call_handler.handle()


@mcp_server("/mcp")
class _GuardedDocs:
    @use_interceptors(_PassthroughInterceptor)
    @mcp_resource("mem://guarded/{name}")
    async def read_guarded(self, name: str, ctx: McpToolContext) -> str:
        """A resource with an interceptor that still needs input."""
        answer = await ctx.request_input(key="key", message="Key?", schema=_NAME_SCHEMA)
        return f"guarded:{name}:{answer['name']}"


def test_resource_with_an_interceptor_still_returns_input_required() -> None:
    """The interceptor branch must not bypass MRTR."""

    @module(
        imports=[McpServerModule.for_root(_GuardedDocs, transport="streamable", mrtr_codec=_CODEC)]
    )
    class _App:
        pass

    c = TestClient(LaurenFactory.create(_App))
    first = _rpc(c, {**_meta(), "uri": "mem://guarded/a"}, method="resources/read")["result"]
    assert first["resultType"] == "input_required"
    assert list(first["inputRequests"]) == ["key"]


def test_a_legacy_peer_gets_a_context_not_a_crash() -> None:
    """No ``_meta`` means a legacy peer: the prompt runs, and input falls back."""

    @module(
        imports=[
            McpServerModule.for_root(
                _Docs, transport="streamable", stateless_http=True, mrtr_codec=_CODEC
            )
        ]
    )
    class _App:
        pass

    c = TestClient(LaurenFactory.create(_App))
    # A legacy peer sends no ``_meta`` envelope at all.
    out = _rpc(c, {"name": "summarise", "arguments": {"topic": "cats"}}, method="prompts/get")
    # The nested elicitation has no client RPC over this transport, so the prompt
    # raises the documented "not available" error rather than a TypeError.
    message = out["error"]["message"]
    assert "elicitation" in message.lower() or "server-to-client" in message.lower()
    assert "TypeError" not in message


def test_a_legacy_peer_gets_a_context_on_a_resource_not_a_crash() -> None:
    """Same for ``resources/read``: a resource that declares ``ctx`` must get one.

    Regression test for the asymmetry where the resource handler built its context
    only for modern peers, so a legacy read raised
    ``read_doc() missing 1 required positional argument: 'ctx'`` (-32603).
    """

    @module(
        imports=[
            McpServerModule.for_root(
                _Docs, transport="streamable", stateless_http=True, mrtr_codec=_CODEC
            )
        ]
    )
    class _App:
        pass

    c = TestClient(LaurenFactory.create(_App))
    out = _rpc(c, {"uri": "mem://doc/a"}, method="resources/read")
    message = out["error"]["message"] if "error" in out else ""
    assert "required positional argument" not in message, out
    assert "TypeError" not in message, out
    assert "elicitation" in message.lower() or "server-to-client" in message.lower()


def test_a_resource_call_registers_its_context_for_cancellation() -> None:
    """``cancel_requested`` must work for a resource, not only for tools."""
    c = _docs_client()
    from lauren_mcp._server._dispatcher import McpDispatcher

    seen: list[tuple[Any, Any]] = []
    original = McpDispatcher.register_context

    def _spy(self: Any, request_id: Any, ctx: Any, connection: Any = None) -> None:
        seen.append((request_id, connection))
        original(self, request_id, ctx, connection)

    McpDispatcher.register_context = _spy  # type: ignore[method-assign]
    try:
        out = _rpc(c, {**_meta(), "uri": "mem://doc/a"}, method="resources/read")
    finally:
        McpDispatcher.register_context = original  # type: ignore[method-assign]

    assert out["result"]["resultType"] == "input_required"
    assert seen, "resources/read did not register its McpToolContext"
