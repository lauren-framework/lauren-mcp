# Tool context

Any tool can ask for an `McpToolContext` by annotating a parameter with it. It is
injected per call and excluded from the JSON Schema, so clients never see it.

```python
from lauren_mcp import McpToolContext, mcp_tool


@mcp_tool()
async def process(self, path: str, ctx: McpToolContext) -> dict:
    """Process a directory."""
    ...
```

## Progress

```python
await ctx.report_progress(0, total=100, message="Starting")
for i, item in enumerate(items):
    await process(item)
    await ctx.report_progress(i + 1, total=len(items))
```

The client receives these through its `progress_handler`.

## Logging

`info`, `debug`, `warning`, `error`, `notice`, `critical` — and `log(level, message,
data)` for arbitrary MCP log levels from `debug` to `emergency`:

```python
await ctx.info("Search complete", {"count": len(results)})
await ctx.error("Index missing", {"path": path})
```

## Cancellation

`ctx.cancel_requested` is an `asyncio.Event`. Poll it between work units so a client's
`notifications/cancelled` stops long work:

```python
for chunk in chunks:
    if ctx.cancel_requested.is_set():
        return {"cancelled": True}
    await handle(chunk)
```

## Shared state from `@mcp_lifespan`

Whatever `@mcp_lifespan` yields is on `ctx.lifespan_context`:

```python
db = ctx.lifespan_context["db"]
```

## Sampling (ask the client's model)

A tool can ask the client to run an LLM completion — useful for summarising,
classifying or planning inside a tool:

```python
from lauren_mcp import CreateMessageParams, SamplingMessage, TextContent

response = await ctx.sample(
    [SamplingMessage(role="user", content=TextContent(text="Summarise:\n\n" + text))],
    max_tokens=512,
)
print(response.content)
```

`sample()` accepts `tools=` and `tool_choice=` for tool-aware sampling, and the client
may answer with a list of content blocks, which `CreateMessageResult` also parses.

## Elicitation (ask the user)

Form mode collects structured input from the user:

```python
from dataclasses import dataclass


@dataclass
class OrderChoice:
    sku: str
    quantity: int = 1


answer = await ctx.elicit("Which item?", OrderChoice)
```

URL mode sends the user to a browser flow instead:

```python
result = await ctx.elicit_url("Authorise access", "https://example.com/authorize?x=1")
```

URL mode requires the client to have declared `elicitation.url`; the server rejects it
otherwise with `-32021 MissingRequiredClientCapability`. The bundled clients declare
form mode by default and URL mode when constructed with `url_elicitation=True`.

## Multimodal results

Tools may return text, images, audio, embedded resources or links to resources:

```python
from lauren_mcp import ImageContent, ResourceLink


@mcp_tool()
async def thumbnail(self, name: str) -> ImageContent:
    """Return a thumbnail."""
    return ImageContent(data=base64.b64encode(png).decode(), mimeType="image/png")


@mcp_tool()
async def related(self, name: str) -> ResourceLink:
    """Point at a related resource without inlining it."""
    return ResourceLink(uri=f"file:///data/{name}.csv", name=name, size=2048)
```

Every content block can also carry `annotations` (audience, priority, lastModified).
