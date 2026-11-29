"""``2026-07-28`` result envelope: ``resultType``, ``ttlMs`` and ``cacheScope``.

Shaping happens once, in :meth:`McpDispatcher.dispatch`, keyed on the request's
already-resolved :class:`~lauren_mcp._era.ProtocolEra`.  Legacy peers get the
handler's object back untouched, so their bytes are exactly what they were.

Seam for MRTR (``input_required``): a handler that already set ``resultType``
keeps it, and cache fields are only added to a ``"complete"`` result (a deferred
result is not a cacheable list).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from lauren_mcp._era import ProtocolEra

#: Value of ``resultType`` on a finished result.
RESULT_TYPE_COMPLETE: Final = "complete"

#: List methods whose results are cacheable (``ttlMs`` + ``cacheScope``).
LIST_METHODS: Final = (
    "tools/list",
    "resources/list",
    "resources/templates/list",
    "prompts/list",
)

CacheScope = Literal["private", "public"]
_SCOPES: Final = ("private", "public")


@dataclass(frozen=True, slots=True)
class CachePolicy:
    """Advertised freshness for list results.

    ``ttl_ms=0`` (the default) means "do not cache".  ``scope="public"`` says a
    shared intermediary may reuse the list; ``"private"`` says it may not.  The
    server advertises the policy; it does not enforce it.
    """

    ttl_ms: int = 0
    scope: CacheScope = "private"

    def __post_init__(self) -> None:
        if isinstance(self.ttl_ms, bool) or not isinstance(self.ttl_ms, int) or self.ttl_ms < 0:
            raise ValueError(f"CachePolicy.ttl_ms must be an int >= 0, got {self.ttl_ms!r}")
        if self.scope not in _SCOPES:
            raise ValueError(f"CachePolicy.scope must be one of {_SCOPES}, got {self.scope!r}")

    def as_result_fields(self) -> dict[str, Any]:
        return {"ttlMs": self.ttl_ms, "cacheScope": self.scope}


@dataclass(frozen=True, slots=True)
class EnvelopePolicy:
    """Per-method cache policies for list results."""

    lists: Mapping[str, CachePolicy] = field(default_factory=dict)

    def policy_for(self, method: str) -> CachePolicy | None:
        return self.lists.get(method)

    @classmethod
    def from_declared(
        cls, declared: CachePolicy | Mapping[str, CachePolicy] | None
    ) -> EnvelopePolicy:
        """Build the policy from ``@mcp_server(cache=...)``.

        A single :class:`CachePolicy` applies to every list method; a mapping
        names methods individually (unnamed list methods get ``CachePolicy()``).
        """
        if declared is None:
            declared = CachePolicy()
        if isinstance(declared, CachePolicy):
            return cls(lists=dict.fromkeys(LIST_METHODS, declared))
        lists = dict.fromkeys(LIST_METHODS, CachePolicy())
        lists.update(declared)
        return cls(lists=lists)


def validate_declared_cache(declared: object) -> None:
    """Raise ``TypeError``/``ValueError`` for a malformed ``cache=`` argument."""
    if declared is None or isinstance(declared, CachePolicy):
        return
    if isinstance(declared, Mapping):
        for method, policy in declared.items():
            if method not in LIST_METHODS:
                raise ValueError(
                    f"cache: {method!r} is not a list method; use one of {LIST_METHODS}"
                )
            if not isinstance(policy, CachePolicy):
                raise TypeError(f"cache[{method!r}] must be a CachePolicy, got {type(policy)!r}")
        return
    raise TypeError(
        f"cache must be a CachePolicy or a mapping of method to CachePolicy: {declared!r}"
    )


def stamp_result(result: Any, era: ProtocolEra, cache: CachePolicy | None = None) -> Any:
    """Return *result* shaped for a peer of *era*.

    Legacy peers, and anything that is not a JSON object, get *result* itself
    (same object).  Modern peers get a shallow copy carrying ``resultType`` and,
    when *cache* is given and the result is ``"complete"``, ``ttlMs`` and
    ``cacheScope``.  The handler's dict is never mutated: handlers may return
    a snapshot they keep a reference to.
    """
    if era is not ProtocolEra.MODERN or not isinstance(result, dict):
        return result
    out = dict(result)
    out.setdefault("resultType", RESULT_TYPE_COMPLETE)
    if cache is not None and out["resultType"] == RESULT_TYPE_COMPLETE:
        for key, value in cache.as_result_fields().items():
            out.setdefault(key, value)
    return out
