"""Tool signatures whose emitted schemas are pinned before/after the 2020-12 change.

Uses only the pre-existing public API so the same file can be run against the
old code to regenerate ``tool_schemas_before.json``:

    PYTHONPATH=<old src>:<this dir> python -c "import golden_tools; ..."
"""

from __future__ import annotations

import dataclasses
import datetime
import enum
import pathlib
import uuid
from typing import Annotated, Any, Literal, TypedDict

from pydantic import BaseModel, Field

from lauren_mcp import mcp_server, mcp_tool
from lauren_mcp.server._meta import MCP_TOOL_META


class Color(enum.Enum):
    RED = "red"
    BLUE = "blue"


class Address(BaseModel):
    street: str
    zip_code: str


class Person(BaseModel):
    name: str
    age: int = 0
    address: Address | None = None


class Node(BaseModel):
    value: int
    children: list[Node] = []


Node.model_rebuild()


@dataclasses.dataclass
class Point:
    x: int
    y: int = 0


class Movie(TypedDict):
    title: str
    year: int


@mcp_server("/golden")
class GoldenServer:
    # -- unchanged by the 2020-12 work apart from the root ``$schema`` -------
    @mcp_tool()
    async def primitives(
        self, s: str, i: int, f: float, b: bool, n: str | None = None, k: int = 3
    ) -> str:
        """Primitives.

        Args:
            s: A string.
            i: An integer.
        """
        return s

    @mcp_tool()
    async def scalars(
        self, u: uuid.UUID, d: datetime.datetime, day: datetime.date, p: pathlib.Path
    ) -> str:
        """Formatted scalars."""
        return ""

    @mcp_tool()
    async def containers(
        self,
        xs: list[int],
        ys: set[str],
        m: dict[str, int],
        t: tuple[int, str],
        v: tuple[int, ...],
        o: list[str] | None = None,
    ) -> str:
        """Containers."""
        return ""

    @mcp_tool()
    async def choices(self, c: Color, lit: Literal["a", "b"], u: int | str) -> str:
        """Enums, literals and unions."""
        return ""

    @mcp_tool()
    async def constrained(
        self,
        age: Annotated[int, Field(ge=0, le=150, description="Years")],
        code: Annotated[str, Field(min_length=2, max_length=4, pattern=r"^[A-Z]+$")],
    ) -> str:
        """Constraints."""
        return ""

    @mcp_tool()
    async def structured_in(self, person: Person, point: Point, movie: Movie) -> str:
        """Structured parameters."""
        return ""

    # -- outputs ---------------------------------------------------------
    @mcp_tool()
    async def out_pydantic(self) -> Person:
        """Pydantic return."""
        return Person(name="x")

    @mcp_tool()
    async def out_dataclass(self) -> Point:
        """Dataclass return."""
        return Point(1)

    @mcp_tool()
    async def out_typeddict(self) -> Movie:
        """TypedDict return."""
        return {"title": "t", "year": 1}

    @mcp_tool(structured_output=True)
    async def out_wrapped_scalar(self) -> int:
        """Forced wrapper."""
        return 1

    @mcp_tool(output_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}})
    async def out_user_dict(self) -> dict[str, Any]:
        """Explicit dict."""
        return {"ok": True}

    # -- the two deliberate changes -----------------------------------------
    @mcp_tool()
    async def binary_in(self, blob: bytes) -> str:
        """Bytes parameter."""
        return ""

    @mcp_tool()
    async def recursive_in(self, root: Node) -> str:
        """Recursive Pydantic model."""
        return ""


def snapshot() -> dict[str, dict[str, Any]]:
    """Return ``{tool: {"inputSchema": ..., "outputSchema": ...}}`` for every golden tool."""
    out: dict[str, dict[str, Any]] = {}
    for attr in sorted(dir(GoldenServer)):
        meta = getattr(getattr(GoldenServer, attr), MCP_TOOL_META, None)
        if meta is not None:
            out[meta.name] = {"inputSchema": meta.input_schema, "outputSchema": meta.output_schema}
    return out
