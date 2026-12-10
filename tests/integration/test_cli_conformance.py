"""``lmcp conformance`` wiring, exit codes and gate."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("typer")

from typer.testing import CliRunner  # noqa: E402

from lauren_mcp.cli import app  # noqa: E402
from lauren_mcp.conformance import run_cli  # noqa: E402
from lauren_mcp.conformance.scenarios import load_scenarios  # noqa: E402

runner = CliRunner()


def test_list() -> None:
    result = runner.invoke(app, ["conformance", "--list", "--era", "all"])
    assert result.exit_code == 0
    for s in load_scenarios()[1]:
        assert s.id in result.output


def test_era_filter() -> None:
    result = runner.invoke(app, ["conformance", "--era", "modern", "--list"])
    assert result.exit_code == 0
    assert "modern/discover-stdio" in result.output
    assert "legacy/" not in result.output


def test_official_without_opt_in_exits_2(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LMCP_NETWORK_TESTS", raising=False)
    result = runner.invoke(app, ["conformance", "--official"])
    assert result.exit_code == 2
    assert "LMCP_NETWORK_TESTS=1" in result.output


def test_unknown_scenario_exits_2() -> None:
    assert runner.invoke(app, ["conformance", "--scenario", "nope"]).exit_code == 2


def _stdio_run(tmp_path: Path, baseline: dict) -> int:  # type: ignore[type-arg]
    bp = tmp_path / "baseline.json"
    bp.write_text(json.dumps(baseline))
    return run_cli(
        scenarios=["legacy/initialize-echo-2025-11-25"],
        transport="stdio",
        era="legacy",
        official=False,
        update_baseline=False,
        list_only=False,
        report_path=tmp_path / "report.json",
        baseline_path=bp,
    )


def test_stdio_gate_passes(tmp_path: Path) -> None:
    ok = {"scenarios": {"legacy/initialize-echo-2025-11-25": "pass"}}
    assert _stdio_run(tmp_path, ok) == 0
    report = json.loads((tmp_path / "report.json").read_text())
    assert report["scenarios"] == {"legacy/initialize-echo-2025-11-25": "pass"}


def test_gate_fails_on_pass_to_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        "lauren_mcp.conformance.runner.run_scenario",
        lambda sc, http_url, stateless_url=None: ("fail", "forced"),
    )
    ok = {"scenarios": {"legacy/initialize-echo-2025-11-25": "pass"}}
    assert _stdio_run(tmp_path, ok) == 1
    assert "::error::conformance baseline:" in capsys.readouterr().out


def test_unreadable_baseline_exits_2(tmp_path: Path) -> None:
    code = run_cli(
        scenarios=["legacy/initialize-echo-2025-11-25"],
        transport="stdio",
        era="legacy",
        official=False,
        update_baseline=False,
        list_only=False,
        report_path=tmp_path / "report.json",
        baseline_path=tmp_path / "missing.json",
    )
    assert code == 2
