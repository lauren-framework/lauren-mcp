"""Multi Round-Trip Requests (MRTR): ``resultType: "input_required"`` for ``tools/call``.

The ``2026-07-28`` era replaces the nested server-to-client request (a tool that
blocks while the server sends ``elicitation/create`` or ``sampling/createMessage``
on an open channel) with a *returned* request: the tool call ends with an
``InputRequiredResult``, the client gathers the answers and sends ``tools/call``
again carrying ``inputResponses`` and an opaque ``requestState``, and the server
re-enters the tool from the top.  No session and no open channel are needed.

Wire shape (schema ``draft``, ``InputRequiredResult`` / ``InputResponseRequestParams``)::

    result: {"resultType": "input_required",
             "inputRequests": {"<key>": {"method": "elicitation/create",
                                         "params": {"mode": "form", "message": ...,
                                                    "requestedSchema": {...}}}},
             "requestState": "<opaque>"}
    next request params: {"name": ..., "arguments": ..., "requestState": "<opaque>",
                          "inputResponses": {"<key>": {"action": "accept", "content": {...}}}}

``requestState`` is attacker-controlled input, so it is HMAC-SHA256 signed and bound
to the tool name, a digest of the call's arguments and an expiry
(:class:`MrtrStateCodec`).  It is integrity-protected, **not** encrypted: do not
put secrets in ``ctx.request_input(data=...)``.

Only the stdlib is used (``base64``, ``hashlib``, ``hmac``, ``json``, ``zlib``).
"""

from __future__ import annotations

import base64
import functools
import hashlib
import hmac
import json
import os
import time
import zlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from lauren_mcp._server._dispatcher import McpInvalidParamsError

#: ``resultType`` of a result that asks the client for more input.
RESULT_TYPE_INPUT_REQUIRED: Final = "input_required"

#: Methods an ``inputRequests`` entry may carry that this server can emit.
ELICITATION_METHOD: Final = "elicitation/create"
SAMPLING_METHOD: Final = "sampling/createMessage"

_STATE_VERSION: Final = "v1"
DEFAULT_MAX_AGE: Final = 300.0
#: Upper bound on the JSON body of a ``requestState`` before compression/encoding.
MAX_STATE_BYTES: Final = 4096
#: Longest ``requestState`` string we will even try to decode.
_MAX_TOKEN_CHARS: Final = 32768
#: Env var holding the signing secret shared by every worker process.
SECRET_ENV: Final = "LAUREN_MCP_MRTR_SECRET"


class McpInputDeclined(RuntimeError):
    """The user declined or cancelled a requested input.

    Raised by :meth:`McpToolContext.request_input` (both eras) when the answer's
    ``action`` is not ``"accept"``.  Uncaught, it becomes a tool execution error
    (``isError: true``) with a message naming the key and the action.
    """

    def __init__(self, key: str, action: str) -> None:
        super().__init__(f"input {key!r} was {action}")
        self.key = key
        self.action = action


@dataclass(frozen=True, slots=True)
class InputRequest:
    """One entry of ``inputRequests``: a server request the client must answer."""

    key: str
    method: str
    params: dict[str, Any]

    def to_wire(self) -> dict[str, Any]:
        return {"method": self.method, "params": self.params}


class McpInputRequired(BaseException):  # noqa: N818 - control-flow signal, not an error
    """Raised by ``ctx.request_input()`` to yield a round trip to the peer.

    Inherits :class:`BaseException` (like ``StopAsyncIteration``) so that a
    resumption point is not swallowed by an ``except Exception`` in a tool body or
    in third-party middleware; the ``tools/call`` handler converts it into a
    ``resultType: "input_required"`` result.
    """

    def __init__(
        self,
        request: InputRequest | None = None,
        data: dict[str, Any] | None = None,
        *,
        requests: tuple[InputRequest, ...] | None = None,
    ) -> None:
        # ``requests`` carries one round trip for several questions; ``request``
        # stays the single-question spelling every existing caller uses.
        if requests is None:
            requests = (request,) if request is not None else ()
        if not requests:
            raise ValueError("McpInputRequired needs at least one InputRequest")
        super().__init__(requests[0].key)
        self.requests: tuple[InputRequest, ...] = tuple(requests)
        self.data = data or {}

    @property
    def request(self) -> InputRequest:
        """The first pending request (the single-question case, unchanged)."""
        return self.requests[0]


class _InputDeferred(Exception):
    """Internal: one question was recorded in a batch; skip to the next one.

    Never escapes the tool body — :meth:`McpToolContext.request_inputs` catches it.
    A plain ``Exception`` so a tool's own ``except Exception`` cannot swallow it
    before the batch loop sees it would be wrong; the batch loop is the only
    handler and it is always the caller of ``request_input``.
    """


class InputBatch:
    """Collects several questions into *one* round trip.

    ``request_inputs()`` installs a batch on the context, runs the questions in
    order, and raises a single :class:`McpInputRequired` carrying every question
    that is still unanswered.  Each ``request_input`` inside the batch either
    returns its already-supplied answer or records itself here.
    """

    __slots__ = ("data", "pending")

    def __init__(self) -> None:
        self.pending: list[InputRequest] = []
        self.data: dict[str, Any] = {}

    def add(self, request: InputRequest) -> None:
        if all(existing.key != request.key for existing in self.pending):
            self.pending.append(request)

    def empty(self) -> bool:
        return not self.pending


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _unb64(text: str, field_name: str = "requestState") -> bytes:
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (ValueError, TypeError):
        raise McpInvalidParamsError(field_name, "malformed requestState token") from None


def arguments_digest(arguments: Mapping[str, Any] | None) -> str:
    """Stable digest of a call's arguments, used to bind a token to its request."""
    canonical = json.dumps(arguments or {}, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()[:32]


@dataclass(frozen=True, slots=True)
class MrtrState:
    """What a verified ``requestState`` carries back into the tool."""

    pending: tuple[str, ...] = ()
    answers: dict[str, Any] = field(default_factory=dict)
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class MrtrStateCodec:
    """Encodes and decodes the opaque ``requestState`` token.

    The token is ``v1.<zlib(json)>.<hmac>``.  It is *self-contained* (no session or
    server-side store, so any worker holding the same secret can resume), *tamper
    evident* (constant-time HMAC check before the body is even decompressed),
    *tool- and request-bound* (a token for one tool or one argument set is rejected
    anywhere else) and *time-bound* (``max_age`` seconds).  It does not make a
    token single-use; a tool that needs that must enforce it itself.
    """

    secret: bytes
    max_age: float = DEFAULT_MAX_AGE
    max_bytes: int = MAX_STATE_BYTES
    clock: Callable[[], float] = time.time

    @classmethod
    def from_env(cls, max_age: float = DEFAULT_MAX_AGE) -> MrtrStateCodec:
        """Build a codec from ``LAUREN_MCP_MRTR_SECRET``.

        Without the variable a per-process random secret is used: correct for one
        process, and it degrades safely (a token minted by another process is
        rejected with ``-32602``) rather than accepting anything under a shared
        default.  Set the variable when running more than one worker.
        """
        raw = os.environ.get(SECRET_ENV)
        return cls(secret=raw.encode() if raw else os.urandom(32), max_age=max_age)

    def _mac(self, raw: bytes) -> bytes:
        return hmac.new(self.secret, raw, hashlib.sha256).digest()

    def encode(
        self,
        *,
        tool: str,
        digest: str,
        pending: list[str],
        answers: Mapping[str, Any],
        data: Mapping[str, Any],
        method: str = "tools/call",
    ) -> str:
        body = json.dumps(
            {
                "t": tool,
                "m": method,
                "a": digest,
                "p": pending,
                "r": dict(answers),
                "d": dict(data),
                "iat": round(self.clock(), 3),
            },
            separators=(",", ":"),
            sort_keys=True,
        ).encode()
        if len(body) > self.max_bytes:
            raise McpInvalidParamsError(
                "requestState",
                f"MRTR state exceeds {self.max_bytes} bytes; pass less data in "
                "ctx.request_input(data=...) and re-read it instead",
            )
        raw = zlib.compress(body, 9)
        return f"{_STATE_VERSION}.{_b64(raw)}.{_b64(self._mac(raw))}"

    def decode(
        self, token: Any, *, tool: str, digest: str, method: str = "tools/call"
    ) -> MrtrState:
        """Verify *token* and return its content, or raise ``McpInvalidParamsError``.

        Every failure names the field ``requestState`` and never echoes the token.
        """
        if not isinstance(token, str):
            raise McpInvalidParamsError("requestState", "requestState must be a string")
        if len(token) > _MAX_TOKEN_CHARS:
            raise McpInvalidParamsError("requestState", "malformed requestState token")
        version, _, rest = token.partition(".")
        payload, _, mac_text = rest.partition(".")
        if version != _STATE_VERSION or not payload or not mac_text:
            raise McpInvalidParamsError("requestState", "malformed requestState token")
        raw = _unb64(payload)
        if not hmac.compare_digest(self._mac(raw), _unb64(mac_text)):
            raise McpInvalidParamsError("requestState", "requestState signature mismatch")
        try:
            inflater = zlib.decompressobj()
            body_raw = inflater.decompress(raw, self.max_bytes + 1)
            if len(body_raw) > self.max_bytes or inflater.unconsumed_tail:
                raise ValueError("oversized")
            body = json.loads(body_raw)
            if not isinstance(body, dict):
                raise ValueError("not an object")
            issued = float(body["iat"])
        except (zlib.error, ValueError, KeyError, TypeError):
            raise McpInvalidParamsError("requestState", "malformed requestState token") from None
        if body.get("t") != tool or body.get("m") != method:
            raise McpInvalidParamsError("requestState", "requestState was not issued for this tool")
        if body.get("a") != digest:
            raise McpInvalidParamsError(
                "requestState", "requestState was not issued for these arguments"
            )
        if self.clock() - issued > self.max_age:
            raise McpInvalidParamsError("requestState", "requestState has expired")
        pending = body.get("p")
        answers = body.get("r")
        data = body.get("d")
        if not (
            isinstance(pending, list)
            and all(isinstance(k, str) for k in pending)
            and isinstance(answers, dict)
            and isinstance(data, dict)
        ):
            raise McpInvalidParamsError("requestState", "malformed requestState token")
        return MrtrState(pending=tuple(pending), answers=answers, data=data)


@functools.lru_cache(maxsize=1)
def default_codec() -> MrtrStateCodec:
    """The process-wide codec used when none is configured (built once)."""
    return MrtrStateCodec.from_env()


@dataclass(frozen=True, slots=True)
class MrtrCall:
    """Per-call MRTR plumbing carried by :class:`McpToolContext` (never user-visible)."""

    #: True for a ``2026-07-28`` request: ask by returning ``input_required``.
    modern: bool = False
    #: The JSON-RPC method this state belongs to (``tools/call`` by default).  It is
    #: bound into the token, so a ``tools/call`` token is refused by ``prompts/get``.
    method: str = "tools/call"
    answers: dict[str, Any] = field(default_factory=dict)
    data: dict[str, Any] = field(default_factory=dict)
    digest: str = ""
    codec: MrtrStateCodec | None = None


def read_input_responses(raw: Any) -> dict[str, Any]:
    """Validate the ``inputResponses`` request field (``-32602`` when malformed)."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise McpInvalidParamsError("inputResponses", "inputResponses must be an object")
    for key, value in raw.items():
        if not isinstance(value, dict):
            raise McpInvalidParamsError(
                "inputResponses", f"inputResponses[{key!r}] must be an object"
            )
    return raw


def merge_answers(state: MrtrState, responses: Mapping[str, Any]) -> dict[str, Any]:
    """Previous answers plus the responses to the keys that were pending.

    Responses to keys that were not requested are ignored (the spec says to ignore
    what is not recognised), so a client cannot pre-answer a question the tool has
    not asked yet.
    """
    merged = dict(state.answers)
    for key in state.pending:
        if key in responses:
            merged[key] = responses[key]
    return merged


def build_input_required_result(
    pending: McpInputRequired,
    *,
    call: MrtrCall,
    tool: str,
) -> dict[str, Any]:
    """Render the ``resultType: "input_required"`` result.

    The one place that knows the result's field names.  ``content``/``isError`` are
    deliberately absent: an ``InputRequiredResult`` is not a ``CallToolResult``.
    """
    codec = call.codec or default_codec()
    data = {**call.data, **pending.data}
    requests = pending.requests
    state = codec.encode(
        tool=tool,
        digest=call.digest,
        pending=[r.key for r in requests],
        answers=call.answers,
        data=data,
        method=call.method,
    )
    return {
        "resultType": RESULT_TYPE_INPUT_REQUIRED,
        "inputRequests": {r.key: r.to_wire() for r in requests},
        "requestState": state,
    }
