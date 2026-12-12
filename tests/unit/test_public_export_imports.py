"""Every `from lauren_mcp import X` in the docs, skills and README actually resolves.

A documented import that raises `ImportError` is worse than no documentation: the user
pastes it and it fails. This walks the Markdown and checks each name against `__all__`.
Internal-module imports (`from lauren_mcp._server... import X`) are left alone — those
are deliberate private paths, not promises.
"""

from __future__ import annotations

import pathlib
import re

import pytest

import lauren_mcp

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_DOC_DIRS = [_ROOT / "docs", _ROOT / "skills"]
_PUBLIC = set(lauren_mcp.__all__) | set(dir(lauren_mcp))
_SKIP = {"__future__", "annotations", "TYPE_CHECKING"}


def _documented_public_names() -> dict[str, str]:
    """name -> first file that imports it from the package root."""
    found: dict[str, str] = {}
    files = [_ROOT / "README.md"]
    for d in _DOC_DIRS:
        files.extend(d.rglob("*.md"))
    for path in files:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        # Only package-root imports: `from lauren_mcp import X`, not
        # `from lauren_mcp._server._binding import X` (a deliberate private path).
        for m in re.finditer(
            r"from lauren_mcp import \(([^)]*)\)|from lauren_mcp import ([^\\\n(]+)", text
        ):
            chunk = m.group(1) or m.group(2) or ""
            for part in re.split(r"[,\n]", chunk):
                name = part.strip().rstrip(",").split(" as ")[0].strip()
                if name.isidentifier() and name not in _SKIP:
                    found.setdefault(name, str(path.relative_to(_ROOT)))
    return found


def test_every_documented_package_import_exists() -> None:
    missing = {n: f for n, f in _documented_public_names().items() if not hasattr(lauren_mcp, n)}
    assert not missing, "documented but not importable: " + repr(missing)


def test_public_all_is_importable() -> None:
    """`__all__` is a promise: everything in it must resolve."""
    broken = [n for n in lauren_mcp.__all__ if not hasattr(lauren_mcp, n)]
    assert not broken, f"listed in __all__ but missing: {broken}"


@pytest.mark.parametrize("name", ["mcp_completion", "McpSamplingLoopError"])
def test_previously_missing_exports(name: str) -> None:
    """Both are named in the docs; both used to raise ImportError."""
    assert hasattr(lauren_mcp, name)
