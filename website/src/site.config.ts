/**
 * Single place that describes the project this website documents.
 *
 * `scripts/scaffold_website.py` resolves the `{{...}}` tokens once; after that
 * this file is edited by hand. Everything user-visible that names the project
 * (header, footer, metadata, MCP server info, llms.txt) reads from here, so
 * re-branding the site never means grepping the components.
 *
 * Client-safe: no node imports.
 */
export const SITE = {
  /** Project name as users know it (package / crate / module / binary name). */
  name: "lauren-mcp",
  /** One line under the hero heading and in <title>. */
  tagline: "Expose any Lauren service as an MCP endpoint.",
  /** Longer description for metadata and llms.txt. */
  description: "Model Context Protocol server and client for the Lauren framework",
  /** GitHub repository URL, no trailing slash. */
  repoUrl: "https://github.com/lauren-framework/lauren-mcp",
  /** Who operates the site; named in the terms and privacy policy. */
  operator: "Lauren Framework",
  /** Where people reach a human. Shown on /contact and in the legal pages; the form's mailto fallback. */
  contactEmail: "hello@lauren-framework.dev",
  /** Date the legal pages took effect (YYYY-MM-DD). Update it when their text changes. */
  effectiveDate: "2026-12-13",
  /**
   * Flip to true only after a qualified person has reviewed the legal pages against what the
   * site really does. While false, the legal pages show a "draft" notice.
   */
  legalReviewed: false,
  /**
   * Logo shown in the header and footer. The scaffolder ships a PLACEHOLDER monogram; replace
   * `public/logo.svg` (and `src/app/icon.svg`, the favicon) with the real one and set
   * `isPlaceholder` to false. See DEPLOYMENT.md, "Adding your logo".
   */
  logo: { src: "/logo.svg", alt: "lauren-mcp logo", isPlaceholder: false },
  /** Canonical site URL, no trailing slash (used for llms.txt links). */
  siteUrl: "https://mcp.lauren.uvwx.ai",
  /** The one command a first-time visitor types to get the project. */
  installCommand: "uv add lauren-mcp",
  /** Fence language for the install command and code samples (sh, python, rust, go, ...). */
  language: "python",
  /** Where the markdown lives in the repository (shown as the page source). */
  docsDir: "docs/site",
  /** MCP server name; resource URIs are `<name>://docs/<version>/<slug>`. */
  mcpName: "lauren-mcp",
  /** Runtime / toolchain support shown as a badge, e.g. "Python >=3.11" or "Rust 1.80+". Empty hides it. */
  runtimeSupport: "Python 3.11+",
  /** Slugs used by the dedicated MCP tools; each falls back gracefully if absent. */
  slugs: {
    gettingStarted: "getting-started",
    apiReference: "api-reference",
    changelog: "changelog",
  },
  /** Home page feature cards. Replace with the project's real selling points. */
  features: [
    {
      title: "Any Lauren service, one decorator",
      body: "Put @mcp_tool() on a method of an @mcp_server class and the service becomes an MCP tool. Schemas come from type hints and docstrings; you write no protocol code.",
    },
    {
      title: "Three transports, one server",
      body: "WebSocket, HTTP+SSE and Streamable HTTP from the same class. Pick per deployment with transport=\"ws\", \"sse\", \"streamable\" or \"all\".",
    },
    {
      title: "Client and agent bridge",
      body: "McpServer.stdio/ws/http/streamable dial any MCP server, and McpToolBridge binds remote tools into a Lauren AI agent with one line each.",
    },
  ],
} as const;

/**
 * Markdown shown in the home page's quickstart panel. Replace the second block
 * with the project's real smallest working example; keep it to one screen.
 */
export const QUICKSTART_MD = `
\`\`\`sh
${SITE.installCommand}
\`\`\`

\`\`\`python
from lauren import LaurenFactory, module
from lauren_mcp import McpServerModule, mcp_server, mcp_tool


@mcp_server("/mcp")
class CounterServer:
    @mcp_tool()
    async def add(self, a: int, b: int) -> int:
        """Add two integers."""
        return a + b


@module(imports=[McpServerModule.for_root(CounterServer, transport="streamable")])
class App:
    pass


app = LaurenFactory.create(App)
# -> POST http://localhost:8000/mcp/
\`\`\`

Then follow [Getting started](/docs/latest/${SITE.slugs.gettingStarted}).
`;
