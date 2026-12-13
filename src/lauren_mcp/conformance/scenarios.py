"""Load and execute the repo-local conformance scenarios.

Scenarios are data (``tests/conformance/scenarios.toml``); each one drives a real
fixture server over stdio or Streamable HTTP with plain JSON-RPC and evaluates an
assertion expression against the result.  The expressions are repo-controlled
text, evaluated with an empty ``__builtins__`` apart from a few pure helpers.
"""

from __future__ import annotations

import json
import os
import select
import sys
import threading
import time
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lauren_mcp._mcp_version import LATEST, LEGACY_LATEST

ROOT = Path(__file__).resolve().parents[3]
SCENARIOS_FILE = ROOT / "tests" / "conformance" / "scenarios.toml"
ERAS = ("legacy", "modern")
PINS = ("spec", "current")
TRANSPORTS = ("stdio", "streamable")
KINDS = ("rpc", "http-no-session", "cancel", "modern", "mrtr", "http")
#: Fixture servers a scenario can run against: the default (sessions for legacy peers)
#: and one built with ``stateless_http=True``.
TARGETS = ("default", "stateless")
RPC_TIMEOUT = 60.0


@dataclass(frozen=True)
class Scenario:
    id: str
    era: str
    transport: str
    pins: str
    assertion: str
    kind: str = "rpc"
    # Explicit revision to request; ``None`` means "the newest revision of this
    # scenario's era" (LATEST for modern, LEGACY_LATEST for legacy).
    version: str | None = None
    method: str = "initialize"
    params: dict[str, Any] | None = None
    spec_assertion: str | None = None
    note: str = ""
    #: Capabilities the scenario's client declares in the ``initialize`` handshake.
    #: The default is ``{}``; a scenario that negotiates a capability (tasks) sets it.
    capabilities: dict[str, Any] | None = None
    #: ``kind = "mrtr"``: ``inputResponses`` sent on the retry.
    answers: dict[str, Any] | None = None
    #: ``kind = "mrtr"``: corrupt the ``requestState`` before echoing it.
    tamper: bool = False
    #: ``kind = "http"``: the HTTP verb (``method``/``params`` form the body of a POST).
    http_method: str = "POST"
    #: ``kind = "http"``: extra request headers.
    headers: dict[str, str] | None = None
    #: Which fixture server this scenario runs against (Streamable HTTP only).
    target: str = "default"


def load_scenarios(path: Path = SCENARIOS_FILE) -> tuple[dict[str, Any], list[Scenario]]:
    """Return ``(meta, scenarios)`` parsed from *path*."""
    data = tomllib.loads(path.read_text())
    out = []
    for raw in data.get("scenario", []):
        out.append(
            Scenario(
                id=raw["id"],
                era=raw["era"],
                transport=raw["transport"],
                pins=raw["pins"],
                assertion=raw["assert"],
                kind=raw.get("kind", "rpc"),
                version=raw.get("version"),
                method=raw.get("method", "initialize"),
                params=raw.get("params"),
                spec_assertion=raw.get("spec_assert"),
                note=raw.get("note", ""),
                capabilities=raw.get("capabilities"),
                answers=raw.get("answers"),
                tamper=bool(raw.get("tamper", False)),
                http_method=raw.get("http_method", "POST"),
                headers=raw.get("headers"),
                target=raw.get("target", "default"),
            )
        )
    return data.get("meta", {}), out


class _Obj(dict):  # type: ignore[type-arg]
    """dict with attribute access, so assertions read ``result.contents[0].text``."""

    def __getattr__(self, name: str) -> Any:
        try:
            return _wrap(self[name])
        except KeyError:
            raise AttributeError(name) from None


class _List(list):  # type: ignore[type-arg]
    def __getitem__(self, i: Any) -> Any:
        return _wrap(super().__getitem__(i))

    def __iter__(self) -> Any:
        return (_wrap(x) for x in list.__iter__(self))


def _wrap(value: Any) -> Any:
    if isinstance(value, dict) and not isinstance(value, _Obj):
        return _Obj(value)
    if isinstance(value, list) and not isinstance(value, _List):
        return _List(value)
    return value


def _evaluate(expr: str, ns: dict[str, Any]) -> bool:
    safe = {"set": set, "len": len, "any": any, "all": all, "str": str}
    return bool(eval(expr, {"__builtins__": safe, **ns}))  # noqa: S307


class RpcError(Exception):
    def __init__(self, error: dict[str, Any]) -> None:
        super().__init__(json.dumps(error))
        self.error = error


class _StdioClient:
    def __init__(self) -> None:
        from tests.conformance import harness

        self._harness = harness
        self.proc = harness.spawn_stdio()
        self._buf = b""
        self._next = 0
        self.init_headers: dict[str, str] = {}

    def _readline(self, deadline: float) -> bytes:
        assert self.proc.stdout is not None
        fd = self.proc.stdout.fileno()
        while b"\n" not in self._buf:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("no response from stdio server")
            ready, _, _ = select.select([fd], [], [], remaining)
            if ready:
                chunk = os.read(fd, 65536)
                if not chunk:
                    raise RuntimeError("stdio server closed its stdout")
                self._buf += chunk
        line, _, self._buf = self._buf.partition(b"\n")
        return line

    def _send(self, msg: dict[str, Any]) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(msg).encode() + b"\n")
        self.proc.stdin.flush()

    def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        self._next += 1
        rid = self._next
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}})
        deadline = time.monotonic() + RPC_TIMEOUT
        while True:
            msg = json.loads(self._readline(deadline))
            if msg.get("id") == rid:
                if "error" in msg:
                    raise RpcError(msg["error"])
                return msg["result"]

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def close(self) -> None:
        self._harness.stop(self.proc)


class _HttpClient:
    def __init__(self, url: str) -> None:
        self.url = url
        self.session: str | None = None
        self.protocol: str | None = None
        self.init_headers: dict[str, str] = {}
        self._next = 0
        self._lock = threading.Lock()

    def post(
        self, body: dict[str, Any], *, with_session: bool = True
    ) -> tuple[int, dict[str, str], Any]:
        headers = {"content-type": "application/json", "accept": "application/json"}
        if with_session and self.session:
            headers["mcp-session-id"] = self.session
        if with_session and self.protocol:
            headers["mcp-protocol-version"] = self.protocol
        return self.send("POST", headers, body)

    def send(
        self, verb: str, headers: dict[str, str], body: dict[str, Any] | None = None
    ) -> tuple[int, dict[str, str], Any]:
        """One raw HTTP request; returns ``(status, lowercased headers, parsed JSON | None)``."""
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url, data, headers, method=verb)  # noqa: S310
        try:
            with urllib.request.urlopen(req, timeout=RPC_TIMEOUT) as resp:  # noqa: S310
                status, hdrs, raw = resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as exc:
            status, hdrs, raw = exc.code, exc.headers, exc.read()
        lowered = {k.lower(): v for k, v in hdrs.items()}
        try:
            payload: Any = json.loads(raw) if raw.strip() else None
        except ValueError:
            payload = None
        return status, lowered, payload

    def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        with self._lock:
            self._next += 1
            rid = self._next
        status, hdrs, payload = self.post(
            {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}
        )
        if method == "initialize":
            self.init_headers = hdrs
            self.session = hdrs.get("mcp-session-id")
            if isinstance(payload, dict) and "result" in payload:
                self.protocol = payload["result"].get("protocolVersion")
        if not isinstance(payload, dict):
            raise RuntimeError(f"HTTP {status} with no JSON body for {method}")
        if "error" in payload:
            raise RpcError(payload["error"])
        return payload["result"]

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        self.post({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def close(self) -> None:
        pass



def _revision_for(scenario: Scenario) -> str:
    """The protocol revision a scenario requests.

    An explicit ``version`` wins.  Otherwise the newest revision *of that scenario's
    era*: ``LATEST`` for modern, ``LEGACY_LATEST`` for legacy.  Falling back to
    ``LATEST`` for a legacy scenario would ask for a modern revision over an
    ``initialize`` handshake, which is a dialect mismatch, not a legacy test.
    """
    if scenario.version:
        return scenario.version
    return LEGACY_LATEST if scenario.era == "legacy" else LATEST


def _handshake(client: Any, version: str, capabilities: dict[str, Any] | None = None) -> Any:
    result = client.request(
        "initialize",
        {
            "protocolVersion": version,
            "capabilities": capabilities or {},
            "clientInfo": {"name": "lmcp-conformance", "version": "0"},
        },
    )
    client.notify("notifications/initialized")
    return result


def _execute(sc: Scenario, client: Any) -> dict[str, Any]:
    """Drive *client* per *sc.kind* and return the assertion namespace."""
    if sc.kind == "http-no-session":
        status, _, _ = client.post(
            {"jsonrpc": "2.0", "id": 99, "method": "tools/list", "params": {}}, with_session=False
        )
        return {"request_without_session": _Obj(status=status)}
    if sc.kind == "http":
        # One raw request, no handshake and no implicit session or version header: the
        # scenario states every header it sends, so what the server does with their
        # absence or contradiction is what is measured.
        headers = {"accept": "application/json", **(sc.headers or {})}
        body: dict[str, Any] | None = None
        if sc.http_method == "POST":
            headers.setdefault("content-type", "application/json")
            body = {"jsonrpc": "2.0", "id": 1, "method": sc.method, "params": sc.params or {}}
        status, hdrs, payload = client.send(sc.http_method, headers, body)
        return {"status": status, "response_headers": hdrs, "body": _wrap(payload)}
    if sc.kind == "cancel":
        _handshake(client, _revision_for(sc))
        outcome: dict[str, Any] = {}

        def call() -> None:
            t0 = time.monotonic()
            try:
                outcome["result"] = client.request(
                    "tools/call", {"name": "slow", "arguments": {"seconds": 3}}
                )
            except RpcError as exc:
                outcome["error"] = exc.error
            except RuntimeError:
                # A cancelled request gets no response (spec); HTTP answers 202.
                outcome["cancelled"] = True
            outcome["elapsed"] = time.monotonic() - t0

        thread = threading.Thread(target=call)
        thread.start()
        time.sleep(0.5)
        # The id of the in-flight call is the one the client just allocated.
        client.notify(
            "notifications/cancelled", {"requestId": client._next, "reason": "conformance"}
        )
        thread.join(timeout=30)
        return {"elapsed": outcome.get("elapsed", 99.0), "outcome": _wrap(outcome)}
    if sc.kind == "modern":
        # Modern era: no handshake; the scenario's params carry their own ``_meta``.
        try:
            return {"result": _wrap(client.request(sc.method, sc.params or {})), "error": None}
        except RpcError as exc:
            return {"result": None, "error": _wrap(exc.error)}
    if sc.kind == "mrtr":
        # Modern multi round-trip: call, then retry with the echoed ``requestState``.
        first = client.request(sc.method, sc.params or {})
        state = first["requestState"]
        if sc.tamper:
            state = state[:-2] + ("A" if state[-2] != "A" else "B") + state[-1]
        retry = {**(sc.params or {}), "requestState": state, "inputResponses": sc.answers or {}}
        try:
            return {
                "first": _wrap(first),
                "result": _wrap(client.request(sc.method, retry)),
                "error": None,
            }
        except RpcError as exc:
            return {"first": _wrap(first), "result": None, "error": _wrap(exc.error)}
    init = _handshake(client, _revision_for(sc), sc.capabilities)
    # A JSON-RPC error is a legitimate observation, not a broken scenario: the modern
    # and mrtr kinds already expose `error`, so the legacy kind does too. Without this
    # only a *successful* legacy reply could be asserted.
    try:
        result = init if sc.method == "initialize" else client.request(sc.method, sc.params or {})
    except RpcError as exc:
        return {"result": None, "error": _wrap(exc.error), "response_headers": client.init_headers}
    return {"result": _wrap(result), "error": None, "response_headers": client.init_headers}


def run_scenario(
    sc: Scenario, *, http_url: str | None, stateless_url: str | None = None
) -> tuple[str, str]:
    """Run one scenario; return ``(status, detail)``.

    *http_url* is the default Streamable HTTP fixture; *stateless_url* the one built
    with ``stateless_http=True`` (used by scenarios with ``target = "stateless"``).
    """
    ensure_importable()
    client: Any
    if sc.transport == "stdio":
        client = _StdioClient()
    else:
        url = stateless_url if sc.target == "stateless" else http_url
        if url is None:
            return "error", f"no {sc.target} HTTP target available"
        client = _HttpClient(url)
    try:
        ns = _execute(sc, client)
        if sc.pins == "current":
            if sc.spec_assertion and _evaluate(sc.spec_assertion, ns):
                return "pass", "spec behaviour observed"
            return (
                ("debt", "current behaviour pinned")
                if _evaluate(sc.assertion, ns)
                else ("fail", "assertion false")
            )
        return ("pass", "") if _evaluate(sc.assertion, ns) else ("fail", "assertion false")
    except Exception as exc:  # noqa: BLE001
        return "error", f"{type(exc).__name__}: {exc}"
    finally:
        client.close()


def ensure_importable() -> None:
    """Make ``tests.conformance`` importable from a source checkout."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
