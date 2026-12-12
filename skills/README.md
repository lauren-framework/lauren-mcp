# Lauren MCP Skills

Skills are self-contained, copy-paste-ready guides for the most common `lauren-mcp`
tasks. Each skill lives in its own directory and contains a `SKILL.md` file.

| Skill | Directory | Description |
|---|---|---|
| Using MCP Server | `using-mcp-server/` | Expose a Lauren service with `@mcp_server` and `@mcp_tool` |
| Using MCP Client | `using-mcp-client/` | Connect to a remote MCP server over stdio, WebSocket, or HTTP+SSE |
| MCP Agent Tools | `mcp-agent-tools/` | Wire MCP server tools into a Lauren `AgentModule` |
| MCP Testing | `mcp-testing/` | Test MCP servers with the echo server pattern and protocol mocks |
| MCP Transport Internals | `mcp-transport-internals/` | Understand `McpDispatcher`, `SseSessionStore`, and base client internals |
| MCP Context | `mcp-context/` | `McpToolContext`: progress, logging, sampling, elicitation and MRTR |
| MCP Composition | `mcp-composition/` | Mount servers and proxy remote ones behind one endpoint |
| Per-Tool Decorators | `mcp-per-tool-decorators/` | Guards, interceptors and exception handlers on a single tool |

Every skill targets `lauren-mcp` 2.0.0 and the `2026-07-28` protocol era where it
differs from `2025-11-25`. Each `SKILL.md` is standalone: read it, copy the example,
and it works against the current source.
