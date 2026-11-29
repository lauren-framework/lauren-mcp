"""Conformance harness runner (developer surface; needs a source checkout).

The scenario files, fixture server and baseline live under ``tests/conformance``
in the repository; this package holds the logic so tests and ``lmcp conformance``
share it.  Nothing here is part of the public ``lauren_mcp`` API.
"""

from __future__ import annotations

from lauren_mcp.conformance.baseline import diff_baseline, summarise
from lauren_mcp.conformance.runner import run_cli

__all__ = ["diff_baseline", "run_cli", "summarise"]
