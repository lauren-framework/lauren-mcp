/**
 * The FAQ shown on the home page and mirrored into `FAQPage` structured data.
 *
 * One source, two renderings: the visible block (for people and for answer engines that
 * read the DOM) and the JSON-LD in `page.tsx` (for engines that read structured data).
 * Keep answers short and self-contained — they are quoted out of context.
 */
export const FAQ_ITEMS = [
  {
    question: "What is lauren-mcp?",
    answer:
      "lauren-mcp is a Model Context Protocol (MCP) server and client library for the Lauren Python web framework. It exposes any Lauren service as MCP tools, resources and prompts, and connects to any MCP server from Python.",
  },
  {
    question: "Which MCP protocol versions does it support?",
    answer:
      "It negotiates 2025-11-25 (latest), 2025-06-18, 2025-03-26 and 2024-11-05. The server answers an unsupported version with -32022 UnsupportedProtocolVersion and lists the versions it speaks.",
  },
  {
    question: "Which transports are available?",
    answer:
      "Three: WebSocket at /mcp/ws, HTTP+SSE at /mcp/sse, and Streamable HTTP at /mcp/. One server class serves all three; pick per deployment with transport=\"ws\", \"sse\", \"streamable\", \"both\" or \"all\".",
  },
  {
    question: "Do I have to write JSON Schemas for my tools?",
    answer:
      "No. Schemas for parameters and for the result are generated from your type hints, and tool descriptions come from the docstring. Google, Sphinx and NumPy docstring styles all parse.",
  },
  {
    question: "Does it support long-running tool calls?",
    answer:
      "Yes. A tool declared task=True can be invoked as an MCP task: the client sends params.task, receives a task handle, and polls tasks/get until the payload is ready with tasks/result. Task TTLs are enforced.",
  },
  {
    question: "Can a tool call the client's model, or ask the user a question?",
    answer:
      "Both. McpToolContext.sample() runs a sampling completion on the client's model, and elicit() collects structured input from the user while elicit_url() sends them to a browser flow.",
  },
  {
    question: "How is it installed?",
    answer:
      "uv add lauren-mcp, or pip install lauren-mcp. It needs Python 3.11+ and lauren 1.6.0+. Optional extras add the WebSocket and HTTP clients, the lmcp CLI, and OpenTelemetry tracing.",
  },
  {
    question: "Does it integrate with Lauren's dependency injection?",
    answer:
      "Yes. An @mcp_server class is a Lauren injectable singleton, so constructor dependencies are injected, guards resolve from the container, and a guard returning false rejects the call as FORBIDDEN.",
  },
] as const;
