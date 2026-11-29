"""Static properties of scenarios.toml."""

from __future__ import annotations

import re
from collections import Counter

from lauren_mcp._mcp_version import LEGACY_REVISIONS
from lauren_mcp.conformance.scenarios import (
    ERAS,
    KINDS,
    PINS,
    SCENARIOS_FILE,
    TARGETS,
    TRANSPORTS,
    load_scenarios,
)

_META, _SCENARIOS = load_scenarios()


def test_ids_unique() -> None:
    assert max(Counter(s.id for s in _SCENARIOS).values()) == 1


def test_all_versions_pinned() -> None:
    mentioned = set(re.findall(r"20\d\d-\d\d-\d\d", SCENARIOS_FILE.read_text()))
    assert mentioned >= LEGACY_REVISIONS


def test_taxonomy() -> None:
    for s in _SCENARIOS:
        assert s.era in ERAS and s.pins in PINS and s.transport in TRANSPORTS and s.kind in KINDS
        assert s.target in TARGETS
        assert s.target == "default" or s.transport == "streamable"
        assert s.id.startswith(f"{s.era}/")


def test_current_pins_are_explained() -> None:
    text = SCENARIOS_FILE.read_text()
    for s in _SCENARIOS:
        if s.pins == "current":
            block = text.split(f'id = "{s.id}"', 1)[1].split("[[scenario]]", 1)[0]
            assert "#" in block or s.note, (
                f"{s.id} pins current behaviour without a comment or note"
            )


def test_legacy_minimum() -> None:
    assert sum(s.era == "legacy" for s in _SCENARIOS) >= 8


def test_suite_version_pinned_exactly() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", _META["suite_version"])
