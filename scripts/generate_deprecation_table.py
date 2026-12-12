"""Render docs/reference/deprecation-lifecycle.md from lauren_mcp.lifecycle.

Only the block between the two markers is script-owned; the rest of the page is
hand-written. ``--check`` exits non-zero when the committed block is stale, which is
what makes doc drift a red test instead of a review comment.
"""

from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lauren_mcp.lifecycle import (  # noqa: E402
    DEPRECATION_REVISION,
    FEATURES,
    MIN_WINDOW_MONTHS,
    EarliestRemoval,
)

BEGIN = "<!-- BEGIN GENERATED: lifecycle -->"
END = "<!-- END GENERATED: lifecycle -->"
OUT = ROOT / "docs" / "reference" / "deprecation-lifecycle.md"
HEADER = (
    "| Feature | Status | Deprecated in | Removed in | Replacement | Evidence |\n"
    "|---|---|---|---|---|---|"
)


def preamble() -> str:
    return (
        f"Features deprecated by MCP `{DEPRECATION_REVISION}` keep working for at "
        f"least {MIN_WINDOW_MONTHS} months; the earliest any may be removed is "
        f"`{EarliestRemoval}`, and none is scheduled."
    )


def render() -> str:
    rows = [
        f"| `{r.key}` | {r.status.value} | {r.deprecated_in or '—'} "
        f"| {r.removed_in or 'not scheduled'} | {r.replacement or '—'} "
        f"| {', '.join(r.see) or '—'} |"
        for r in sorted(FEATURES.values(), key=lambda r: r.key)
    ]
    return "\n".join([BEGIN, preamble(), "", HEADER, *rows, END])


def main(argv: list[str]) -> int:
    body = render()
    if "--check" in argv:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        return 0 if body in current else 1
    if OUT.exists():
        text = OUT.read_text(encoding="utf-8")
        if BEGIN in text and END in text:
            head = text[: text.index(BEGIN)]
            tail = text[text.index(END) + len(END) :]
            OUT.write_text(head + body + tail, encoding="utf-8")
        else:
            OUT.write_text(text.rstrip() + "\n\n" + body + "\n", encoding="utf-8")
    else:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(
            "# Feature lifecycle\n\n"
            "Every MCP feature lauren-mcp implements, its lifecycle state, and what\n"
            "replaces it. This page is generated from `lauren_mcp.lifecycle`; the block\n"
            "below is checked in and refreshed by `scripts/generate_deprecation_table.py`.\n\n"
            + body
            + "\n",
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
