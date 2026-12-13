import { NextRequest, NextResponse } from "next/server";
import { DOC_VERSIONS, LATEST_DOC_VERSION, resolveVersion } from "@/lib/docs-server";
import { getDocSections } from "@/lib/docs-server";

/**
 * Documentation metadata for client-side consumers (search dialog).
 * The full markdown lives on the server; this route exposes the lightweight
 * map: sections, titles, descriptions and per-page headings — for one
 * documentation version at a time (`?version=0.4.0`, default latest).
 */

export const runtime = "nodejs";

export async function GET(request: NextRequest) {
  const requested = request.nextUrl.searchParams.get("version");
  const version = resolveVersion(requested ?? undefined);
  if (!version) {
    return NextResponse.json(
      {
        error: `Unknown documentation version '${requested}'`,
        versions: DOC_VERSIONS,
      },
      { status: 404 }
    );
  }
  const sections = getDocSections(version).map((section) => ({
    name: section.name,
    docs: section.docs.map((meta) => ({
      slug: meta.slug,
      title: meta.title,
      description: meta.description,
      headings: meta.headings.filter((h) => h.level === 2),
    })),
  }));
  return NextResponse.json({
    version,
    latest: LATEST_DOC_VERSION,
    versions: DOC_VERSIONS,
    sections,
    totalDocs: sections.reduce((count, section) => count + section.docs.length, 0),
  });
}
