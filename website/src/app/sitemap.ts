import type { MetadataRoute } from "next";
import { LATEST_DOC_VERSION, listDocSlugs } from "@/lib/docs-server";
import { getVersionInfo } from "@/lib/docs-versions";
import { SITE_ORIGIN } from "@/lib/seo";

export const dynamic = "force-static";

/**
 * Public pages only: the home page, the four footer pages, and the LATEST version's docs. Archived
 * versions stay reachable (and canonicalise to the live page) but are not advertised.
 */
export default function sitemap(): MetadataRoute.Sitemap {
  const released = getVersionInfo(LATEST_DOC_VERSION)?.released;
  const lastModified = released ? new Date(released) : undefined;
  const url = (path: string) => `${SITE_ORIGIN}${path}`;

  const fixed = ["/", "/info", "/contact", "/terms-of-service", "/privacy-policy"].map((path) => ({
    url: url(path),
    lastModified,
    changeFrequency: "monthly" as const,
    priority: path === "/" ? 1 : 0.4,
  }));

  const docs = listDocSlugs(LATEST_DOC_VERSION).map((slug) => ({
    url: url(slug === "index" ? `/docs/${LATEST_DOC_VERSION}` : `/docs/${LATEST_DOC_VERSION}/${slug}`),
    lastModified,
    changeFrequency: "weekly" as const,
    priority: slug === "index" ? 0.9 : 0.7,
  }));

  // Machine-readable surfaces (llms.txt, llms-full.txt, raw markdown) are advertised
  // from /llms.txt and robots.txt, not here: a sitemap lists indexable HTML pages, and
  // the SEO gate rightly treats every entry as one.
  return [...fixed, ...docs];
}
