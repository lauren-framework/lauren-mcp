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
    # Server side landed in #103; the client reaches it through ``listen()``.
    ("subscriptions/listen", True, True),
    # The tasks extension: the server serves the four methods and the client now
    # requests ``params.task`` and speaks all four.
    ("tasks/list", True, True),
    ("tasks/get", True, True),
    ("tasks/cancel", True, True),
    ("tasks/result", True, True),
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


def test_no_lsp_cancel_alias_on_the_client() -> None:
    """The client speaks ``notifications/cancelled``, never the LSP ``$/cancelRequest``."""
    assert _hits(_client_files(), '"$/cancelRequest"') == 0


class TestFactorySignatures:
    """The four `McpServer` factories must advertise the features they forward.

    They used to take `**feature_kwargs`, so `era=`, `roots=`, `sampling_handler=`
    and the rest were invisible to help(), to an IDE and to a type checker — while
    every doc example used them.
    """

    FEATURES = (
        "protocol_version", "roots", "progress_handler", "log_handler",
        "list_changed_handler", "resource_updated_handler", "sampling_handler",
        "elicitation_handler", "sampling_tools", "tasks", "era", "pin_toolset_digest",

        "elicitation_handler", "sampling_tools", "url_elicitation", "era", "pin_toolset_digest",
        "on_toolset_change", "cancel_on_cancel", "discover_timeout",
    )

    def test_every_factory_names_its_features(self) -> None:
        import inspect

        from lauren_mcp._client._factory import McpServer

        for name in ("stdio", "ws", "http", "streamable_http"):
            params = set(inspect.signature(getattr(McpServer, name)).parameters)
            missing = [f for f in self.FEATURES if f not in params]
            assert not missing, f"{name} hides {missing}"
            assert "feature_kwargs" not in params, f"{name} still uses **feature_kwargs"
