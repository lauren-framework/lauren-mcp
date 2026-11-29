"""Decorator convention: always called, bare use fails loudly, metadata only."""

from __future__ import annotations

import inspect

import pytest

import lauren_mcp
import lauren_mcp.server as server_pkg
from lauren_mcp.server import (
    mcp_completion,
    mcp_lifespan,
    mcp_prompt,
    mcp_resource,
    mcp_server,
    mcp_tool,
)
from lauren_mcp.server._meta import (
    MCP_COMPLETION_META,
    MCP_LIFESPAN_META,
    MCP_PROMPT_META,
    MCP_RESOURCE_META,
    MCP_SERVER_META,
    MCP_TOOL_META,
)


async def _tool(self) -> str:
    return "x"


async def _lifespan(self):
    yield {}


class _Cls:
    pass


# name -> (zero-config factory call, target builder, meta attribute)
CASES = {
    "mcp_server": (lambda: mcp_server("/mcp"), lambda: type("S", (), {}), MCP_SERVER_META),
    "mcp_tool": (lambda: mcp_tool(), lambda: _fn(_tool), MCP_TOOL_META),
    "mcp_resource": (lambda: mcp_resource("res://{id}"), lambda: _fn(_res), MCP_RESOURCE_META),
    "mcp_prompt": (lambda: mcp_prompt(), lambda: _fn(_tool), MCP_PROMPT_META),
    "mcp_completion": (
        lambda: mcp_completion("p", "a"),
        lambda: _fn(_complete),
        MCP_COMPLETION_META,
    ),
    "mcp_lifespan": (lambda: mcp_lifespan(), lambda: _fn(_lifespan), MCP_LIFESPAN_META),
}


async def _res(self, id: str) -> str:
    return id


async def _complete(self, partial: str) -> list[str]:
    return []


def _fn(f):
    # fresh function object per test so attributes do not leak between cases
    g = type(f)(f.__code__, f.__globals__, f.__name__, f.__defaults__, f.__closure__)
    g.__annotations__ = dict(f.__annotations__)
    g.__kwdefaults__ = f.__kwdefaults__
    return g


BARE = {
    "mcp_server": mcp_server,
    "mcp_tool": mcp_tool,
    "mcp_resource": mcp_resource,
    "mcp_prompt": mcp_prompt,
    "mcp_completion": mcp_completion,
    "mcp_lifespan": mcp_lifespan,
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_called_form_returns_same_object(name: str) -> None:
    factory, build, meta_attr = CASES[name]
    target = build()
    before = (getattr(target, "__name__", None), getattr(target, "__doc__", None))
    assert factory()(target) is target
    assert hasattr(target, meta_attr)
    assert (getattr(target, "__name__", None), getattr(target, "__doc__", None)) == before


@pytest.mark.parametrize("name", sorted(BARE))
def test_bare_use_raises_helpful_type_error(name: str) -> None:
    _, build, _ = CASES[name]
    with pytest.raises(TypeError, match=rf"@{name} must be called"):
        BARE[name](build())


def test_bare_use_as_real_decorator_syntax() -> None:
    with pytest.raises(TypeError, match="@mcp_lifespan must be called"):

        class S:
            @mcp_lifespan
            async def lifespan(self):
                yield {}


def test_mcp_server_requires_path() -> None:
    with pytest.raises(TypeError):
        mcp_server()  # type: ignore[call-arg]
    assert mcp_server("/mcp")(_Cls) is _Cls


def test_mcp_server_does_not_touch_di_metadata() -> None:
    from lauren.decorators import INJECTABLE_META  # type: ignore[attr-defined]

    cls = type("Plain", (), {})
    mcp_server("/x")(cls)
    assert INJECTABLE_META not in cls.__dict__


def test_for_root_applies_injectable() -> None:
    from lauren.decorators import INJECTABLE_META  # type: ignore[attr-defined]

    from lauren_mcp import McpServerModule

    @mcp_server("/x")
    class S:
        @mcp_tool()
        async def t(self) -> str:
            return "x"

    McpServerModule.for_root(S)
    assert INJECTABLE_META in S.__dict__


def test_all_public_decorators_follow_convention() -> None:
    """Every ``mcp_*`` callable exported by the package is covered by CASES."""
    exported = set(lauren_mcp.__all__) | set(server_pkg.__all__)
    candidates = {
        n
        for n in exported
        if n.startswith("mcp_")
        and inspect.isfunction(getattr(lauren_mcp, n, None) or getattr(server_pkg, n, None))
    }
    missing = candidates - set(CASES)
    assert not missing, (
        f"new public decorator(s) {sorted(missing)} must be added to CASES in this file "
        "and follow the convention (called form, bare-use TypeError, same object)"
    )
    for n in candidates:
        fn = getattr(server_pkg, n)
        assert inspect.getsource(fn).count("_reject_bare_use(") >= 1, n
