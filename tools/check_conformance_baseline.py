#!/usr/bin/env python3
"""Compare a conformance report with the checked-in baseline; exit 1 on regression."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lauren_mcp.conformance.baseline import diff_baseline  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", default=str(ROOT / "tests/conformance/report.json"))
    parser.add_argument("--baseline", default=str(ROOT / "tests/conformance/baseline.json"))
    args = parser.parse_args()
    try:
        report = json.loads(Path(args.report).read_text())
        baseline = json.loads(Path(args.baseline).read_text())
    except (OSError, ValueError) as exc:
        print(f"::error::conformance baseline: cannot read inputs: {exc}")
        return 2
    violations = diff_baseline(baseline, report)
    for v in violations:
        print(f"::error::conformance baseline: {v}")
    if violations:
        return 1
    print(f"conformance baseline: ok ({len(report.get('scenarios', {}))} scenarios)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
