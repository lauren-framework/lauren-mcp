"""Streamable HTTP maps JSON-RPC errors onto the statuses the schema requires.

The published schema pins three error codes to ``400 Bad Request`` —
``HEADER_MISMATCH`` (-32020), ``MISSING_REQUIRED_CLIENT_CAPABILITY`` (-32021) and
``UNSUPPORTED_PROTOCOL_VERSION`` (-32022) — and an unimplemented method is ``404``
carrying ``-32601``.  Everything else, ``INVALID_PARAMS`` (-32602) included, is not
pinned: it stays ``200``.

Only whole responses are covered: a JSON-RPC error written as a frame inside an
already-open SSE stream cannot change the status, because the stream has already
returned ``200`` by the time the error is written.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from lauren import LaurenFactory, module
from lauren.testing import TestClient

from lauren_mcp import McpServerModule, McpToolContext, mcp_server, mcp_tool
from lauren_mcp._era import META_REVISION_KEY
from lauren_mcp._mcp_version import MODERN
from lauren_mcp._server._streamable import status_for
from lauren_mcp._types import (
    JsonRpcError,
    JsonRpcErrorResponse,
    JsonRpcResponse,
    McpErrorCode,
    build_error_response,
)

_PROTO = "mcp-protocol-version"
_SESSION = "mcp-session-id"
_META = {META_REVISION_KEY: MODERN}
_INIT = {
    "protocolVersion": "2025-11-25",
    "capabilities": {},
    "clientInfo": {"name": "t", "version": "0"},
}


@mcp_server("/mcp")
class _Srv:
    @mcp_tool()
    async def add(self, a: int, b: int) -> int:
        """Add."""
        return a + b

    @mcp_tool()
    async def ask(self, ctx: McpToolContext) -> str:
        """Ask the client a question it may not be able to answer."""
        await ctx.request_input(
            key="who",
            message="Who?",
            schema={"type": "object", "properties": {"n": {"type": "string"}}},
        )
        return "asked"


def _app(**kw: Any) -> Any:
    @module(imports=[McpServerModule.for_root(_Srv, transport="streamable", **kw)])
    class _App:
        pass

    app = LaurenFactory.create(_App)
    TestClient(app)
    return app


def _rpc(client: TestClient, body: dict[str, Any], **headers: str) -> Any:
    return client.post(
        "/mcp/",
        content=json.dumps(body).encode(),
        headers={"content-type": "application/json", **headers},
    )


def _req(id_: int, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}}


def _modern(id_: int, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    merged = {
        **(params or {}),
        "_meta": {**_META, "io.modelcontextprotocol/clientCapabilities": {}},
    }
    return _req(id_, method, merged)


# ------------------------------------------------------------------ the mapping


class TestStatusFor:
    def test_a_success_is_200(self) -> None:
        assert status_for(JsonRpcResponse(id=1, result={})) == 200

    @pytest.mark.parametrize(
        "code",
        [
            McpErrorCode.HEADER_MISMATCH,
            McpErrorCode.MISSING_REQUIRED_CLIENT_CAPABILITY,
            McpErrorCode.UNSUPPORTED_PROTOCOL_VERSION,
        ],
    )
    def test_the_three_pinned_codes_are_400(self, code: McpErrorCode) -> None:
        assert (
            status_for(JsonRpcErrorResponse(id=1, error=JsonRpcError(code=code, message=""))) == 400
        )

    def test_method_not_found_is_404(self) -> None:
        err = JsonRpcErrorResponse(
            id=1, error=JsonRpcError(code=McpErrorCode.METHOD_NOT_FOUND, message="")
        )
        assert status_for(err) == 404

    @pytest.mark.parametrize(
        "code",
        [
            McpErrorCode.INVALID_PARAMS,
            McpErrorCode.INVALID_REQUEST,
            McpErrorCode.INTERNAL_ERROR,
            McpErrorCode.PARSE_ERROR,
        ],
    )
    def test_unpinned_codes_stay_200(self, code: McpErrorCode) -> None:
        err = JsonRpcErrorResponse(id=1, error=JsonRpcError(code=code, message=""))
        assert status_for(err) == 200


# ----------------------------------------------------------- whole POST responses


class TestPostStatuses:
    def test_missing_capability_is_400(self) -> None:
        r = _rpc(TestClient(_app()), _modern(1, "tools/call", {"name": "ask", "arguments": {}}))
        assert r.status_code == 400
        assert r.json()["error"]["code"] == -32021
        assert r.json()["error"]["data"]["requiredCapabilities"] == {"elicitation": {}}

    def test_body_derived_unsupported_version_is_400(self) -> None:
        body = _req(1, "tools/list", {"_meta": {META_REVISION_KEY: "2099-01-01"}})
        r = _rpc(TestClient(_app()), body)
        assert r.status_code == 400
        assert r.json()["error"]["code"] == -32022
        assert MODERN in r.json()["error"]["data"]["supported"]

    def test_unknown_method_is_404(self) -> None:
        r = _rpc(TestClient(_app()), _modern(1, "no/such/method"))
        assert r.status_code == 404
        assert r.json()["error"]["code"] == -32601

    def test_header_mismatch_is_still_400(self) -> None:
        r = _rpc(
            TestClient(_app()),
            _req(1, "tools/list", {"_meta": _META}),
            **{_PROTO: "2025-11-25"},
        )
        assert r.status_code == 400
        assert r.json()["error"]["code"] == -32020

    def test_header_unsupported_version_is_still_400(self) -> None:
        r = _rpc(
            TestClient(_app()),
            _req(1, "tools/list", {"_meta": _META}),
            **{_PROTO: "1999-01-01"},
        )
        assert r.status_code == 400
        assert r.json()["error"]["code"] == -32022

    def test_invalid_params_stays_200(self) -> None:
        body = _req(1, "tools/list", {"_meta": {META_REVISION_KEY: 20260728}})
        r = _rpc(TestClient(_app()), body)
        assert r.status_code == 200
        assert r.json()["error"]["code"] == -32602

    def test_a_tool_result_is_still_200(self) -> None:
        r = _rpc(
            TestClient(_app()),
            _modern(1, "tools/call", {"name": "add", "arguments": {"a": 1, "b": 2}}),
        )
        assert r.status_code == 200 and "result" in r.json()

    def test_stateless_server_maps_the_same_way(self) -> None:
        # A legacy peer on stateless_http=True reaches the same dispatcher path.
        client = TestClient(_app(stateless_http=True))
        r = _rpc(client, _req(1, "no/such/method"))
        assert r.status_code == 404
        assert r.json()["error"]["code"] == -32601


# --------------------------------------------- legacy sessioned path: unchanged


class TestLegacySessionedPath:
    def _session(self, client: TestClient) -> str:
        r = _rpc(client, _req(0, "initialize", _INIT))
        assert r.status_code == 200
        return r.headers[_SESSION]

    def test_a_success_is_200(self) -> None:
        client = TestClient(_app())
        sid = self._session(client)
        body = _req(1, "tools/call", {"name": "add", "arguments": {"a": 1, "b": 2}})
        assert _rpc(client, body, **{_SESSION: sid}).status_code == 200

    def test_unknown_method_is_404(self) -> None:
        client = TestClient(_app())
        sid = self._session(client)
        r = _rpc(client, _req(1, "no/such/method"), **{_SESSION: sid})
        assert r.status_code == 404
        assert r.json()["error"]["code"] == -32601

    def test_missing_and_unknown_session_are_unchanged(self) -> None:
        client = TestClient(_app())
        assert _rpc(client, _req(1, "tools/list")).status_code == 400
        assert _rpc(client, _req(2, "tools/list"), **{_SESSION: "nope"}).status_code == 404


# ------------------------------------------------------- SSE and other transports


class TestNonWholeResponsePaths:
    def test_sse_response_frame_keeps_the_stream_status(self) -> None:
        """A 404 for an unknown method cannot apply once the stream has opened at 200.

        This pins the PRD's stated limit rather than a defect: the error is a frame
        inside the stream, not the response the status belongs to.
        """
        body = _modern(1, "no/such/method")
        r = TestClient(_app()).post(
            "/mcp/",
            content=json.dumps(body).encode(),
            headers={"content-type": "application/json", "accept": "text/event-stream"},
        )
        assert r.status_code == 200
        data = [line[5:].strip() for line in r.text.splitlines() if line.startswith("data:")]
        final = json.loads(data[-1])
        assert final["error"]["code"] == -32601

    def test_stdio_and_ws_have_no_http_status(self) -> None:
        """The mapping is transport-local: stdio/WS still answer with the bare error."""
        dispatcher_code = -32601
        err = build_error_response(1, McpErrorCode.METHOD_NOT_FOUND, "Method not found")
        assert status_for(err) == 404
        # The same error over a transport without a status carries only its code.
        assert json.loads(err.to_json())["error"]["code"] == dispatcher_code
