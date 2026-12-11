"""Static checks that packaging metadata, source and docs agree."""

from __future__ import annotations

import pathlib
import re
import tomllib

ROOT = pathlib.Path(__file__).resolve().parents[3]
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())
PROJECT = PYPROJECT["project"]
EXTRAS = PROJECT["optional-dependencies"]


def test_declared_extras() -> None:
    assert sorted(EXTRAS) == [
        "all",
        "cli",
        "http",
        "jwt",
        "msgspec",
        "otel",
        "pydantic",
        "sse",
        "ws",
    ]


def test_sse_is_alias_of_http_and_excluded_from_all() -> None:
    assert EXTRAS["sse"] == ["lauren-mcp[http]"]
    assert "sse" not in EXTRAS["all"][0]


def test_all_covers_every_non_deprecated_extra() -> None:
    (spec,) = EXTRAS["all"]
    included = set(re.search(r"\[(.*)\]", spec).group(1).split(","))  # type: ignore[union-attr]
    assert included == set(EXTRAS) - {"all", "sse"}


def test_every_extra_named_in_src_and_docs_exists() -> None:
    pattern = re.compile(r"lauren-mcp\[([a-z,]+)\]")
    roots = [ROOT / "src", ROOT / "docs", ROOT / "skills", ROOT / "README.md"]
    files: list[pathlib.Path] = []
    for r in roots:
        files += (
            [r] if r.is_file() else [f for f in r.rglob("*") if f.suffix in {".py", ".md", ".txt"}]
        )
    seen: set[str] = set()
    for f in files:
        for m in pattern.finditer(f.read_text(errors="ignore")):
            for name in m.group(1).split(","):
                assert name in EXTRAS, f"{f.relative_to(ROOT)} names undeclared extra {name!r}"
                seen.add(name)
    assert {"ws", "http", "otel", "cli"} <= seen


def test_no_sse_extra_in_install_instructions() -> None:
    for r in (ROOT / "src", ROOT / "docs", ROOT / "README.md"):
        files = [r] if r.is_file() else [f for f in r.rglob("*") if f.is_file()]
        for f in files:
            if f.name == "installation.md":  # documents the deprecated alias
                continue
            assert "lauren-mcp[sse]" not in f.read_text(errors="ignore"), f


def test_wheel_artifacts_exist() -> None:
    artifacts = PYPROJECT["tool"]["hatch"]["build"]["targets"]["wheel"]["artifacts"]
    for a in artifacts:
        assert (ROOT / a).is_file(), f"wheel artifact {a} does not exist"


def test_python_floor_matches_classifiers_and_ci() -> None:
    floor = re.fullmatch(r">=(3\.\d+)", PROJECT["requires-python"]).group(1)  # type: ignore[union-attr]
    classifiers = sorted(
        c.rsplit(" ", 1)[1]
        for c in PROJECT["classifiers"]
        if re.fullmatch(r"Programming Language :: Python :: 3\.\d+", c)
    )
    assert classifiers[0] == floor
    nox_versions = re.search(r"SUPPORTED_PYTHONS = (\[.*?\])", (ROOT / "noxfile.py").read_text())
    assert nox_versions is not None
    assert sorted(eval(nox_versions.group(1))) == classifiers  # noqa: S307
    ci = (ROOT / ".github/workflows/tests.yml").read_text()
    assert re.search(r"python-version: \[%s\]" % ", ".join(f'"{v}"' for v in classifiers), ci)


def test_typed_marker() -> None:
    assert "Typing :: Typed" in PROJECT["classifiers"]
    assert (ROOT / "src/lauren_mcp/py.typed").is_file()


def test_readme_and_installation_list_same_extras_in_same_order() -> None:
    pat = re.compile(r'pip install "lauren-mcp\[([a-z]+)\]"')
    readme = pat.findall(
        (ROOT / "README.md").read_text().split("\n## Installation")[1].split("\n## ")[0]
    )
    inst = pat.findall(
        (ROOT / "docs/getting-started/installation.md")
        .read_text()
        .split("## Extras overview")[1]
        .split("\n## ")[0]
    )
    assert readme == inst == [
        "ws",
        "http",
        "pydantic",
        "msgspec",
        "cli",
        "otel",
        "jwt",
        "all",
    ]


def test_security_and_changelog() -> None:
    sec = (ROOT / "SECURITY.md").read_text()
    for word in ("anyio", "lauren", "mcp", "90 days"):
        assert word in sec
    log = (ROOT / "CHANGELOG.md").read_text()
    assert len(re.findall(r"^## \[Unreleased\]", log, re.M)) == 1
    assert len(re.findall(r"^## \[1\.", log, re.M)) == 5


def test_no_upstream_mcp_dependency() -> None:
    deps = " ".join(PROJECT["dependencies"])
    assert not re.search(r"(^|\s)mcp[<>=!~ ]", deps)
    for f in (ROOT / "src").rglob("*.py"):
        assert not re.search(r"^\s*(from|import) mcp(\.| |$)", f.read_text(), re.M), f
