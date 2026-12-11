"""Projection, truncation, digest and mode resolution."""

from __future__ import annotations

import json

import pytest

from lauren_mcp.server._presentation import (
    PRESENTATION_SUMMARY_CHARS,
    PresentationHint,
    PresentationPolicy,
    clamp_result,
    derive_summary,
    project_entry,
    resolve_mode,
    toolset_digest,
)


def _entry(**over):
    base = {
        "name": "search",
        "description": "Search documents by text. Second sentence is filler.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "q": {"type": "string", "description": "the query text"},
                "limit": {"type": "integer", "default": 10},
            },
            "required": ["q"],
        },
        "outputSchema": {"type": "object"},
        "tags": ["search"],
        "annotations": {"readOnlyHint": True},
    }
    base.update(over)
    return base


def test_summary_is_the_first_sentence() -> None:
    assert derive_summary("Search docs. More.") == "Search docs."


def test_summary_is_cut_at_a_word_boundary() -> None:
    text = "word " * 100
    out = derive_summary(text)
    assert len(out) <= PRESENTATION_SUMMARY_CHARS + 1
    assert out.endswith("…")
    assert not out[:-1].endswith(" ")


def test_summary_of_none_is_empty() -> None:
    assert derive_summary(None) == ""


def test_compact_drops_prose_but_keeps_validation() -> None:
    out = project_entry(_entry(), PresentationHint(), PresentationPolicy(), mode="compact")
    assert out["description"] == "Search documents by text."
    assert "outputSchema" not in out
    props = out["inputSchema"]["properties"]
    assert "description" not in props["q"]
    assert props["q"]["type"] == "string"
    assert props["limit"]["default"] == 10
    assert out["inputSchema"]["required"] == ["q"]
    assert out["tags"] == ["search"]
    assert out["annotations"] == {"readOnlyHint": True}


def test_full_mode_keeps_everything_and_records_mode() -> None:
    out = project_entry(_entry(), PresentationHint(), PresentationPolicy(), mode="full")
    assert "outputSchema" in out
    assert out["inputSchema"]["properties"]["q"]["description"] == "the query text"
    assert out["_meta"]["lauren-mcp/presentation"]["mode"] == "full"


def test_verbatim_is_absolute() -> None:
    policy = PresentationPolicy(mode="compact")
    hint = PresentationHint(summary="ignored", verbatim=True)
    out = project_entry(_entry(), hint, policy, mode="compact")
    assert out["description"] == _entry()["description"]
    assert "outputSchema" in out


def test_long_description_is_truncated_with_a_marker() -> None:
    entry = _entry(description="x " * 5000)
    out = project_entry(
        entry, PresentationHint(), PresentationPolicy(description_max_tokens=50), mode="full"
    )
    assert len(out["description"]) < len(entry["description"])
    assert out["description"].endswith("…")


def test_per_tool_max_tokens_overrides_the_policy() -> None:
    entry = _entry(description="y " * 5000)
    out = project_entry(
        entry, PresentationHint(max_tokens=20), PresentationPolicy(description_max_tokens=500)
    )
    assert len(out["description"]) < 200


def test_compact_budget_twenty_tools_under_24kb() -> None:
    tools = [_entry(name=f"tool_{i}", description="d" * 200, tags=["t"]) for i in range(20)]
    policy = PresentationPolicy(mode="compact")
    out = [project_entry(t, PresentationHint(), policy, mode="compact") for t in tools]
    assert len(json.dumps(out)) < 24 * 1024


def test_digest_tracks_the_projected_bytes() -> None:
    entry = _entry()
    full = [project_entry(entry, PresentationHint(), PresentationPolicy(), mode="full")]
    compact = [project_entry(entry, PresentationHint(), PresentationPolicy(), mode="compact")]
    assert toolset_digest(full) == toolset_digest(full)
    assert toolset_digest(full) != toolset_digest(compact)


def test_digest_changes_with_the_policy() -> None:
    entry = [_entry()]
    a = toolset_digest(entry, policy=PresentationPolicy(description_max_tokens=100))
    b = toolset_digest(entry, policy=PresentationPolicy(description_max_tokens=200))
    assert a != b


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"request_hint": "compact"}, "compact"),
        ({"request_hint": "full"}, "full"),
        ({"host_defers": True}, "compact"),
        ({"host_defers": False}, "full"),
        ({"policy": PresentationPolicy(mode="compact")}, "compact"),
        ({}, "full"),
    ],
)
def test_mode_resolution_order(kwargs, expected) -> None:
    assert resolve_mode(**kwargs) == expected


def test_request_hint_beats_everything() -> None:
    assert (
        resolve_mode(
            request_hint="full",
            host_defers=True,
            policy=PresentationPolicy(mode="compact"),
        )
        == "full"
    )


def test_env_override(monkeypatch) -> None:
    monkeypatch.setenv("LAUREN_MCP_PRESENTATION", "compact")
    assert resolve_mode() == "compact"
    monkeypatch.setenv("LAUREN_MCP_PRESENTATION", "full")
    assert resolve_mode() == "full"


def test_policy_defaults_are_documented() -> None:
    p = PresentationPolicy()
    assert p.mode == "full"
    assert p.description_max_tokens == 800
    assert p.output_max_tokens == 20_000
    assert p.chars_per_token == 3.6


def test_bad_policy_values_are_refused() -> None:
    with pytest.raises(ValueError):
        PresentationPolicy(mode="nope")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        PresentationPolicy(description_max_tokens=0)


class TestClampResult:
    def test_small_result_is_untouched(self) -> None:
        result = {"content": [{"type": "text", "text": "hi"}]}
        assert clamp_result(result, PresentationHint(), PresentationPolicy()) == result

    def test_verbatim_is_untouched(self) -> None:
        big = {"content": [{"type": "text", "text": "x" * 10_000}]}
        out = clamp_result(
            big, PresentationHint(verbatim=True), PresentationPolicy(output_max_tokens=10)
        )
        assert out is big

    def test_large_text_is_cut_with_a_marker_and_meta(self) -> None:
        big = {"content": [{"type": "text", "text": "x" * 200_000}]}
        out = clamp_result(big, PresentationHint(), PresentationPolicy(output_max_tokens=1000))
        assert out["content"][-1]["type"] == "text"
        assert "output truncated" in out["content"][-1]["text"]
        assert "sha256:" in out["content"][-1]["text"]
        record = out["_meta"]["lauren-mcp/truncated"]
        assert record["shownBytes"] < record["totalBytes"]

    def test_binary_block_is_never_cut(self) -> None:
        blob = "A" * 100_000
        result = {
            "content": [
                {"type": "text", "text": "y" * 100_000},
                {"type": "image", "data": blob, "mimeType": "image/png"},
            ]
        }
        out = clamp_result(result, PresentationHint(), PresentationPolicy(output_max_tokens=500))
        assert {"type": "image", "data": blob, "mimeType": "image/png"} in out["content"]

    def test_structured_content_is_flagged_when_cut(self) -> None:
        result = {
            "content": [{"type": "text", "text": "z" * 100_000}],
            "structuredContent": {"rows": ["r" * 1000] * 500},
        }
        out = clamp_result(result, PresentationHint(), PresentationPolicy(output_max_tokens=500))
        assert out["structuredContent"] == {"_truncated": True}
