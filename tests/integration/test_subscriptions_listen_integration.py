"""``subscriptions/listen`` over the real Streamable HTTP controller (in-process ASGI)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from lauren import LaurenFactory, module
from lauren.testing import AsyncTestClient

from lauren_mcp import (
    HmacTokenVerifier,
    ListenConfig,
    McpServerModule,
    OAuthSettings,
    ResourcePolicy,
    mcp_resource,
    mcp_server,
    mcp_tool,
)
from lauren_mcp._era import META_REVISION_KEY
from lauren_mcp._mcp_version import MODERN
from lauren_mcp._server._catalog import McpCatalogManager
from lauren_mcp._server._listen import SubscriptionHub
from lauren_mcp._server._streamable import StreamableSessionStore
from lauren_mcp._server._subscriptions import ResourceSubscriptionManager

SUB_ID = "io.modelcontextprotocol/subscriptionId"
_META = {"_meta": {META_REVISION_KEY: MODERN}}
_ACCEPT = {"accept": "application/json, text/event-stream", "content-type": "application/json"}
RES = "https://tools-a.example.com/mcp"
ISS = "https://auth.example.com"
SECRET = "k" * 40


@mcp_server("/mcp")
class _Srv:
    @mcp_tool()
    async def add(self, a: int, b: int) -> int:
        """Add."""
        return a + b

    @mcp_resource("mem://note/1")
    async def note(self) -> str:
        """A note."""
        return "one"


def _app(**kw: Any) -> Any:
    kw.setdefault("transport", "streamable")

    @module(imports=[McpServerModule.for_root(_Srv, **kw)])
    class _App:
        pass

    return LaurenFactory.create(_App)


def _listen(ident: Any = 1, **params: Any) -> bytes:
    body = {
        "jsonrpc": "2.0",
        "id": ident,
        "method": "subscriptions/listen",
        "params": {**_META, **params},
    }
    return json.dumps(body).encode()


@asynccontextmanager
async def _client(app: Any) -> AsyncIterator[AsyncTestClient]:
    client = AsyncTestClient(app, base_url="http://localhost")
    try:
        yield client
    finally:
        await client.aclose()


class _Event:
    """One parsed SSE event (``aiter_sse`` of the test client holds back the last line)."""

    def __init__(self, block: str) -> None:
        self.event: str | None = None
        self.id: str | None = None
        data: list[str] = []
        for line in block.split("\n"):
            field, _, value = line.partition(":")
            value = value.removeprefix(" ")
            if field == "event":
                self.event = value
            elif field == "id":
                self.id = value
            elif field == "data":
                data.append(value)
        self.data: str | None = "\n".join(data) if data else None


class _SseReader:
    """Per-response SSE reader: its own byte buffer and line iterator.

    Keeping both on the response object (rather than in module-level dicts keyed by
    ``id(resp)``) is what makes a test independent of what ran before it: an id can be
    reused by a later response, and a stale entry would then hand that new response an
    exhausted iterator.
    """

    def __init__(self, resp: Any) -> None:
        self._resp = resp
        self._buf = ""
        self._it: Any | None = None

    async def events(self, n: int, timeout: float = 5.0) -> list[Any]:
        """The next *n* SSE events that carry data (heartbeat comments are skipped)."""
        out: list[Any] = []

        async def _read() -> None:
            while True:
                while "\n\n" in self._buf and len(out) < n:
                    block, self._buf = self._buf.split("\n\n", 1)
                    event = _Event(block)
                    if event.data is not None:
                        out.append(event)
                if len(out) == n:
                    return
                if self._it is None:
                    self._it = self._resp.aiter_bytes()
                self._buf += (await self._it.__anext__()).decode()

        await asyncio.wait_for(_read(), timeout)
        return out


async def _events(resp: Any, n: int, timeout: float = 5.0) -> list[Any]:
    """The next *n* SSE events that carry data (heartbeat comments are skipped)."""
    return await _SseReader(resp).events(n, timeout)


def _json(event: Any) -> dict[str, Any]:
    return json.loads(event.data)  # type: ignore[no-any-return]


async def _settle(predicate: Any, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.01)
    return bool(predicate())


async def _hub(app: Any) -> SubscriptionHub:
    return await app.container.resolve(SubscriptionHub)  # type: ignore[no-any-return]


# ---------------------------------------------------------------------------
# wire behaviour
# ---------------------------------------------------------------------------


async def test_listen_stream_lifecycle() -> None:
    app = _app()
    async with _client(app) as client:
        manager = await app.container.resolve(ResourceSubscriptionManager)
        async with client.stream(
            "POST",
            "/mcp/",
            content=_listen(
                7, notifications={"resourceSubscriptions": ["mem://note/1"]}, snapshot=False
            ),
            headers=_ACCEPT,
        ) as resp:
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("text/event-stream")
            (ack,) = await _events(resp, 1)
            frame = _json(ack)
            assert frame["method"] == "notifications/subscriptions/acknowledged"
            assert frame["params"]["notifications"] == {"resourceSubscriptions": ["mem://note/1"]}
            assert frame["params"]["_meta"][SUB_ID] == 7
            assert (await _hub(app)).stream_count == 1

            await manager.notify_updated("mem://note/1")
            (upd,) = await _events(resp, 1)
            body = _json(upd)
            assert body["method"] == "notifications/resources/updated"
            assert body["params"]["uri"] == "mem://note/1"
            assert body["params"]["_meta"][SUB_ID] == 7
            # No SSE id: resumability does not exist on this stream.
            assert ack.id is None and upd.id is None


async def test_snapshot_follows_ack_by_default() -> None:
    app = _app()
    async with (
        _client(app) as client,
        client.stream(
            "POST",
            "/mcp/",
            content=_listen(
                3,
                notifications={"toolsListChanged": True, "resourceSubscriptions": ["mem://note/1"]},
            ),
            headers=_ACCEPT,
        ) as resp,
    ):
        ack, *snaps = await _events(resp, 3)
        assert _json(ack)["method"] == "notifications/subscriptions/acknowledged"
        assert {_json(s)["method"] for s in snaps} == {
            "notifications/tools/list_changed",
            "notifications/resources/updated",
        }


async def test_two_subscriptions_one_stream_and_nothing_unrequested() -> None:
    app = _app()
    async with _client(app) as client:
        manager = await app.container.resolve(ResourceSubscriptionManager)
        catalog = await app.container.resolve(McpCatalogManager)
        async with client.stream(
            "POST",
            "/mcp/",
            content=_listen(
                1,
                notifications={"toolsListChanged": True, "resourceSubscriptions": ["mem://note/1"]},
                snapshot=False,
            ),
            headers=_ACCEPT,
        ) as resp:
            await _events(resp, 1)
            # Prompts change (not requested), then tools, then the resource.
            catalog.register_prompt(type("P", (), {"name": "p"})())
            catalog.register_tool(catalog.list_tools()[0])
            await manager.notify_updated("mem://note/1")
            got = await _events(resp, 2)
            assert [_json(e)["method"] for e in got] == [
                "notifications/tools/list_changed",
                "notifications/resources/updated",
            ]  # no prompts/list_changed: the server MUST NOT send unrequested types


async def test_unsupported_types_are_omitted_from_the_ack() -> None:
    app = _app()
    async with (
        _client(app) as client,
        client.stream(
            "POST",
            "/mcp/",
            # the fixture server has no prompts: promptsListChanged is not honoured
            content=_listen(
                1, notifications={"promptsListChanged": True, "toolsListChanged": True}
            ),
            headers=_ACCEPT,
        ) as resp,
    ):
        (ack, _snap) = await _events(resp, 2)
        assert _json(ack)["params"]["notifications"] == {"toolsListChanged": True}


async def test_malformed_request_is_invalid_params_not_a_stream() -> None:
    app = _app()
    async with _client(app) as client:
        r = await client.post(
            "/mcp/", content=_listen(1, notifications={"toolsListChanged": "yes"}), headers=_ACCEPT
        )
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("application/json")
        assert r.json()["error"]["code"] == -32602
        assert (await _hub(app)).stream_count == 0


async def test_requires_event_stream_accept() -> None:
    app = _app()
    async with _client(app) as client:
        r = await client.post(
            "/mcp/",
            content=_listen(1, notifications={"toolsListChanged": True}),
            headers={"content-type": "application/json", "accept": "application/json"},
        )
        assert r.status_code == 406
        assert (await _hub(app)).stream_count == 0


async def test_legacy_peer_gets_method_not_found() -> None:
    app = _app()
    async with _client(app) as client:
        body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "subscriptions/listen",
                "params": {"notifications": {"toolsListChanged": True}},
            }
        ).encode()
        # A legacy peer on a stateless server (no session needed) ...
        stateless = _app(stateless_http=True)
        async with _client(stateless) as sc:
            r = await sc.post(
                "/mcp/",
                content=body,
                headers={"content-type": "application/json", "accept": "application/json"},
            )
            assert r.json()["error"]["code"] == -32601
        # ... and on a sessioned one: it has no session, so it never gets that far.
        r = await client.post("/mcp/", content=body, headers=_ACCEPT)
        assert r.status_code == 400
        assert (await _hub(app)).stream_count == 0


async def test_get_rejected_for_modern_peer_and_still_works_for_legacy() -> None:
    app = _app()
    async with _client(app) as client:
        r = await client.get(
            "/mcp/", headers={"accept": "text/event-stream", "mcp-protocol-version": MODERN}
        )
        assert r.status_code == 405
        assert "subscriptions/listen" in r.json()["error"]
        assert "not implemented" not in r.json()["error"]

        init = await client.post(
            "/mcp/",
            content=json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-11-25",
                        "capabilities": {},
                        "clientInfo": {"name": "t", "version": "0"},
                    },
                }
            ).encode(),
            headers=_ACCEPT,
        )
        session = init.headers["mcp-session-id"]
        async with client.stream(
            "GET", "/mcp/", headers={"accept": "text/event-stream", "mcp-session-id": session}
        ) as resp:
            assert resp.status_code == 200
            sessions = await app.container.resolve(StreamableSessionStore)
            sessions.get(session).push_queue.put_nowait(
                json.dumps({"jsonrpc": "2.0", "method": "x"})
            )
            (ev,) = await _events(resp, 1)
            assert _json(ev)["method"] == "x"


async def test_legacy_subscribe_unchanged_alongside_listen() -> None:
    app = _app()
    async with _client(app) as client:
        manager = await app.container.resolve(ResourceSubscriptionManager)
        init = await client.post(
            "/mcp/",
            content=json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-11-25",
                        "capabilities": {},
                        "clientInfo": {"name": "t", "version": "0"},
                    },
                }
            ).encode(),
            headers=_ACCEPT,
        )
        session = init.headers["mcp-session-id"]
        sub = await client.post(
            "/mcp/",
            content=json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "resources/subscribe",
                    "params": {"uri": "mem://note/1"},
                }
            ).encode(),
            headers={"content-type": "application/json", "mcp-session-id": session},
        )
        assert sub.json()["result"] == {}
        assert manager.subscription_count == 1

        async with client.stream(
            "POST",
            "/mcp/",
            content=_listen(
                5, notifications={"resourceSubscriptions": ["mem://note/1"]}, snapshot=False
            ),
            headers=_ACCEPT,
        ) as resp:
            await _events(resp, 1)
            await manager.notify_updated("mem://note/1")
            (upd,) = await _events(resp, 1)
            assert _json(upd)["params"]["_meta"][SUB_ID] == 5
            sessions = await app.container.resolve(StreamableSessionStore)
            legacy = sessions.get(session).push_queue.get_nowait()
            # byte-identical legacy notification: no _meta, no seq
            assert json.loads(legacy) == {
                "jsonrpc": "2.0",
                "method": "notifications/resources/updated",
                "params": {"uri": "mem://note/1"},
            }


# ---------------------------------------------------------------------------
# lifecycle, bounds
# ---------------------------------------------------------------------------


async def test_client_disconnect_unsubscribes() -> None:
    app = _app()
    hub = None
    async with _client(app) as client:
        hub = await _hub(app)
        async with client.stream(
            "POST",
            "/mcp/",
            content=_listen(1, notifications={"resourceSubscriptions": ["mem://note/1"]}),
            headers=_ACCEPT,
        ) as resp:
            await _events(resp, 1)
            assert hub.stream_count == 1
            assert hub._by_resource
        # The client left: the server-side stream, its queue and its index entries go.
        assert await _settle(lambda: hub.stream_count == 0)
        assert hub._by_resource == {} and hub._by_list == {}


async def test_slow_consumer_does_not_grow_memory() -> None:
    app = _app(listen=ListenConfig(queue_frames=8))
    async with _client(app) as client:
        hub = await _hub(app)
        async with client.stream(
            "POST",
            "/mcp/",
            content=_listen(1, notifications={"resourceSubscriptions": ["mem://note/1"]}),
            headers=_ACCEPT,
        ) as resp:
            await _events(resp, 1)
            manager = await app.container.resolve(ResourceSubscriptionManager)
            # The client reads nothing from here on.
            for n in range(3000):
                await manager.notify_updated("mem://note/1")
            (stream,) = hub._streams.values()
            assert stream.queued_frames <= 8
            assert stream.dropped > 0
            assert resp.status_code == 200


async def test_resubscribe_after_break_converges() -> None:
    app = _app()
    async with _client(app) as client:
        filt = {"toolsListChanged": True, "resourceSubscriptions": ["mem://note/1"]}
        async with client.stream(
            "POST", "/mcp/", content=_listen(1, notifications=filt), headers=_ACCEPT
        ) as resp:
            await _events(resp, 3)
        # Changes happen while nobody listens; the second stream is told to re-read once.
        manager = await app.container.resolve(ResourceSubscriptionManager)
        await manager.notify_updated("mem://note/1")
        async with client.stream(
            "POST", "/mcp/", content=_listen(2, notifications=filt), headers=_ACCEPT
        ) as resp:
            ack, *snaps = await _events(resp, 3)
            assert _json(ack)["params"]["_meta"][SUB_ID] == 2
            assert {_json(s)["method"] for s in snaps} == {
                "notifications/tools/list_changed",
                "notifications/resources/updated",
            }


async def test_stream_cap_answers_503() -> None:
    app = _app(listen=ListenConfig(max_streams=1))
    async with _client(app) as client:
        async with client.stream(
            "POST",
            "/mcp/",
            content=_listen(1, notifications={"toolsListChanged": True}),
            headers=_ACCEPT,
        ) as first:
            await _events(first, 2)
            r = await client.post(
                "/mcp/",
                content=_listen(2, notifications={"toolsListChanged": True}),
                headers=_ACCEPT,
            )
            assert r.status_code == 503
            assert r.headers["retry-after"]


async def test_server_shutdown_answers_with_a_complete_result() -> None:
    app = _app()
    async with _client(app) as client:
        hub = await _hub(app)
        async with client.stream(
            "POST",
            "/mcp/",
            content=_listen(9, notifications={"toolsListChanged": True}, snapshot=False),
            headers=_ACCEPT,
        ) as resp:
            await _events(resp, 1)
            assert hub.close_all() == 1
            result, end = await _events(resp, 2)
            body = _json(result)
            assert body["id"] == 9
            assert body["result"] == {"resultType": "complete", "_meta": {SUB_ID: 9}}
            assert end.event == "end"
        assert hub.stream_count == 0


async def test_list_result_is_not_a_listen_stream() -> None:
    """A plain request on a server with listen enabled is unchanged (JSON, one response)."""
    app = _app()
    async with _client(app) as client:
        r = await client.post(
            "/mcp/",
            content=json.dumps(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": _META}
            ).encode(),
            headers={"content-type": "application/json"},
        )
        assert r.json()["result"]["resultType"] == "complete"
        assert (await _hub(app)).stream_count == 0


# ---------------------------------------------------------------------------
# authorization and transport security run first
# ---------------------------------------------------------------------------


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _token(**over: Any) -> str:
    claims: dict[str, Any] = {"aud": RES, "iss": ISS, "exp": time.time() + 600}
    claims.update(over)
    h = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    p = _b64(json.dumps(claims).encode())
    sig = hmac.new(SECRET.encode(), f"{h}.{p}".encode(), hashlib.sha256).digest()
    return f"{h}.{p}.{_b64(sig)}"


def _secured_app() -> Any:
    class _PR:
        def to_dict(self) -> dict[str, Any]:
            return {"resource": RES, "authorization_servers": [ISS]}

    settings = OAuthSettings(
        protected_resource_metadata=_PR(),
        verifier=HmacTokenVerifier(SECRET),
        resource_policy=ResourcePolicy(RES, issuer=ISS),
    )
    return _app(oauth_settings=settings)


async def test_unauthenticated_listen_is_401_and_registers_nothing() -> None:
    app = _secured_app()
    async with _client(app) as client:
        body = _listen(1, notifications={"toolsListChanged": True})
        for headers in (
            _ACCEPT,
            {**_ACCEPT, "authorization": f"Bearer {_token(aud='https://other.example/mcp')}"},
        ):
            r = await client.post("/mcp/", content=body, headers=headers)
            assert r.status_code == 401
            assert r.headers["www-authenticate"].startswith("Bearer")
        assert (await _hub(app)).stream_count == 0


async def test_authenticated_listen_streams() -> None:
    app = _secured_app()
    async with (
        _client(app) as client,
        client.stream(
            "POST",
            "/mcp/",
            content=_listen(1, notifications={"toolsListChanged": True}),
            headers={**_ACCEPT, "authorization": f"Bearer {_token()}"},
        ) as resp,
    ):
        assert resp.status_code == 200
        (ack, _snap) = await _events(resp, 2)
        assert _json(ack)["method"] == "notifications/subscriptions/acknowledged"


async def test_stream_ends_when_the_opening_token_expires() -> None:
    app = _secured_app()
    async with (
        _client(app) as client,
        client.stream(
            "POST",
            "/mcp/",
            content=_listen(1, notifications={"toolsListChanged": True}, snapshot=False),
            headers={**_ACCEPT, "authorization": f"Bearer {_token(exp=time.time() + 0.6)}"},
        ) as resp,
    ):
        await _events(resp, 1)
        (end,) = await _events(resp, 1, timeout=5)
        assert end.event == "end"
        assert _json(end)["reason"] == "token_expired"
        hub = await _hub(app)
        assert await _settle(lambda: hub.stream_count == 0)


async def test_transport_security_runs_before_listen() -> None:
    app = _app()
    async with _client(app) as client:
        r = await client.post(
            "/mcp/",
            content=_listen(1, notifications={"toolsListChanged": True}),
            headers={**_ACCEPT, "host": "evil.example.com"},
        )
        assert r.status_code in (400, 403)
        assert (await _hub(app)).stream_count == 0
