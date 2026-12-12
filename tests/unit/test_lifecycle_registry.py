"""The lifecycle registry: shape, decisions, and the once-per-process warning."""

from __future__ import annotations

import importlib
import warnings

import pytest

from lauren_mcp import lifecycle
from lauren_mcp.lifecycle import (
    EarliestRemoval,
    FEATURES,
    LifecycleStatus,
    McpFeatureLifecycleWarning,
    deprecated_features,
    warn_feature,
)

_EARLIEST = "2027-07-28"


@pytest.fixture(autouse=True)
def _fresh_warnings(monkeypatch: pytest.MonkeyPatch) -> None:
    lifecycle._reset_warnings_for_tests()
    monkeypatch.delenv("LAUREN_MCP_LIFECYCLE_WARNINGS", raising=False)


def test_registry_has_six_deprecated_and_five_active() -> None:
    assert len(FEATURES) == 11
    deprecated = deprecated_features()
    assert len(deprecated) == 6
    assert sum(1 for f in FEATURES.values() if f.status is LifecycleStatus.ACTIVE) == 5


def test_no_feature_is_scheduled_for_removal_and_each_names_a_replacement() -> None:
    for record in deprecated_features():
        assert record.removed_in is None, record.key
        assert record.replacement, record.key
        assert record.deprecated_in == "2026-07-28", record.key


def test_earliest_removal_is_the_deprecation_plus_the_window() -> None:
    assert EarliestRemoval == _EARLIEST
    assert lifecycle.MIN_WINDOW_MONTHS == 12


def test_active_records_cannot_claim_a_deprecation() -> None:
    for record in FEATURES.values():
        if record.status is LifecycleStatus.DEPRECATED:
            continue
        assert record.deprecated_in is None
        assert record.removed_in is None


def test_unknown_and_active_keys_never_warn() -> None:
    assert warn_feature("does-not-exist") is False
    assert warn_feature("tools") is False


def test_warn_once_per_process_per_feature() -> None:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert warn_feature("sampling") is True
        assert warn_feature("sampling") is False
        assert warn_feature("sampling") is False
    relevant = [w for w in caught if issubclass(w.category, McpFeatureLifecycleWarning)]
    assert len(relevant) == 1
    assert "MRTR" in str(relevant[0].message)


def test_warning_is_a_user_warning_not_a_deprecation_warning() -> None:
    assert issubclass(McpFeatureLifecycleWarning, UserWarning)
    assert not issubclass(McpFeatureLifecycleWarning, DeprecationWarning)


def test_suppressed_by_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LAUREN_MCP_LIFECYCLE_WARNINGS", "0")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert warn_feature("elicitation") is False
    assert not [w for w in caught if issubclass(w.category, McpFeatureLifecycleWarning)]


def test_standard_warning_filters_are_honoured() -> None:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("ignore", McpFeatureLifecycleWarning)
        warn_feature("roots")
    assert not [w for w in caught if issubclass(w.category, McpFeatureLifecycleWarning)]


def test_checked_in_table_matches_registry() -> None:
    """The generated page must equal what render() produces right now."""
    import pathlib
    import sys

    root = pathlib.Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "scripts"))
    generate = importlib.import_module("generate_deprecation_table")
    page = (root / "docs" / "reference" / "deprecation-lifecycle.md").read_text(encoding="utf-8")
    assert generate.render() in page
