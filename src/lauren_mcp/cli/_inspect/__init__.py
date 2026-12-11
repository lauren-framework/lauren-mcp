"""Inspector tooling for ``lmcp inspect``.

Kept out of ``_commands.py`` so the command stays a thin Typer shell and the
catalogue, scenario and transcript logic is importable (and testable) without
``typer`` and without spawning anything.
"""

from __future__ import annotations

from ._catalogue import catalogue_document, render_catalogue
from ._scenario import (
    EXIT_ASSERTION_FAILED,
    EXIT_EXEC_REFUSED,
    EXIT_OK,
    EXIT_TARGET_NEEDS_OPT_IN,
    ScenarioError,
    run_scenario,
)

__all__ = [
    "EXIT_ASSERTION_FAILED",
    "EXIT_EXEC_REFUSED",
    "EXIT_OK",
    "EXIT_TARGET_NEEDS_OPT_IN",
    "ScenarioError",
    "catalogue_document",
    "render_catalogue",
    "run_scenario",
]
