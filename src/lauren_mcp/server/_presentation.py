"""Budget-aware presentation of the tool catalogue.

A host that defers tool definitions keeps only names and short summaries in context
and searches the rest; a host that loads everything needs the full record. The same
server serves both from the data its decorators already carry.

Presentation is a *projection*, never a second authoring surface: `@mcp_tool` gains
`summarise=`, `max_tokens=` and `verbatim=`, and everything else is derived from
`description`, `tags` and `annotations`. Nothing here removes a capability or fails a
request; a budget that is exceeded is cut visibly, with a marker, and reported in
`_meta`.

No tokenizer: the estimator is one line of arithmetic whose only contract is
monotonicity, and an application that owns a real tokenizer injects it.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

__all__ = [
    "BUDGET_SAFETY",
    "PRESENTATION_SUMMARY_CHARS",
    "PresentationHint",
    "PresentationPolicy",
    "chars_over_four",
    "clamp_result",
    "derive_summary",
    "project_entry",
    "resolve_mode",
    "toolset_digest",
]

#: Safety factor applied to every declared budget: decide against 85 % of the cap so
#: a host's own wrapper and our marker still fit.
BUDGET_SAFETY = 0.85
#: Longest derived summary, in characters, cut at a word boundary.
PRESENTATION_SUMMARY_CHARS = 120
#: Conservative default ratio. `chars/4` under-counts prose; 3.6 does not.
DEFAULT_CHARS_PER_TOKEN = 3.6
#: Environment override for the default mode.
_MODE_ENV = "LAUREN_MCP_PRESENTATION"

Mode = Literal["full", "compact"]


@dataclass(frozen=True, slots=True)
class PresentationHint:
    """Per-tool presentation, declared on ``@mcp_tool``.

    ``summary`` is what a deferring host sees instead of the description.
    ``max_tokens`` caps this tool's description prose. ``verbatim`` is absolute: it
    beats summarising, capping and compact mode.
    """

    summary: str | None = None
    max_tokens: int | None = None
    verbatim: bool = False
    always_load: bool = False


def chars_over_four(text: str, chars_per_token: float = DEFAULT_CHARS_PER_TOKEN) -> int:
    """Estimate tokens as ``ceil(len(text) / chars_per_token)``.

    Monotone: a longer string never estimates cheaper. Roughly +0-15 % conservative
    on prose and over-counting on identifiers, base64 and digit runs; callers must
    present it as an estimate, never a fact.
    """
    if chars_per_token <= 0:
        raise ValueError("chars_per_token must be positive")
    return math.ceil(len(text) / chars_per_token)


@dataclass(frozen=True, slots=True)
class PresentationPolicy:
    """One server-level budget, applied at serialisation time.

    Every field is defaulted, so ``PresentationPolicy()`` is a valid policy that
    behaves like the pre-policy server for small catalogues.
    """

    mode: Mode = "full"
    description_max_tokens: int = 800
    instructions_max_tokens: int = 900
    output_max_tokens: int = 20_000
    drop_parameter_descriptions: bool = True
    estimator: Callable[[str], int] = field(default=chars_over_four, compare=False, repr=False)
    chars_per_token: float = DEFAULT_CHARS_PER_TOKEN

    def __post_init__(self) -> None:
        if self.mode not in ("full", "compact"):
            raise ValueError(f"mode must be 'full' or 'compact', got {self.mode!r}")
        for name in (
            "description_max_tokens",
            "instructions_max_tokens",
            "output_max_tokens",
        ):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")

    def describe(self) -> str:
        """A stable one-line description, used inside the digest input."""
        return (
            f"mode={self.mode};description_max_tokens={self.description_max_tokens};"
            f"drop_parameter_descriptions={str(self.drop_parameter_descriptions).lower()}"
        )


def derive_summary(description: str | None, limit: int = PRESENTATION_SUMMARY_CHARS) -> str:
    """First sentence of *description*, cut at a word boundary to *limit*."""
    text = (description or "").strip()
    if not text:
        return ""
    for stop in (". ", "! ", "? "):
        index = text.find(stop)
        if index != -1:
            text = text[: index + 1]
            break
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",;:") + "…"


def resolve_mode(
    *,
    request_hint: Any = None,
    policy: PresentationPolicy | None = None,
    host_defers: bool | None = None,
) -> Mode:
    """Pick the mode: request hint > host profile > policy default > env override."""
    if isinstance(request_hint, str) and request_hint in ("full", "compact"):
        return request_hint  # type: ignore[return-value]
    if host_defers is not None:
        return "compact" if host_defers else "full"
    if policy is not None:
        return policy.mode
    env = os.environ.get(_MODE_ENV, "").strip().lower()
    return "compact" if env == "compact" else "full"  # type: ignore[return-value]


def _truncate(text: str, max_tokens: int, estimator: Callable[[str], int]) -> str:
    """Cut *text* to fit the budget, at a word boundary, with an ellipsis."""
    if estimator(text) <= max_tokens * BUDGET_SAFETY:
        return text
    # Binary search the largest prefix that fits; the estimator is monotone.
    low, high = 0, len(text)
    while low < high:
        mid = (low + high + 1) // 2
        if estimator(text[:mid]) <= max_tokens * BUDGET_SAFETY:
            low = mid
        else:
            high = mid - 1
    cut = text[:low]
    space = cut.rfind(" ")
    if space > 0:
        cut = cut[:space]
    return cut.rstrip(",;:") + "…"


def project_entry(
    entry: Mapping[str, Any],
    hint: PresentationHint,
    policy: PresentationPolicy,
    *,
    mode: Mode | None = None,
) -> dict[str, Any]:
    """Project one ``tools/list`` entry for *mode* under *policy*.

    The compact record is the same shape minus prose: every removed key is one a
    client must already tolerate as absent, so no client can fail on it.
    ``verbatim`` short-circuits all rewriting.
    """
    chosen = mode or policy.mode
    out = dict(entry)
    if hint.verbatim:
        return out

    if chosen == "compact":
        out["description"] = hint.summary or derive_summary(entry.get("description"))
        out.pop("outputSchema", None)
        if policy.drop_parameter_descriptions:
            schema = out.get("inputSchema")
            if isinstance(schema, Mapping):
                out["inputSchema"] = _strip_parameter_descriptions(schema)
    else:
        description = entry.get("description")
        cap = hint.max_tokens or policy.description_max_tokens
        if isinstance(description, str) and description:
            out["description"] = _truncate(description, cap, policy.estimator)

    # The per-tool record only carries something a client needs to know: a budget was
    # applied, or the author asked for verbatim/always-load. The mode is reported once
    # on the list result, so repeating it per tool would add bytes to save bytes.
    record: dict[str, Any] = {}
    if hint.verbatim:
        record["verbatim"] = True
    if hint.always_load:
        record["alwaysLoad"] = True
    if record:
        meta = dict(out.get("_meta") or {})
        meta["lauren-mcp/presentation"] = record
        out["_meta"] = meta
    return out


def _strip_parameter_descriptions(schema: Mapping[str, Any]) -> dict[str, Any]:
    """Drop ``description`` from every property, recursively; keep validation keys."""
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if key == "properties" and isinstance(value, Mapping):
            out[key] = {
                name: _strip_parameter_descriptions(prop) if isinstance(prop, Mapping) else prop
                for name, prop in value.items()
            }
        elif key in ("items", "additionalProperties") and isinstance(value, Mapping):
            out[key] = _strip_parameter_descriptions(value)
        elif key == "description":
            continue
        else:
            out[key] = value
    return out


def toolset_digest(
    entries: list[dict[str, Any]], *, policy: PresentationPolicy | None = None
) -> str:
    """``sha256:…`` over the *post-presentation* bytes, so the digest tracks what ships.

    A policy change is part of the input, so redeploying with a different budget
    invalidates a cached set while a no-op redeploy does not.
    """
    payload = json.dumps(
        {"tools": entries, "policy": policy.describe() if policy else None},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def clamp_result(
    result: dict[str, Any],
    hint: PresentationHint,
    policy: PresentationPolicy,
) -> dict[str, Any]:
    """Bound a ``tools/call`` result, marking anything cut. Never cuts binary blocks."""
    if hint.verbatim:
        return result
    serialised = json.dumps(result, sort_keys=True, separators=(",", ":"), default=str)
    if policy.estimator(serialised) <= policy.output_max_tokens * BUDGET_SAFETY:
        return result

    content = result.get("content")
    if not isinstance(content, list):
        return result
    text_blocks = [b for b in content if isinstance(b, Mapping) and b.get("type") == "text"]
    if not text_blocks:
        return result  # binary/UI only: cutting base64 is corruption, not truncation

    budget_chars = int(policy.output_max_tokens * BUDGET_SAFETY * policy.chars_per_token)
    kept: list[Any] = []
    used = 0
    total_chars = sum(len(str(b.get("text", ""))) for b in text_blocks)
    for block in content:
        if not (isinstance(block, Mapping) and block.get("type") == "text"):
            kept.append(block)
            continue
        text = str(block.get("text", ""))
        room = max(0, budget_chars - used)
        if len(text) <= room:
            kept.append(block)
            used += len(text)
        else:
            kept.append({"type": "text", "text": text[:room]})
            used += room

    total_bytes = len(serialised.encode())
    shown_bytes = len(json.dumps(kept, sort_keys=True, separators=(",", ":"), default=str).encode())
    digest = hashlib.sha256(serialised.encode()).hexdigest()
    percent = round(100 * shown_bytes / total_bytes) if total_bytes else 0
    kept.append(
        {
            "type": "text",
            "text": (
                f"[lauren-mcp: output truncated - {shown_bytes:,} of {total_bytes:,} "
                f"bytes shown ({percent}%). Raise with @mcp_tool(max_tokens=...) or "
                f"LAUREN_MCP_MAX_OUTPUT_TOKENS. Full-payload digest sha256:{digest}; "
                "send _meta.lauren-mcp/full=true to receive it whole.]"
            ),
        }
    )
    out = dict(result)
    out["content"] = kept
    meta = dict(out.get("_meta") or {})
    meta["lauren-mcp/truncated"] = {
        "shownBytes": shown_bytes,
        "totalBytes": total_bytes,
        "estTokens": policy.estimator(json.dumps(kept, default=str)),
        "totalTokenEstimate": policy.estimator(serialised),
        "textCharsTotal": total_chars,
    }
    out["_meta"] = meta
    if (
        "structuredContent" in out
        and policy.estimator(json.dumps(out["structuredContent"], default=str))
        > policy.output_max_tokens * BUDGET_SAFETY
    ):
        out["structuredContent"] = {"_truncated": True}
    return out
