"""The baseline comparator is a ratchet: it may only let things improve."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

from lauren_mcp.conformance.baseline import diff_baseline, summarise

ROOT = Path(__file__).resolve().parents[2]

BASE = {
    "scenarios": {"a": "pass", "b": "debt", "c": "pass"},
    "era": {"legacy": 3},
}


def _report(**changes: str) -> dict:  # type: ignore[type-arg]
    r = copy.deepcopy(BASE)
    r["scenarios"].update(changes)
    return r


def test_diff_clean() -> None:
    assert diff_baseline(BASE, copy.deepcopy(BASE)) == []


def test_diff_pass_to_fail() -> None:
    assert any("a: was pass" in v for v in diff_baseline(BASE, _report(a="fail")))


def test_diff_pass_to_error() -> None:
    assert diff_baseline(BASE, _report(a="error"))


def test_diff_scenario_disappears() -> None:
    r = _report()
    del r["scenarios"]["c"]
    assert any("c: was pass, now missing" in v for v in diff_baseline(BASE, r))


def test_diff_debt_to_fail() -> None:
    assert any("debt may not get worse" in v for v in diff_baseline(BASE, _report(b="fail")))


def test_diff_improvement_is_free() -> None:
    assert diff_baseline(BASE, _report(b="pass")) == []


def test_diff_new_scenario_ok() -> None:
    r = _report(zzz="fail")
    r["era"]["legacy"] = 4
    assert diff_baseline(BASE, r) == []


def test_diff_era_bucket_shrinks() -> None:
    r = _report()
    r["era"]["legacy"] = 2
    assert any("era bucket" in v for v in diff_baseline(BASE, r))


def test_diff_official_pass_to_fail() -> None:
    base = {**BASE, "official": {"scenarios": {"ping": "pass", "x": "fail"}}}
    report = {**BASE, "official": {"scenarios": {"ping": "fail", "x": "pass"}}}
    assert diff_baseline(base, report) == ["official/ping: was pass, now fail"]


def test_summarise_counts() -> None:
    out = summarise(
        {"a": "pass", "b": "debt", "c": "error"}, {"a": "legacy", "b": "legacy", "c": "modern"}
    )
    assert out["local"] == {"total": 3, "pass": 1, "debt": 1, "fail": 1}
    assert out["era"] == {"legacy": 2, "modern": 1}


def _run(tmp_path: Path, report: dict) -> subprocess.CompletedProcess[str]:  # type: ignore[type-arg]
    rp, bp = tmp_path / "r.json", tmp_path / "b.json"
    rp.write_text(json.dumps(report))
    bp.write_text(json.dumps(BASE))
    return subprocess.run(  # noqa: S603
        [
            sys.executable,
            str(ROOT / "tools" / "check_conformance_baseline.py"),
            "--report",
            str(rp),
            "--baseline",
            str(bp),
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def test_exit_code(tmp_path: Path) -> None:
    assert _run(tmp_path, BASE).returncode == 0
    bad = _run(tmp_path, _report(a="fail"))
    assert bad.returncode == 1
    assert "::error::conformance baseline:" in bad.stdout
