import { NextRequest, NextResponse } from "next/server";
import { SITE } from "@/site.config";
import {
  DOC_VERSIONS,
  getDocBundle,
  getRawDoc,
  isValidSlug,
  resolveVersion,
} from "@/lib/docs-server";

/**
 * Raw markdown endpoints — the "copyable as markdown" source of every
 * documentation page:
 *
 *   GET /api/docs/<version>/<slug>       text/markdown page source
 *   GET /api/docs/<version>/<slug>.md    same (the .md suffix is optional)
 *   GET /api/docs/<version>/bundle.md    every page of the version, concatenated
 *   GET /api/docs/latest/<slug>.md       alias that resolves to the newest version
 *
 * Query parameters:
 *   ?download=1  -> Content-Disposition: attachment (saves the file)
 *
 * The response is exactly the file content that backs /docs/<version>/<slug>
 * — no HTML, no rewriting — so humans and agents copy the same markdown that
 * ships in the repository.
 */

export const runtime = "nodejs";

const CORS_HEADERS: Record<string, string> = {
  "Access-Control-Allow-Origin": "*",
};

function markdownResponse(
  body: string,
  filename: string,
  version: string,
  download: boolean
): NextResponse {
  return new NextResponse(body, {
    status: 200,
    headers: {
      "Content-Type": "text/markdown; charset=utf-8",
      "Content-Disposition": `${download ? "attachment" : "inline"}; filename="${filename}"`,
      "Cache-Control": "public, max-age=60, stale-while-revalidate=300",
      "X-Docs-Version": version,
      ...CORS_HEADERS,
    },
  });
}

function notFound(message: string, requested: string): NextResponse {
  return NextResponse.json(
    {
      error: message,
      requested,
      versions: DOC_VERSIONS.map((info) => ({
        version: info.version,
        status: info.status,
      })),
      hint: "GET /api/docs lists the metadata map; GET /api/docs/<version>/bundle.md returns every page concatenated.",
    },
    { status: 404, headers: CORS_HEADERS }
  );
}

export async function GET(
  request: NextRequest,
  context: { params: Promise<{ version: string; slug: string }> }
) {
  const { version: rawVersion, slug: rawSlug } = await context.params;
  const version = resolveVersion(rawVersion);
  if (!version) {
    return notFound(`Unknown documentation version '${rawVersion}'`, rawVersion);
  }
  const download = request.nextUrl.searchParams.get("download") === "1";
  const slug = rawSlug.replace(/\.md$/, "");

  if (slug === "bundle") {
    const bundle = getDocBundle(version);
    if (!bundle) {
      return notFound(`No documentation pages for version '${version}'`, rawVersion);
    }
    return markdownResponse(bundle, `${SITE.name}-docs-${version}.md`, version, download);
  }

  if (!isValidSlug(slug, version)) {
    return notFound(
      `Unknown documentation page '${slug}' in version ${version}`,
      `${version}/${rawSlug}`
    );
  }
  const raw = getRawDoc(slug, version);
  if (raw === null) {
    return notFound(
      `Documentation source for '${slug}' (${version}) is missing on disk`,
      `${version}/${rawSlug}`
    );
  }
  return markdownResponse(raw, `${slug}.md`, version, download);
}
