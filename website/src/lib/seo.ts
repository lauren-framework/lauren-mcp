/**
 * One way to build page metadata, so no page can forget an Open Graph field.
 *
 * Next.js REPLACES (not merges) `openGraph`/`twitter` when a page defines its own, so a page that
 * sets only `openGraph.title` loses `url`, `siteName` and the image. Every page therefore goes
 * through `buildMetadata`, and `scripts/check-seo.mjs` verifies the rendered tags.
 *
 * Client-safe: no node imports.
 */
import type { Metadata } from "next";
import { SITE } from "@/site.config";

/** Absolute base for relative OG/canonical URLs. Falls back to localhost so local builds work. */
export const SITE_ORIGIN = (SITE.siteUrl || "http://localhost:3000").replace(/\/$/, "");

/** The default card (`src/app/og.png/route.tsx`, or your own `public/og.png`). */
export const OG_IMAGE_PATH = "/og.png";
export const OG_IMAGE = { width: 1200, height: 630 } as const;

export interface PageSeo {
  /** Page title without the site suffix (the root layout template adds " · name"). */
  title: string;
  /** 50–160 characters reads best in link previews. */
  description: string;
  /** Path starting with "/", e.g. "/docs/1.0.0/getting-started". */
  path: string;
  /** "article" for doc pages, "website" otherwise. */
  type?: "website" | "article";
  /** Full social title when the page title already names the site (the home page). */
  fullTitle?: string;
  /** Keep the page out of search results (404s, archived duplicates, drafts). */
  noindex?: boolean;
  /** Canonical path when it differs from `path` (e.g. an archived page pointing at the latest). */
  canonicalPath?: string;
}

export function buildMetadata(seo: PageSeo): Metadata {
  const url = `${SITE_ORIGIN}${seo.canonicalPath ?? seo.path}`;
  const fullTitle = seo.fullTitle ?? `${seo.title} · ${SITE.name}`;
  const image = {
    url: `${SITE_ORIGIN}${OG_IMAGE_PATH}`,
    width: OG_IMAGE.width,
    height: OG_IMAGE.height,
    alt: `${SITE.name} — ${SITE.tagline}`,
  };
  return {
    title: seo.title,
    description: seo.description,
    alternates: { canonical: url },
    robots: seo.noindex ? { index: false, follow: true } : { index: true, follow: true },
    openGraph: {
      type: seo.type ?? "website",
      siteName: SITE.name,
      locale: "en_US",
      title: fullTitle,
      description: seo.description,
      url,
      images: [image],
    },
    twitter: {
      card: "summary_large_image",
      title: fullTitle,
      description: seo.description,
      images: [image.url],
    },
  };
}
