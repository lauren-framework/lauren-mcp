"""The client/server parity matrix, re-derived from the tree on every run.

Each row is one MCP method or notification.  ``server``/``client`` say whether the
string appears on that side; the test re-derives both columns by scanning the
trees, so the literal cannot rot.  Rows the PRD put out of scope are pinned as
absent on the client and, where still true, on the server too.
"""

from __future__ import annotations

import pathlib

import pytest

_ROOT = pathlib.Path(__file__).resolve().parents[2] / "src" / "lauren_mcp"
_SERVER_DIRS = (_ROOT / "server", _ROOT / "_server")
_CLIENT_DIR = _ROOT / "_client"

#: (method or notification, present on the server, present in the client)
MATRIX: list[tuple[str, bool, bool]] = [
    ("initialize", True, True),
    ("ping", True, True),
    ("tools/list", True, True),
    ("tools/call", True, True),
    ("resources/list", True, True),
    ("resources/read", True, True),
    ("resources/subscribe", True, True),
    ("resources/unsubscribe", True, True),
    ("prompts/list", True, True),
    ("prompts/get", True, True),
    ("logging/setLevel", True, True),
    ("completion/complete", True, True),
    ("notifications/initialized", True, True),
    ("notifications/progress", True, True),
    ("notifications/message", True, True),
    ("notifications/tools/list_changed", True, True),
    ("notifications/resources/list_changed", True, True),
    ("notifications/prompts/list_changed", True, True),
    ("notifications/resources/updated", True, True),
    ("sampling/createMessage", True, True),
    ("elicitation/create", True, True),
    ("notifications/cancelled", True, True),
    ("server/discover", True, True),
    # Server-side lives on its own PR (#103); until it merges, neither side has it.
    ("subscriptions/listen", False, False),
]


def _hits(files: list[pathlib.Path], needle: str) -> int:
    return sum(1 for f in files if needle in f.read_text(encoding="utf-8", errors="ignore"))


def _server_files() -> list[pathlib.Path]:
    return [f for d in _SERVER_DIRS for f in d.rglob("*.py")]


def _client_files() -> list[pathlib.Path]:
    return list(_CLIENT_DIR.rglob("*.py"))


@pytest.mark.parametrize(("method", "on_server", "on_client"), MATRIX, ids=[r[0] for r in MATRIX])
def test_matrix_row(method: str, on_server: bool, on_client: bool) -> None:
    needle = f'"{method}"'
    files = (_server_files(), _client_files())
    for side, expected, tree in (
        ("server", on_server, files[0]),
        ("client", on_client, files[1]),
    ):
        found = _hits(tree, needle) > 0
        assert found is expected, (
            f"{method!r} is {'present' if found else 'absent'} on the {side} side but the "
            f"matrix says {'present' if expected else 'absent'}; update MATRIX or the tree"
        )


def test_out_of_scope_methods_stay_out_of_scope() -> None:
    """``tasks/*`` and MRTR are whole features with their own PRDs; neither is here."""
    for method in ("tasks/list", "tasks/get", "tasks/cancel", "tasks/result"):
        assert _hits(_client_files(), f'"{method}"') == 0


def test_no_lsp_cancel_alias_on_the_client() -> None:
    """The client speaks ``notifications/cancelled``, never the LSP ``$/cancelRequest``."""
    assert _hits(_client_files(), '"$/cancelRequest"') == 0
