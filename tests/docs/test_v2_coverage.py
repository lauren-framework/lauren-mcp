"""The 2.0.0 features are documented, in the nav, and importable as written.

A feature that ships without a page is invisible, and a snippet that names something
that no longer exists is worse than none. These checks are deliberately shallow: they
assert presence and importability, not prose.
"""

from __future__ import annotations

import pathlib
import re

import pytest

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_DOCS = _ROOT / "docs"
_NAV = (_ROOT / "mkdocs.yml").read_text(encoding="utf-8")

#: (feature, a file that must mention it, a symbol or flag the page uses)
_FEATURES = [
    ("subscriptions/listen", "guides/mcp-client.md", "listen("),
    ("tasks extension", "guides/decorators.md", "task=True"),
    ("presentation budget", "guides/decorators.md", "PresentationPolicy"),
    ("host profiles", "guides/host-compatibility.md", "host_profile"),
    ("registry publishing", "reference/cli.md", "registry-init"),
    ("MRTR batch", "guides/tool-context.md", "request_inputs"),
    ("JWKS verification", "guides/authorization.md", "JwksTokenVerifier"),
    ("observability", "guides/observability.md", "OpenTelemetry"),
    ("deprecation lifecycle", "reference/deprecation-lifecycle.md", "lifecycle"),
]


@pytest.mark.parametrize(("name", "page", "needle"), _FEATURES, ids=[f[0] for f in _FEATURES])
def test_feature_is_documented(name: str, page: str, needle: str) -> None:
    path = _DOCS / page
    assert path.exists(), f"{name}: no such page {page}"
    assert needle in path.read_text(encoding="utf-8"), f"{name}: {needle!r} not in {page}"


def test_every_guide_and_reference_page_is_in_the_nav() -> None:
    pages = {
        p.relative_to(_DOCS).as_posix()
        for p in _DOCS.rglob("*.md")
        if p.relative_to(_DOCS).as_posix().startswith(("guides/", "reference/"))
    }
    # json-schema.md predates this work and is linked from decorators.md; it is a
    # known nav omission, not a regression, so it is named rather than silently absent.
    known_missing = {"guides/json-schema.md"}
    missing = {p for p in pages - known_missing if p not in _NAV}
    assert not missing, f"pages not in mkdocs nav: {sorted(missing)}"


def test_documented_public_symbols_exist() -> None:
    import lauren_mcp

    for symbol in (
        "PresentationPolicy",
        "PresentationHint",
        "TaskState",
        "TaskHandle",
        "TASKS_EXTENSION",
        "JwksTokenVerifier",
        "TokenVerifierChain",
        "ListenConfig",
        "McpInputRequired",
        "McpToolsetDigestMismatch",
        "McpUntrustedRedirectError",
    ):
        assert hasattr(lauren_mcp, symbol), f"{symbol} documented but not exported"
