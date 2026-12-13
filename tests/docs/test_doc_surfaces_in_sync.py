"""README.md, llms.txt and the docs agree on the facts they all state.

These three files are read by different audiences — a human on PyPI, an LLM ingesting
`llms.txt`, a developer in the docs — so a fact stated in one and missing from another is
a real inconsistency, not cosmetic. `CLAUDE.md`/`AGENTS.md` require all of them to be
updated with any behaviour change; this is what makes that requirement checkable.
"""

from __future__ import annotations

import pathlib
import re
import tomllib

import pytest

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_README = (_ROOT / "README.md").read_text(encoding="utf-8")
_LLMS = (_ROOT / "llms.txt").read_text(encoding="utf-8")
_PYPROJECT = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
_EXTRAS = sorted(_PYPROJECT["project"]["optional-dependencies"])


def _extras_in(text: str) -> list[str]:
    return re.findall(r"lauren-mcp\[([a-z]+)\]", text)


#: Deprecated aliases. `[sse]` still resolves, but the install docs deliberately stop
#: advertising it (installation.md is the only place that names it, in a note).
_DEPRECATED_EXTRAS = {"sse"}
_ADVERTISED = [e for e in _EXTRAS if e not in _DEPRECATED_EXTRAS]


@pytest.mark.parametrize("extra", _ADVERTISED)
def test_every_advertised_extra_appears_in_readme_and_llms(extra: str) -> None:
    """An extra nobody documents is an extra nobody installs."""
    assert f"lauren-mcp[{extra}]" in _README, f"README omits the {extra!r} extra"
    assert f"lauren-mcp[{extra}]" in _LLMS, f"llms.txt omits the {extra!r} extra"


def test_deprecated_aliases_are_not_advertised() -> None:
    """`test_metadata.py::test_no_sse_extra_in_install_instructions` states the rule."""
    for extra in _DEPRECATED_EXTRAS:
        assert f"lauren-mcp[{extra}]" not in _README
        assert f"lauren-mcp[{extra}]" not in _LLMS


def test_llms_full_copies_are_identical() -> None:
    """Two copies ship (repo root and package data); they must not drift."""
    root = (_ROOT / "llms-full.txt").read_text(encoding="utf-8")
    packaged = (_ROOT / "src" / "lauren_mcp" / "llms-full.txt").read_text(encoding="utf-8")
    assert root == packaged, "llms-full.txt and src/lauren_mcp/llms-full.txt differ"


def test_every_skill_directory_is_in_the_readme_table() -> None:
    """A skill not listed is a skill nobody finds."""
    table = (_ROOT / "skills" / "README.md").read_text(encoding="utf-8")
    for directory in sorted(p.name for p in (_ROOT / "skills").iterdir() if p.is_dir()):
        assert f"{directory}/" in table, f"skills/README.md has no row for {directory}"


def test_every_document_surface_names_the_same_live_site() -> None:
    """README, llms.txt and mkdocs.yml must agree on where the docs are.

    They disagreed once before: `mkdocs.yml` declared a custom domain that GitHub
    Pages was not serving, so the sitemap and every canonical URL pointed somewhere
    that did not resolve. The live site is now ``mcp.lauren.uvwx.ai``.
    """
    mkdocs = (_ROOT / "mkdocs.yml").read_text(encoding="utf-8")
    match = re.search(r"^site_url:\s*(\S+)", mkdocs, re.M)
    assert match, "mkdocs.yml has no site_url"
    site = match.group(1).rstrip("/")
    assert site in _README, f"README does not link {site}"
    assert site in _LLMS, f"llms.txt does not link {site}"


def test_readme_protocol_table_covers_every_served_revision() -> None:
    from lauren_mcp._mcp_version import SUPPORTED

    for version in SUPPORTED:
        assert version in _README, f"README's protocol table omits {version}"
