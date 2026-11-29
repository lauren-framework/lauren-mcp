"""Baseline comparison: the ratchet that lets known failures exist but never grow.

Statuses: ``pass``, ``debt`` (current behaviour pinned, deviates from the spec),
``fail`` and ``error``.  The gate (see ``diff_baseline``) rejects a report in which

* a scenario that passed now fails, errors or is missing,
* a ``debt`` scenario got worse (fail/error/missing), or
* an era bucket (count of scenarios) shrank.

New scenarios and ``fail -> pass`` / ``debt -> pass`` are always free.
"""

from __future__ import annotations

from typing import Any

_BAD = {"fail", "error", "missing"}


def summarise(statuses: dict[str, str], eras: dict[str, str]) -> dict[str, Any]:
    """Tally *statuses* (id -> status) and per-era scenario counts."""
    counts = {"total": len(statuses), "pass": 0, "debt": 0, "fail": 0}
    for status in statuses.values():
        key = "fail" if status == "error" else status
        counts[key] = counts.get(key, 0) + 1
    era_counts: dict[str, int] = {}
    for sid in statuses:
        era = eras.get(sid, "legacy")
        era_counts[era] = era_counts.get(era, 0) + 1
    return {"local": counts, "era": era_counts}


def diff_baseline(baseline: dict[str, Any], report: dict[str, Any]) -> list[str]:
    """Return human-readable violations of *baseline* by *report* (empty == gate passes)."""
    violations: list[str] = []
    new = report.get("scenarios", {})
    for sid, old in baseline.get("scenarios", {}).items():
        now = new.get(sid, "missing")
        if old == "pass" and now != "pass":
            violations.append(f"{sid}: was pass, now {now}")
        elif old == "debt" and now in _BAD:
            violations.append(f"{sid}: was debt, now {now} (debt may not get worse)")
    # Official-suite scenarios follow the same rule (the suite's own expected-failures
    # file additionally rejects stale entries).
    new_off = report.get("official", {}).get("scenarios")
    if new_off is not None:
        for sid, old in baseline.get("official", {}).get("scenarios", {}).items():
            if old == "pass" and new_off.get(sid, "missing") != "pass":
                violations.append(f"official/{sid}: was pass, now {new_off.get(sid, 'missing')}")
    old_eras = baseline.get("era", {})
    new_eras = report.get("era", {})
    for era, count in old_eras.items():
        if new_eras.get(era, 0) < count:
            violations.append(f"era bucket {era!r} shrank: {count} -> {new_eras.get(era, 0)}")
    return violations
