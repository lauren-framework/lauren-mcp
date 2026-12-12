"""Unit tests for multi round-trip requests: codec, context API, client driver."""

from __future__ import annotations

import base64
import json
import zlib
from typing import Any

import pytest

from lauren_mcp import (
    ClientCapabilities,
    McpInputDeclined,
    McpInputRequired,
    McpMrtrRoundLimit,
    McpToolContext,
    MrtrStateCodec,
    call_tool_with_mrtr,
)
from lauren_mcp._server._dispatcher import McpInvalidParamsError
from lauren_mcp._server._mrtr import (
    MAX_STATE_BYTES,
    InputRequest,
    MrtrCall,
    MrtrState,
    arguments_digest,
    build_input_required_result,
    merge_answers,
    read_input_responses,
)
from lauren_mcp._types import McpElicitationNotAvailable

SECRET = b"s" * 32
SCHEMA = {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]}


class _Clock:
    def __init__(self) -> None:
        self.now = 5_000.0

    def __call__(self) -> float:
        return self.now


def _codec(**kw: Any) -> MrtrStateCodec:
    return MrtrStateCodec(secret=SECRET, **kw)


def _token(
    codec: MrtrStateCodec,
    tool: str = "book_flight",
    digest: str = "d",
    method: str = "tools/call",
) -> str:
    return codec.encode(tool=tool, digest=digest, pending=["k"], answers={}, data={}, method=method)


def _field(exc: pytest.ExceptionInfo[McpInvalidParamsError]) -> str:
    return exc.value.field


def test_codec_round_trip() -> None:
    codec = _codec()
    token = codec.encode(
        tool="t", digest="d", pending=["b"], answers={"a": {"action": "accept"}}, data={"n": 1}
    )
    assert token.startswith("v1.")
    state = codec.decode(token, tool="t", digest="d")
    assert state == MrtrState(pending=("b",), answers={"a": {"action": "accept"}}, data={"n": 1})


def test_codec_rejects_forged_mac() -> None:
    codec = _codec()
    token = _token(codec)
    head, _, mac = token.rpartition(".")
    forged = head + "." + ("A" if mac[0] != "A" else "B") + mac[1:]
    with pytest.raises(McpInvalidParamsError) as exc:
        codec.decode(forged, tool="book_flight", digest="d")
    assert _field(exc) == "requestState"
    assert "signature" in exc.value.message


def test_codec_rejects_other_secret() -> None:
    token = _token(_codec())
    other = MrtrStateCodec(secret=b"o" * 32)
    with pytest.raises(McpInvalidParamsError):
        other.decode(token, tool="book_flight", digest="d")


def test_codec_rejects_wrong_tool() -> None:
    codec = _codec()
    with pytest.raises(McpInvalidParamsError) as exc:
        codec.decode(_token(codec), tool="delete_account", digest="d")
    assert _field(exc) == "requestState"


def test_codec_rejects_wrong_arguments() -> None:
    codec = _codec()
    with pytest.raises(McpInvalidParamsError, match="arguments") as exc:
        codec.decode(_token(codec), tool="book_flight", digest="other")
    assert _field(exc) == "requestState"


def test_codec_rejects_expired() -> None:
    clock = _Clock()
    codec = _codec(max_age=10, clock=clock)
    token = _token(codec)
    clock.now += 9
    codec.decode(token, tool="book_flight", digest="d")
    clock.now += 2
    with pytest.raises(McpInvalidParamsError, match="expired"):
        codec.decode(token, tool="book_flight", digest="d")


@pytest.mark.parametrize("bad", [None, 5, [], "", "x", "v1.", "v1.a.", "v2.a.b", "v1.!!.!!"])
def test_codec_rejects_malformed(bad: Any) -> None:
    with pytest.raises(McpInvalidParamsError) as exc:
        _codec().decode(bad, tool="t", digest="d")
    assert _field(exc) == "requestState"


def test_codec_rejects_huge_token_without_decoding() -> None:
    with pytest.raises(McpInvalidParamsError, match="malformed"):
        _codec().decode("v1." + "A" * 40_000 + ".A", tool="t", digest="d")


def test_codec_rejects_signed_but_oversized_inflation() -> None:
    """A correctly signed zlib bomb (secret holder is us, but be defensive) is refused."""
    codec = _codec()
    raw = zlib.compress(b'{"x":"' + b"a" * 200_000 + b'"}', 9)
    mac = codec._mac(raw)  # noqa: SLF001
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()  # noqa: E731
    with pytest.raises(McpInvalidParamsError, match="malformed"):
        codec.decode(f"v1.{b64(raw)}.{b64(mac)}", tool="t", digest="d")


def test_codec_rejects_oversized_state_on_encode() -> None:
    with pytest.raises(McpInvalidParamsError, match=str(MAX_STATE_BYTES)):
        _codec().encode(
            tool="t", digest="d", pending=[], answers={}, data={"blob": "x" * (MAX_STATE_BYTES)}
        )


def test_codec_rejects_signed_garbage_body() -> None:
    codec = _codec()
    for body in (b"not json", b"[]", b'{"iat":"x"}', b'{"iat":1}'):
        raw = zlib.compress(body)
        b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()  # noqa: E731
        with pytest.raises(McpInvalidParamsError):
            codec.decode(f"v1.{b64(raw)}.{b64(codec._mac(raw))}", tool="t", digest="d")  # noqa: SLF001


def test_from_env_uses_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LAUREN_MCP_MRTR_SECRET", "shared")
    a, b = MrtrStateCodec.from_env(), MrtrStateCodec.from_env()
    assert a.secret == b.secret == b"shared"
    token = _token(a)
    assert b.decode(token, tool="book_flight", digest="d").pending == ("k",)


def test_from_env_without_secret_is_random(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LAUREN_MCP_MRTR_SECRET", raising=False)
    assert MrtrStateCodec.from_env().secret != MrtrStateCodec.from_env().secret


def test_arguments_digest_is_order_independent() -> None:
    assert arguments_digest({"a": 1, "b": 2}) == arguments_digest({"b": 2, "a": 1})
    assert arguments_digest({"a": 1}) != arguments_digest({"a": 2})
    assert arguments_digest(None) == arguments_digest({})


def test_read_input_responses() -> None:
    assert read_input_responses(None) == {}
    assert read_input_responses({"k": {"action": "accept"}}) == {"k": {"action": "accept"}}
    for bad in ([], "x", {"k": "nope"}):
        with pytest.raises(McpInvalidParamsError) as exc:
            read_input_responses(bad)
        assert _field(exc) == "inputResponses"


def test_merge_answers_only_takes_pending_keys() -> None:
    state = MrtrState(pending=("b",), answers={"a": {"x": 1}})
    merged = merge_answers(state, {"b": {"y": 2}, "c": {"z": 3}})
    assert merged == {"a": {"x": 1}, "b": {"y": 2}}


def test_build_result_has_only_input_required_fields() -> None:
    codec = _codec()
    req = InputRequest("k", "elicitation/create", {"message": "m"})
    out = build_input_required_result(
        McpInputRequired(req, {"n": 1}),
        call=MrtrCall(modern=True, digest="d", codec=codec),
        tool="t",
    )
    assert set(out) == {"resultType", "inputRequests", "requestState"}
    assert out["inputRequests"] == {
        "k": {"method": "elicitation/create", "params": {"message": "m"}}
    }
    assert codec.decode(out["requestState"], tool="t", digest="d").data == {"n": 1}


# --- context API -----------------------------------------------------------


def _ctx(
    *,
    modern: bool,
    caps: ClientCapabilities | None,
    answers: dict[str, Any] | None = None,
    rpc: Any = None,
) -> McpToolContext:
    return McpToolContext(
        tool_name="t",
        client_capabilities=caps if modern else None,
        _client_capabilities=None if modern else caps,
        _client_rpc=rpc,
        _mrtr=MrtrCall(modern=True, answers=answers or {}) if modern else None,
    )


async def test_request_input_raises_input_required_on_modern_peer() -> None:
    ctx = _ctx(modern=True, caps=ClientCapabilities(elicitation={}))
    with pytest.raises(McpInputRequired) as exc:
        await ctx.request_input(key="who", message="Name?", schema=SCHEMA, data={"n": 1})
    assert exc.value.request.key == "who"
    assert exc.value.request.method == "elicitation/create"
    assert exc.value.request.params == {
        "mode": "form",
        "message": "Name?",
        "requestedSchema": SCHEMA,
    }
    assert exc.value.data == {"n": 1}


async def test_request_input_returns_the_answer_on_resume() -> None:
    ctx = _ctx(
        modern=True,
        caps=ClientCapabilities(elicitation={}),
        answers={"who": {"action": "accept", "content": {"a": "x"}}},
    )
    assert await ctx.request_input(key="who", message="Name?", schema=SCHEMA) == {"a": "x"}


async def test_request_input_declined() -> None:
    ctx = _ctx(
        modern=True,
        caps=ClientCapabilities(elicitation={}),
        answers={"who": {"action": "cancel"}},
    )
    with pytest.raises(McpInputDeclined) as exc:
        await ctx.request_input(key="who", message="Name?", schema=SCHEMA)
    assert (exc.value.key, exc.value.action) == ("who", "cancel")


async def test_request_input_accept_without_content_is_invalid_params() -> None:
    ctx = _ctx(
        modern=True,
        caps=ClientCapabilities(elicitation={}),
        answers={"who": {"action": "accept"}},
    )
    with pytest.raises(McpInvalidParamsError):
        await ctx.request_input(key="who", message="Name?", schema=SCHEMA)


async def test_request_input_modern_requires_declared_capability() -> None:
    ctx = _ctx(modern=True, caps=ClientCapabilities(sampling={}))
    with pytest.raises(McpElicitationNotAvailable, match="'elicitation' capability"):
        await ctx.request_input(key="who", message="Name?", schema=SCHEMA)
    ctx = _ctx(modern=True, caps=None)
    with pytest.raises(McpElicitationNotAvailable):
        await ctx.request_input(key="who", message="Name?", schema=SCHEMA)


async def test_request_input_legacy_falls_back_to_elicit() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def rpc(method: str, params: dict[str, Any]) -> Any:
        calls.append((method, params))
        return {"action": "accept", "content": {"a": "legacy"}}

    ctx = _ctx(modern=False, caps=ClientCapabilities(elicitation={}), rpc=rpc)
    assert await ctx.request_input(key="who", message="Name?", schema=SCHEMA) == {"a": "legacy"}
    # `mode` is the schema's discriminator and must be on the wire.
    assert calls == [
        ("elicitation/create", {"mode": "form", "message": "Name?", "requestedSchema": SCHEMA})
    ]


async def test_request_input_legacy_unavailable_messages_unchanged() -> None:
    ctx = _ctx(modern=False, caps=ClientCapabilities(elicitation={}), rpc=None)
    with pytest.raises(
        McpElicitationNotAvailable, match="This transport cannot deliver server-to-client requests"
    ):
        await ctx.request_input(key="k", message="m", schema=SCHEMA)

    async def rpc(method: str, params: dict[str, Any]) -> Any:
        raise AssertionError("must not be called")

    ctx = _ctx(modern=False, caps=ClientCapabilities(), rpc=rpc)
    with pytest.raises(McpElicitationNotAvailable, match="did not advertise the 'elicitation'"):
        await ctx.request_input(key="k", message="m", schema=SCHEMA)


async def test_request_input_legacy_decline() -> None:
    async def rpc(method: str, params: dict[str, Any]) -> Any:
        return {"action": "decline"}

    ctx = _ctx(modern=False, caps=ClientCapabilities(elicitation={}), rpc=rpc)
    with pytest.raises(McpInputDeclined):
        await ctx.request_input(key="k", message="m", schema=SCHEMA)


async def test_elicit_on_modern_peer_is_unchanged() -> None:
    """``ctx.elicit`` still refuses without a channel: only request_input is era-aware."""
    ctx = _ctx(modern=True, caps=ClientCapabilities(elicitation={}))
    with pytest.raises(McpElicitationNotAvailable, match="cannot deliver"):
        await ctx.elicit("m")


def test_mrtr_not_swallowed_by_except_exception() -> None:
    req = InputRequest("k", "elicitation/create", {})
    try:
        try:
            raise McpInputRequired(req)
        except Exception:  # pragma: no cover - must not be reached
            pytest.fail("McpInputRequired must not be an Exception")
    except McpInputRequired as signal:
        assert signal.request is req
    assert not issubclass(McpInputRequired, Exception)


def test_resume_data_property() -> None:
    assert McpToolContext(tool_name="t").resume_data == {}
    ctx = McpToolContext(tool_name="t", _mrtr=MrtrCall(modern=True, data={"n": 1}))
    assert ctx.resume_data == {"n": 1}


# --- client driver ---------------------------------------------------------


class _FakeClient:
    """Answers ``rounds`` times with input_required, then completes."""

    def __init__(self, rounds: int) -> None:
        self.rounds = rounds
        self.calls: list[dict[str, Any]] = []

    async def call_tool(self, name: str, arguments: Any = None, **kw: Any) -> Any:
        self.calls.append({"name": name, "arguments": arguments, **kw})
        n = len(self.calls)
        if n <= self.rounds:
            return {
                "resultType": "input_required",
                "inputRequests": {f"k{n}": {"method": "elicitation/create", "params": {}}},
                "requestState": f"state-{n}",
            }
        return {"resultType": "complete", "content": [{"type": "text", "text": "done"}]}


async def test_driver_runs_rounds_and_echoes_state() -> None:
    client = _FakeClient(rounds=2)
    seen: list[str] = []

    async def on_input(key: str, request: dict[str, Any]) -> dict[str, Any]:
        seen.append(key)
        return {"action": "accept", "content": {"k": key}}

    result = await call_tool_with_mrtr(client, "t", {"x": 1}, on_input=on_input)  # type: ignore[arg-type]
    assert result["content"][0]["text"] == "done"
    assert seen == ["k1", "k2"]
    assert client.calls[0] == {
        "name": "t",
        "arguments": {"x": 1},
        "request_state": None,
        "input_responses": None,
    }
    assert client.calls[1]["request_state"] == "state-1"
    assert client.calls[1]["input_responses"] == {
        "k1": {"action": "accept", "content": {"k": "k1"}}
    }
    assert client.calls[2]["request_state"] == "state-2"
    assert client.calls[2]["arguments"] == {"x": 1}  # arguments are never rewritten


async def test_driver_returns_a_plain_result_untouched() -> None:
    client = _FakeClient(rounds=0)

    async def on_input(key: str, request: dict[str, Any]) -> dict[str, Any]:
        raise AssertionError("no input expected")

    result = await call_tool_with_mrtr(client, "t", on_input=on_input)  # type: ignore[arg-type]
    assert result["resultType"] == "complete"
    assert len(client.calls) == 1


async def test_driver_stops_at_max_rounds() -> None:
    client = _FakeClient(rounds=99)

    async def on_input(key: str, request: dict[str, Any]) -> dict[str, Any]:
        return {"action": "decline"}

    with pytest.raises(McpMrtrRoundLimit, match="max_rounds=3"):
        await call_tool_with_mrtr(client, "t", on_input=on_input, max_rounds=3)  # type: ignore[arg-type]
    assert len(client.calls) == 3


async def test_driver_omits_state_the_server_did_not_send() -> None:
    class _NoState(_FakeClient):
        async def call_tool(self, name: str, arguments: Any = None, **kw: Any) -> Any:
            self.calls.append(kw)
            if len(self.calls) == 1:
                return {"resultType": "input_required", "inputRequests": {"k": {}}}
            return {"resultType": "complete"}

    client = _NoState(rounds=0)

    async def on_input(key: str, request: dict[str, Any]) -> dict[str, Any]:
        return {"action": "accept", "content": {}}

    await call_tool_with_mrtr(client, "t", on_input=on_input)  # type: ignore[arg-type]
    assert client.calls[1]["request_state"] is None


async def test_driver_validates_max_rounds() -> None:
    async def on_input(key: str, request: dict[str, Any]) -> dict[str, Any]:
        return {}

    with pytest.raises(ValueError):
        await call_tool_with_mrtr(_FakeClient(0), "t", on_input=on_input, max_rounds=0)  # type: ignore[arg-type]


def test_state_json_is_what_we_expect() -> None:
    """Pin the token layout (v1.<zlib json>.<mac>) so a change is deliberate."""
    token = _token(_codec(), tool="t", digest="d")
    version, payload, mac = token.split(".")
    raw = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
    body = json.loads(zlib.decompress(raw))
    assert version == "v1" and mac
    assert set(body) == {"t", "m", "a", "p", "r", "d", "iat"}


def test_codec_round_trips_a_non_tools_call_method() -> None:
    codec = _codec()
    token = _token(codec, method="prompts/get")
    state = codec.decode(token, tool="book_flight", digest="d", method="prompts/get")
    assert state.pending == ("k",)


def test_codec_rejects_a_token_from_another_method() -> None:
    """A tools/call token must not resume a prompts/get, or a token could cross methods."""
    codec = _codec()
    with pytest.raises(McpInvalidParamsError, match="not issued for this tool") as exc:
        codec.decode(_token(codec), tool="book_flight", digest="d", method="prompts/get")
    assert _field(exc) == "requestState"

    token = _token(codec, method="resources/read")
    with pytest.raises(McpInvalidParamsError):
        codec.decode(token, tool="book_flight", digest="d", method="tools/call")
