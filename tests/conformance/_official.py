"""Run the official ``@modelcontextprotocol/conformance`` suite (needs Node + network).

This is the only module that shells out to ``npx``.  The suite is pinned to an
exact version so a baseline means something.  Known failures live in
``official-expected-failures.yml`` and use the suite's own ratchet: an unexpected
failure *and* a stale entry (an expected failure that now passes) both exit 1.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

SUITE = "@modelcontextprotocol/conformance"
VERSION = "0.1.16"
HERE = Path(__file__).resolve().parent
EXPECTED_FAILURES = HERE / "official-expected-failures.yml"
_DIR = re.compile(r"^server-(?P<name>.+)-\d{4}-\d\d-\d\dT")


class MissingPrerequisite(RuntimeError):
    """Node/npx is not available (maps to exit code 2)."""


def run_server_suite(url: str, *, timeout: float = 600.0) -> tuple[int, dict[str, str], str]:
    """Run every active server scenario against *url*.

    Returns ``(suite_exit_code, {scenario: "pass"|"fail"}, tool_output)``.
    """
    npx = shutil.which("npx")
    if npx is None:
        raise MissingPrerequisite("npx not found: install Node.js >= 18 to run the official suite")
    with tempfile.TemporaryDirectory() as out:
        cmd = [
            npx,
            "-y",
            f"{SUITE}@{VERSION}",
            "server",
            "--url",
            url,
            "--expected-failures",
            str(EXPECTED_FAILURES),
            "-o",
            out,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)  # noqa: S603
        results = _collect(Path(out))
    output = proc.stdout + proc.stderr
    if not results:
        raise MissingPrerequisite(
            f"the official suite produced no results (exit {proc.returncode}): {output[-400:]}"
        )
    return proc.returncode, results, output


def _collect(out: Path) -> dict[str, str]:
    results: dict[str, str] = {}
    for d in sorted(out.iterdir()):
        m = _DIR.match(d.name)
        checks = d / "checks.json"
        if not m or not checks.exists():
            continue
        data: list[dict[str, Any]] = json.loads(checks.read_text())
        failed = any(c.get("status") == "FAILURE" for c in data)
        results[m["name"]] = "fail" if failed or not data else "pass"
    return results
