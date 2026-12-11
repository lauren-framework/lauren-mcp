"""The server's ``instructions`` string is data, never consumed as guidance."""

from __future__ import annotations

import ast
import pathlib

_SRC = pathlib.Path(__file__).resolve().parents[2] / "src" / "lauren_mcp"
#: The field definition, and the server-side uses that populate it.
_ALLOWED = {"_types.py", "server/_module.py"}


def _hits() -> set[str]:
    found: set[str] = set()
    for path in _SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            name = None
            if isinstance(node, ast.Attribute) and node.attr == "instructions":
                name = "instructions"
            elif isinstance(node, ast.keyword) and node.arg == "instructions":
                name = "instructions"
            if name is not None:
                rel = path.relative_to(_SRC).as_posix()
                found.add(rel)
    return found


def test_instructions_is_not_read_by_the_client() -> None:
    unexpected = {
        hit for hit in _hits() if hit not in _ALLOWED and not hit.startswith("_server/")
    }
    assert not unexpected, f"instructions consumed outside the allowed files: {unexpected}"
