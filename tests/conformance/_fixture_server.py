"""Fixture target: the entities the conformance scenarios expect.

``echo``, ``slow``, ``mem://note/1`` and ``summarise`` serve the repo-local
scenarios; their names are asserted by ``scenarios.toml`` -- do not rename.

The ``test_*`` / ``test://`` entities are the reference entities the official
suite's server scenarios look up by name (the upstream "everything server").
Without them most official scenarios fail for lack of a fixture rather than a
protocol defect, which would make the score meaningless.  Scenarios that need a
client round-trip (sampling, elicitation) or server-pushed notifications
(logging, progress) have no fixture here and are listed as such in
``official-expected-failures.yml``.

The ToolOutput-returning tools are deliberately *unannotated*: annotating them
``-> ToolOutput`` makes lauren-mcp derive an ``outputSchema`` and then reject
the result for lacking ``structuredContent``.  That is a real defect, recorded
in docs/reference/conformance.md; the fixture avoids it so that one defect does
not mask the protocol behaviour the official scenarios actually probe.
"""

from __future__ import annotations

import anyio

from lauren_mcp import CachePolicy, McpToolContext, mcp_prompt, mcp_resource, mcp_server, mcp_tool
from lauren_mcp._types import BlobResource, ToolOutput
from lauren_mcp.server import mcp_completion

# 1x1 transparent PNG and a minimal silent WAV, base64.
_PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
    "YPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)
_WAV = "UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YQAAAAA="


@mcp_server("/mcp", cache=CachePolicy(ttl_ms=60_000, scope="public"))
class ConformanceServer:
    """Server under test for the conformance scenarios."""

    # -- repo-local fixture ------------------------------------------------

    @mcp_tool()
    async def echo(self, text: str) -> str:
        """Return *text* unchanged."""
        return text

    @mcp_tool()
    async def slow(self, seconds: float = 30.0) -> str:
        """Sleep, so a cancellation scenario has something to cancel."""
        await anyio.sleep(seconds)
        return "slept"

    @mcp_tool(task=True)
    async def task_echo(self, text: str = "x") -> str:
        """A task-capable tool: a handle only when the peer sends ``params.task``."""
        return text

    @mcp_tool()
    async def confirm_booking(self, destination: str, ctx: McpToolContext) -> str:
        """Ask the user to confirm (multi round-trip request on a modern peer)."""
        answer = await ctx.request_input(
            key="confirm",
            message=f"Confirm booking to {destination}?",
            schema={
                "type": "object",
                "properties": {"confirm": {"type": "boolean"}},
                "required": ["confirm"],
            },
        )
        return f"booked {destination}" if answer["confirm"] else "not booked"

    @mcp_tool()
    async def survey(self, ctx: McpToolContext) -> str:
        """Ask two questions in one round trip (multi-question input_required)."""
        answers = await ctx.request_inputs(
            [
                {
                    "key": "name",
                    "message": "Name?",
                    "schema": {
                        "type": "object",
                        "properties": {"v": {"type": "string"}},
                        "required": ["v"],
                    },
                },
                {
                    "key": "city",
                    "message": "City?",
                    "schema": {
                        "type": "object",
                        "properties": {"v": {"type": "string"}},
                        "required": ["v"],
                    },
                },
            ]
        )
        return "|".join(a["v"] for a in answers)

    @mcp_resource("mem://note/1")
    async def note(self) -> str:
        """A fixed text resource."""
        return "conformance"

    @mcp_prompt()
    async def summarise(self, text: str) -> str:
        """A one-argument prompt."""
        return f"Summarise: {text}"

    # -- official-suite reference entities ---------------------------------

    @mcp_tool()
    async def test_simple_text(self) -> str:
        """Returns a fixed text string."""
        return "This is a simple text response for testing."

    @mcp_tool()
    async def test_image_content(self):
        """Returns a fixed image."""
        return ToolOutput(content=[{"type": "image", "data": _PNG, "mimeType": "image/png"}])

    @mcp_tool()
    async def test_audio_content(self):
        """Returns a fixed audio clip."""
        return ToolOutput(content=[{"type": "audio", "data": _WAV, "mimeType": "audio/wav"}])

    @mcp_tool()
    async def test_embedded_resource(self):
        """Returns an embedded resource."""
        return ToolOutput(
            content=[
                {
                    "type": "resource",
                    "resource": {
                        "uri": "test://embedded-resource",
                        "mimeType": "text/plain",
                        "text": "This is an embedded resource content.",
                    },
                }
            ]
        )

    @mcp_tool()
    async def test_multiple_content_types(self):
        """Returns text, image and resource content in one result."""
        return ToolOutput(
            content=[
                {"type": "text", "text": "Multiple content types test:"},
                {"type": "image", "data": _PNG, "mimeType": "image/png"},
                {
                    "type": "resource",
                    "resource": {
                        "uri": "test://mixed-content-resource",
                        "mimeType": "application/json",
                        "text": '{"test": "data", "value": 123}',
                    },
                },
            ]
        )

    @mcp_tool()
    async def test_error_handling(self) -> str:
        """Always raises, so the result must carry isError."""
        raise RuntimeError("This tool intentionally returns an error for testing")

    @mcp_resource("test://static-text")
    async def static_text(self) -> str:
        """A static text resource."""
        return "This is the content of the static text resource."

    @mcp_resource("test://static-binary", mime_type="image/png")
    async def static_binary(self) -> BlobResource:
        """A static binary resource."""
        import base64

        return BlobResource(data=base64.b64decode(_PNG), mime_type="image/png")

    @mcp_resource("test://template/{id}/data")
    async def template_data(self, id: str) -> str:
        """A templated resource."""
        return f'{{"id": "{id}", "templateTest": true, "data": "Data for ID: {id}"}}'

    @mcp_prompt()
    async def test_simple_prompt(self) -> str:
        """A prompt without arguments."""
        return "This is a simple prompt for testing."

    @mcp_prompt()
    async def test_prompt_with_arguments(self, arg1: str, arg2: str) -> str:
        """A prompt with two arguments.

        Args:
            arg1: First test argument.
            arg2: Second test argument.
        """
        return f"Prompt with arguments: arg1='{arg1}', arg2='{arg2}'"

    @mcp_completion("test_prompt_with_arguments", "arg1")
    async def complete_arg1(self, partial: str) -> list[str]:
        """Completions for ``arg1``."""
        return [v for v in ("paris", "park", "pariss") if v.startswith(partial)]

    @mcp_prompt()
    async def test_prompt_with_embedded_resource(self, resourceUri: str) -> dict:  # type: ignore[type-arg]
        """A prompt embedding a resource.

        Args:
            resourceUri: URI of the resource to embed.
        """
        return {
            "messages": [
                {
                    "role": "user",
                    "content": {
                        "type": "resource",
                        "resource": {
                            "uri": resourceUri,
                            "mimeType": "text/plain",
                            "text": "Embedded resource content for testing.",
                        },
                    },
                },
                {
                    "role": "user",
                    "content": {
                        "type": "text",
                        "text": "Please process the embedded resource above.",
                    },
                },
            ]
        }

    @mcp_prompt()
    async def test_prompt_with_image(self) -> dict:  # type: ignore[type-arg]
        """A prompt carrying an image."""
        return {
            "messages": [
                {
                    "role": "user",
                    "content": {"type": "image", "data": _PNG, "mimeType": "image/png"},
                },
                {
                    "role": "user",
                    "content": {"type": "text", "text": "Please analyze the image above."},
                },
            ]
        }
