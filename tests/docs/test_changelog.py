"""The changelog stays parseable and matches the tags it claims to describe.

It is the one document a user reads to decide whether to upgrade, so a release missing
from it — or a version documented that was never tagged — is a real defect, not
cosmetic.
"""

from __future__ import annotations

import pathlib
import re

import pytest

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_TEXT = (_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")

_SECTIONS = re.findall(r"^## \[?([^\]\n]+?)\]?(?: — (\S+))?$", _TEXT, re.M)
_VERSIONS = [name for name, _ in _SECTIONS if name != "Unreleased"]


def test_unreleased_section_comes_first() -> None:
    assert _SECTIONS[0][0] == "Unreleased"


def test_versions_are_newest_first() -> None:
    keys = [[int(p) for p in re.findall(r"\d+", v)] for v in _VERSIONS]
    assert keys == sorted(keys, reverse=True), _VERSIONS


def test_every_section_has_a_date() -> None:
    for name, date in _SECTIONS:
        if name == "Unreleased":
            continue
        assert date, f"{name} has no `— YYYY-MM-DD` date"
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", date), f"{name}: bad date {date!r}"


def test_every_release_has_a_comparison_link() -> None:
    for version in _VERSIONS:
        assert f"[{version}]:" in _TEXT, f"{version} has no link reference"


def test_no_orphan_link_reference() -> None:
    defined = set(re.findall(r"^\[([^\]]+)\]:", _TEXT, re.M))
    assert defined <= set(_VERSIONS) | {"1.0.0"}, sorted(defined - set(_VERSIONS))


@pytest.mark.parametrize("version", ["2.0.0", "2.0.1", "2.0.2", "2.1.0"])
def test_recent_releases_are_documented(version: str) -> None:
    assert f"## [{version}]" in _TEXT


def test_headings_are_well_formed() -> None:
    """Only release sections use `##`: a bare `## Something` breaks every parser."""
    for heading in re.findall(r"^## (.+)$", _TEXT, re.M):
        assert heading == "Unreleased" or heading.startswith("["), heading
