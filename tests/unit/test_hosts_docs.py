"""The host docs page stays in step with the registry."""

from __future__ import annotations

import pathlib

from lauren_mcp._hosts import matrix


def test_every_profile_appears_in_the_guide() -> None:
    page = pathlib.Path(__file__).resolve().parents[2] / "docs" / "guides" / "host-compatibility.md"
    text = page.read_text(encoding="utf-8")
    for profile in matrix():
        assert profile.id in text, profile.id


def test_the_guide_names_jetbrains_and_why_it_has_no_profile() -> None:
    page = pathlib.Path(__file__).resolve().parents[2] / "docs" / "guides" / "host-compatibility.md"
    text = page.read_text(encoding="utf-8")
    assert "jetbrains" in text
    assert "provisional" in text.lower() or "not documented" in text.lower()
