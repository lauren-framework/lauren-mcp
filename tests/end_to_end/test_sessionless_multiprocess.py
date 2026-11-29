"""Two real server processes behind a round-robin: no state may live between requests.

This is the deployment the sessionless transport exists for.  Two OS processes bind two
ports; the "load balancer" in this test alternates between them for every request, so a
client conversation is spread over both.  Nothing in-process can carry it.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from lauren_mcp._era import META_REVISION_KEY
from lauren_mcp._mcp_version import MODERN
from tests.conformance import harness

_SECRET = "shared-by-every-replica"
_META = {
    "_meta": {
        META_REVISION_KEY: MODERN,
        "io.modelcontextprotocol/clientInfo": {"name": "t", "version": "0"},
        "io.modelcontextprotocol/clientCapabilities": {"elicitation": {}},
    }
}
_BOOK = {"name": "confirm_booking", "arguments": {"destination": "LIS"}, **_META}


def _post(url: str, body: dict[str, Any], **headers: str) -> tuple[int, dict[str, str], Any]:
    req = urllib.request.Request(  # noqa: S310
        url,
        json.dumps(body).encode(),
        {"content-type": "application/json", "accept": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
            status, hdrs, raw = resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as exc:
        status, hdrs, raw = exc.code, exc.headers, exc.read()
    return status, {k.lower(): v for k, v in hdrs.items()}, json.loads(raw) if raw.strip() else None


def _rpc(id_: int, method: str, params: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": id_, "method": method, "params": params}


@contextlib.contextmanager
def _replicas(*secrets: str, stateless: bool = True) -> Iterator[list[str]]:
    with contextlib.ExitStack() as stack:
        urls = [
            stack.enter_context(
                harness.http_target(stateless=stateless, env={"LAUREN_MCP_MRTR_SECRET": secret})
            ).url
            for secret in secrets
        ]
        yield [u for u in urls if u is not None]


@pytest.fixture(scope="module")
def pair() -> Iterator[list[str]]:
    with _replicas(_SECRET, _SECRET) as urls:
        yield urls


def _balancer(urls: list[str]) -> Callable[..., tuple[int, dict[str, str], Any]]:
    cycle = itertools.cycle(urls)
    return lambda body, **headers: _post(next(cycle), body, **headers)


def test_modern_requests_are_answered_identically_by_both_processes(pair: list[str]) -> None:
    bodies = [_post(u, _rpc(1, "tools/list", _META))[2] for u in pair]
    assert bodies[0]["result"]["tools"] and bodies[0] == bodies[1]


def test_mrtr_state_minted_by_one_process_resumes_on_the_other(pair: list[str]) -> None:
    status, hdrs, body = _post(pair[0], _rpc(1, "tools/call", _BOOK))
    assert status == 200 and "mcp-session-id" not in hdrs
    first = body["result"]
    assert first["resultType"] == "input_required"
    retry = {
        **_BOOK,
        "requestState": first["requestState"],
        "inputResponses": {"confirm": {"action": "accept", "content": {"confirm": True}}},
    }
    status, _, body = _post(pair[1], _rpc(2, "tools/call", retry))
    assert status == 200
    assert body["result"]["resultType"] == "complete"
    assert body["result"]["content"][0]["text"] == "booked LIS"


def test_legacy_client_conversation_alternates_between_processes(pair: list[str]) -> None:
    send = _balancer(pair)
    status, hdrs, body = send(
        _rpc(
            0,
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "c", "version": "1"},
            },
        )
    )
    assert status == 200 and "mcp-session-id" not in hdrs
    assert body["result"]["protocolVersion"] == "2025-11-25"
    for i in range(1, 7):
        status, hdrs, body = send(
            _rpc(i, "tools/call", {"name": "echo", "arguments": {"text": f"m{i}"}}),
            **{"mcp-protocol-version": "2025-11-25"},
        )
        assert status == 200 and "mcp-session-id" not in hdrs
        assert body["result"]["content"][0]["text"] == f"m{i}"


def test_replicas_with_different_secrets_reject_each_others_state() -> None:
    with _replicas("secret-one", "secret-two") as (a, b):
        first = _post(a, _rpc(1, "tools/call", _BOOK))[2]["result"]
        retry = {**_BOOK, "requestState": first["requestState"], "inputResponses": {}}
        error = _post(b, _rpc(2, "tools/call", retry))[2]["error"]
        assert error["code"] == -32602 and error["data"]["field"] == "requestState"


def test_without_stateless_http_a_session_is_pinned_to_its_process() -> None:
    """The sticky baseline: the legacy session minted by one process is unknown to the other."""
    with _replicas(_SECRET, _SECRET, stateless=False) as (a, b):
        status, hdrs, _ = _post(
            a,
            _rpc(0, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {}}),
        )
        sid = hdrs["mcp-session-id"]
        assert _post(a, _rpc(1, "tools/list", {}), **{"mcp-session-id": sid})[0] == 200
        assert _post(b, _rpc(2, "tools/list", {}), **{"mcp-session-id": sid})[0] == 404
