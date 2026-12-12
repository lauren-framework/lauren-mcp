"""The host registry: ten evidenced profiles, and subtraction-only capabilities."""

from __future__ import annotations

import pytest

from lauren_mcp import _hosts
from lauren_mcp._hosts import HOST_PROFILES, capabilities_for, get, ids, matrix


def test_ten_profiles_and_no_jetbrains() -> None:
    assert len(HOST_PROFILES) == 10
    assert "jetbrains" not in HOST_PROFILES
    assert "jetbrains" not in " ".join(ids())


def test_every_profile_carries_evidence_and_a_known_format() -> None:
    for profile in matrix():
        assert profile.evidence, profile.id
        assert all(e.startswith("E-") for e in profile.evidence), profile.id
        assert profile.config_format in {"json", "yaml", "sheet"}


def test_matrix_is_sorted_and_complete() -> None:
    assert ids() == tuple(sorted(HOST_PROFILES))
    assert [p.id for p in matrix()] == list(ids())


def test_unknown_profile_raises_rather_than_guessing() -> None:
    with pytest.raises(KeyError, match="unknown host profile"):
        get("nope")


def test_no_profile_changes_nothing() -> None:
    assert capabilities_for(None) == (True, True, True)


def test_a_profile_can_only_subtract() -> None:
    assert capabilities_for("devin") == (False, False, False)
    assert capabilities_for("zed") == (True, True, False)
    assert capabilities_for("claude-code") == (True, True, True)


def test_profiles_are_frozen() -> None:
    profile = get("claude-code")
    with pytest.raises(Exception):
        profile.resources = False  # type: ignore[misc]


def test_module_has_no_jetbrains_string() -> None:
    import pathlib

    src = pathlib.Path(_hosts.__file__).read_text(encoding="utf-8").lower()
    assert "jetbrains" not in src
