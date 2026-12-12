# Host compatibility profiles

Ten agent hosts, each with the file it reads, the key it expects and the transports it
accepts. `lmcp hosts` renders this table from `lauren_mcp._hosts`; `lmcp init --host
PROFILE` writes the host's file, and `lmcp init --all-hosts --out DIR` writes all of
them at once.

| id | Host | Top-level key | Config file | Transports | Resources | Prompts |
|---|---|---|---|---|---|---|
| `chatgpt` | ChatGPT (connectors) | *sheet, no file* | connector settings | streamable-http only | no | no |
| `claude-code` | Claude Code | `mcpServers` | `.mcp.json`, `~/.claude.json` | stdio, streamable-http, ws | yes | yes |
| `claude-desktop` | Claude Desktop | `mcpServers` | `{appdata}/Claude/claude_desktop_config.json` | stdio | yes | yes |
| `cline` | Cline | `mcpServers` | `~/.cline/data/settings/cline_mcp_settings.json` | stdio, streamable-http | yes | yes |
| `continue` | Continue | `mcpServers` (YAML) | `~/.continue/config.yaml` | stdio, streamable-http | yes | yes |
| `cursor` | Cursor | `mcpServers` | `~/.cursor/mcp.json`, `.cursor/mcp.json` | stdio, streamable-http, ws | yes | yes |
| `devin` | Devin | `mcpServers` | `.devin/mcp_config.json` | stdio, streamable-http | **not documented** | **not documented** |
| `gemini-cli` | Gemini CLI | `mcpServers` | `~/.gemini/settings.json` | stdio, streamable-http | yes | yes |
| `vscode` | VS Code (Copilot) | **`servers`** | `.vscode/mcp.json` | stdio, streamable-http | yes | yes |
| `zed` | Zed | **`context_servers`** | `.zed/settings.json` | stdio | yes | yes |

## What "no profile" changes

Nothing. `McpServerModule.for_root(...)` without `host_profile=` produces exactly the
capabilities it always did. A profile can only *subtract*:

```python
McpServerModule.for_root(Server, transport="streamable", host_profile="zed")
# zed supports resources and prompts, but not per-resource subscriptions,
# so ``resources.subscribe`` is not advertised.
```

That matters because advertising a capability a host lacks strands a user with a dead
URI, while degrading one it happens to support merely costs a nicer object. `devin`
and `chatgpt` are recorded as **not documented** upstream rather than "no", and are
treated as unsupported for that reason.

## Provisional rows

Some body shapes are evidenced (the key, the filename) but not the exact JSON inside
it. Those are marked `provisional` on the record and in `lmcp hosts --json`; they are
the rows most likely to need a correction, and a disagreement with a host's own docs
is a bug in this table.

## No profile for jetbrains

The landscape evidence marks the JetBrains client **[U]** (unverified), so there is
deliberately no profile: a guessed file path would be worse than no entry. Use
`lmcp init --host vscode` or hand-write the config from the host's own documentation.

## Fallbacks when a host lacks a capability

| Missing | What a tool author should do |
|---|---|
| `resources` | return the data as tool content instead of a `mem://` URI |
| `prompts` | expose the same template as a tool with a string argument |
| `resources/subscribe` | poll, or have the tool return a change token the host can re-check |
| `deferred_tools` | keep the tool count and descriptions inside `instructions_limit` / `description_limit` |
