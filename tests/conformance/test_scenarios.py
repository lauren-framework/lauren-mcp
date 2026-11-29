"""Run every repo-local scenario; a scenario may be ``pass`` or ``debt``, never worse."""

from __future__ import annotations

import pytest

from lauren_mcp.conformance.scenarios import load_scenarios, run_scenario

_SCENARIOS = load_scenarios()[1]


@pytest.mark.parametrize("scenario", _SCENARIOS, ids=[s.id for s in _SCENARIOS])
def test_scenario(scenario, http_url, request) -> None:  # type: ignore[no-untyped-def]
    # The stateless fixture is started only when a scenario targets it.
    stateless_url = (
        request.getfixturevalue("stateless_url") if scenario.target == "stateless" else None
    )
    status, detail = run_scenario(scenario, http_url=http_url, stateless_url=stateless_url)
    assert status in ("pass", "debt"), f"{scenario.id}: {status} ({detail})"
