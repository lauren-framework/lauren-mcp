import { NextResponse } from "next/server";
import { SITE } from "@/site.config";
import {
  LATEST_DOC_VERSION,
  PROJECT_VERSION,
  getAllDocMetas,
  getDoc,
} from "@/lib/docs-server";

/**
 * llms-full.txt — the whole documentation set as one plain-text document.
 *
 * Answer engines (and coding agents) prefer one file they can read end to end over
 * crawling every page. It is generated from the same markdown the pages render, so it
 * cannot drift. Deliberately no HTML: headings, prose and fenced code only.
 */

export const runtime = "nodejs";
export const dynamic = "force-static";

export function GET() {
  const parts: string[] = [];

  parts.push(`# ${SITE.name}`);
  parts.push("");
  parts.push(`${SITE.description}`);
  parts.push("");
  parts.push(`Version: ${PROJECT_VERSION}`);
  parts.push(`Repository: ${SITE.repoUrl}`);
  parts.push(`Install: ${SITE.installCommand}`);
  parts.push(`Runtime: ${SITE.runtimeSupport}`);
  parts.push("");

  for (const meta of getAllDocMetas(LATEST_DOC_VERSION)) {
    const doc = getDoc(meta.slug, LATEST_DOC_VERSION);
    if (!doc) continue;
    parts.push("-".repeat(78));
    parts.push(`# ${doc.title}`);
    parts.push(`<!-- ${SITE.docsDir}/${meta.slug}.md -->`);
    parts.push("");
    // The page content minus its own h1, which the block above already carries.
    parts.push(doc.content.replace(/^#\s+.+\n+/, "").trim());
    parts.push("");
  }

  return new NextResponse(parts.join("\n"), {
    status: 200,
    headers: {
      "Content-Type": "text/plain; charset=utf-8",
      "Cache-Control": "public, max-age=300, stale-while-revalidate=600",
    },
  });
}
