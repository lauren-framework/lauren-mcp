"""``lmcp conformance``: run local scenarios (and optionally the official suite).

Exit codes: 0 gate passed, 1 gate failed, 2 environment problem (missing Node or
opt-in for ``--official``, unreadable baseline, not a source checkout).
"""

from __future__ import annotations

import contextlib
import datetime
import json
import os
from pathlib import Path
from typing import Any

from lauren_mcp.conformance.baseline import diff_baseline, summarise
from lauren_mcp.conformance.scenarios import (
    ROOT,
    SCENARIOS_FILE,
    ensure_importable,
    load_scenarios,
    run_scenario,
)

CONF_DIR = ROOT / "tests" / "conformance"
BASELINE = CONF_DIR / "baseline.json"
REPORT = CONF_DIR / "report.json"
NETWORK_ENV = "LMCP_NETWORK_TESTS"
_FLAG = {"pass": "PASS", "debt": "DEBT", "fail": "FAIL", "error": "ERR "}


def _say(msg: str) -> None:
    print(msg, flush=True)


def run_cli(
    *,
    scenarios: list[str],
    transport: str,
    era: str,
    official: bool,
    update_baseline: bool,
    list_only: bool,
    report_path: Path = REPORT,
    baseline_path: Path = BASELINE,
) -> int:
    if not SCENARIOS_FILE.exists():
        _say(f"error: {SCENARIOS_FILE} not found; `lmcp conformance` needs a source checkout.")
        return 2
    ensure_importable()
    _meta, all_scenarios = load_scenarios()
    selected = [
        s
        for s in all_scenarios
        if (not scenarios or s.id in scenarios)
        and transport in ("all", s.transport)
        and era in ("all", s.era)
    ]
    unknown = set(scenarios) - {s.id for s in all_scenarios}
    if unknown:
        _say(f"error: unknown scenario id(s): {', '.join(sorted(unknown))}")
        return 2
    if list_only:
        for s in selected:
            _say(f"{s.id}  [{s.era}/{s.transport}/pins={s.pins}]")
        return 0
    _say(f"{len(selected)} scenarios")

    if official and os.environ.get(NETWORK_ENV) != "1":
        _say(f"error: --official needs network and Node; opt in with {NETWORK_ENV}=1")
        return 2

    statuses: dict[str, str] = {}
    from tests.conformance import harness

    http_needed = official or any(s.transport == "streamable" for s in selected)
    with contextlib.ExitStack() as stack:
        url: str | None = None
        stateless_url: str | None = None
        if http_needed:
            try:
                url = stack.enter_context(harness.http_target()).url
                if any(s.transport == "streamable" and s.target == "stateless" for s in selected):
                    stateless_url = stack.enter_context(harness.http_target(stateless=True)).url
            except (TimeoutError, RuntimeError) as exc:
                _say(f"error: could not start the HTTP fixture: {exc}")
                return 2
        for s in selected:
            status, detail = run_scenario(s, http_url=url, stateless_url=stateless_url)
            statuses[s.id] = status
            _say(f"  {_FLAG[status]} {s.id}" + (f"  ({detail})" if status != "pass" else ""))
        official_block: dict[str, Any] | None = None
        official_rc = 0
        if official:
            from tests.conformance import _official

            assert url is not None
            try:
                official_rc, results, output = _official.run_server_suite(url)
            except (_official.MissingPrerequisite, OSError) as exc:
                _say(f"error: official suite unavailable: {exc}")
                return 2
            _say(
                output.rstrip().rsplit("=== SUMMARY ===", 1)[-1]
                if "SUMMARY" in output
                else output[-2000:]
            )
            official_block = {
                "version": _official.VERSION,
                "total": len(results),
                "pass": sum(v == "pass" for v in results.values()),
                "scenarios": results,
            }

    debt = [i for i, st in statuses.items() if st == "debt"]
    for sid in debt:
        _say(f"DEBT {sid}: pins current behaviour that deviates from the spec")
    eras = {s.id: s.era for s in all_scenarios}
    report: dict[str, Any] = {"schema": 1, "scenarios": statuses, **summarise(statuses, eras)}
    if official_block is not None:
        report["official"] = official_block
    report_path.write_text(json.dumps(report, indent=1, sort_keys=True) + "\n")

    if update_baseline:
        return _update_baseline(baseline_path, all_scenarios, selected, report, official_block)

    try:
        baseline = json.loads(baseline_path.read_text())
    except (OSError, ValueError) as exc:
        _say(f"error: cannot read baseline {baseline_path}: {exc}")
        return 2
    filtered = len(selected) != len(all_scenarios)
    sub = dict(baseline)
    if filtered:
        sub["scenarios"] = {k: v for k, v in baseline.get("scenarios", {}).items() if k in statuses}
        sub.pop("era", None)
    if official_block is None:
        sub.pop("official", None)
    else:
        sub["official"] = baseline.get("server_side", {}).get("official", {})
    violations = diff_baseline(sub, report)
    failures = [i for i, st in statuses.items() if st in ("fail", "error")]
    for sid in failures:
        if not any(v.startswith(sid) for v in violations):
            violations.append(f"{sid}: {statuses[sid]}")
    for v in violations:
        _say(f"::error::conformance baseline: {v}")
    if official and official_rc != 0:
        _say("::error::official suite: unexpected failure or stale expected-failures entry")
    return 1 if violations or (official and official_rc != 0) else 0


def _update_baseline(
    path: Path,
    all_scenarios: list[Any],
    selected: list[Any],
    report: dict[str, Any],
    official_block: dict[str, Any] | None,
) -> int:
    if len(selected) != len(all_scenarios):
        _say("error: --update-baseline needs the full scenario set (drop the filters)")
        return 2
    try:
        old = json.loads(path.read_text())
    except (OSError, ValueError):
        old = {}
    official_old = old.get("server_side", {}).get("official", {})
    if official_block is not None:
        official_now = {
            "version": official_block["version"],
            "total": official_block["total"],
            "pass": official_block["pass"],
            "scenarios": official_block["scenarios"],
        }
        _write_expected_failures(official_block["scenarios"])
    else:
        official_now = official_old
    baseline = {
        "schema": 1,
        "date": datetime.date.today().isoformat(),
        "suite": {"name": "@modelcontextprotocol/conformance", "version": "0.1.16"},
        "server_side": {"local": report["local"], "official": official_now},
        "client_side": {
            "official": {
                "measured": False,
                "reason": "needs a client driver for the suite's client mode",
            }
        },
        "era": report["era"],
        "scenarios": report["scenarios"],
        "gate": {
            "require": ["no_pass_to_fail", "no_scenario_disappears", "no_era_bucket_shrinks"],
            "policy": "legacy is frozen; modern may only grow",
        },
    }
    path.write_text(json.dumps(baseline, indent=1, sort_keys=True) + "\n")
    _say(f"baseline written to {path}")
    return 0


def _write_expected_failures(results: dict[str, str]) -> None:
    from tests.conformance import _official

    lines = [
        "# Known failures of the official suite against the fixture server.",
        "# The suite exits 1 for a failure NOT listed here AND for a listed scenario that now",
        "# passes (stale entry), so this list can only shrink.  See docs/reference/conformance.md.",
        "server:",
        *(f"  - {name}" for name, st in sorted(results.items()) if st == "fail"),
    ]
    _official.EXPECTED_FAILURES.write_text("\n".join(lines) + "\n")
