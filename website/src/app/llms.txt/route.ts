import { NextResponse } from "next/server";
import { SITE } from "@/site.config";
import {
  DOC_VERSIONS,
  LATEST_DOC_VERSION,
  PROJECT_VERSION,
  getAllDocMetas,
} from "@/lib/docs-server";

/**
 * llms.txt — the LLM-discovery manifest for the documentation, generated
 * at request time so it always matches what the site serves. Points agents at
 * the versioned page URLs, the raw markdown endpoints and the MCP server.
 */

export const runtime = "nodejs";

// Prerendered at build time: the manifest is derived from the repository's
// documentation map, which is baked into the build. This also makes the
// route compatible with `output: export` (the GitHub Pages build).
export const dynamic = "force-static";

export function GET() {
  const lines: string[] = [];

  lines.push(`# ${SITE.name}`);
  lines.push("");
  const tagline = SITE.tagline.replace(/\.$/, "");
  lines.push(`> ${SITE.name} ${PROJECT_VERSION} — ${tagline}. ${SITE.description}`);
  lines.push("");
  lines.push(
    `Documentation URLs are versioned: /docs/<version>/<page>. The current version is ${LATEST_DOC_VERSION}. ` +
      "Every page is copyable as markdown — the raw source of each page lives at /api/docs/<version>/<page>.md (text/markdown)."
  );
  lines.push("");

  lines.push(`## Documentation pages (version ${LATEST_DOC_VERSION})`);
  lines.push("");
  for (const meta of getAllDocMetas(LATEST_DOC_VERSION)) {
    const href =
      meta.slug === "index"
        ? `/docs/${LATEST_DOC_VERSION}`
        : `/docs/${LATEST_DOC_VERSION}/${meta.slug}`;
    lines.push(`- [${meta.title}](${href}): ${meta.description}`);
  }
  lines.push("");

  lines.push("## Raw markdown");
  lines.push("");
  lines.push(
    `- Single page: /api/docs/${LATEST_DOC_VERSION}/<page>.md — Content-Type: text/markdown`
  );
  lines.push(
    `- Full bundle: /api/docs/${LATEST_DOC_VERSION}/bundle.md — every page of ${LATEST_DOC_VERSION} concatenated in reading order`
  );
  lines.push("");

  const archived = DOC_VERSIONS.filter((info) => info.status !== "latest");
  if (archived.length > 0) {
    lines.push("## Archived versions");
    lines.push("");
    for (const info of archived) {
      lines.push(
        `- ${info.version} (${info.title}, released ${info.released}): /docs/${info.version}/index — same raw pattern /api/docs/${info.version}/<page>.md`
      );
    }
    lines.push("");
  }

  lines.push("## MCP endpoint");
  lines.push("");
  lines.push(
    "- /api/mcp — Model Context Protocol server (Streamable HTTP, JSON-RPC 2.0 over POST, stateless, CORS enabled). " +
      "Tools: list_doc_versions, list_docs, get_doc, search_docs, get_quickstart, get_api_reference, get_changelog. " +
      `Resources: every documentation page of every version as ${SITE.mcpName}://docs/<version>/<slug> (text/markdown).`
  );
  lines.push("");

  return new NextResponse(`${lines.join("\n")}\n`, {
    status: 200,
    headers: {
      "Content-Type": "text/plain; charset=utf-8",
      "Cache-Control": "public, max-age=300, stale-while-revalidate=600",
    },
  });
}
