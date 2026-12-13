/**
 * JSON-LD structured data (schema.org).
 *
 * Search engines and answer engines (AEO) read this to decide what the site *is*:
 * a `SoftwareLibrary` published by an organisation, documented by a set of `TechArticle`s,
 * with a FAQ. It is emitted server-side in the root layout so every page carries it.
 *
 * No user input is interpolated — every value comes from `site.config.ts` — so the
 * `dangerouslySetInnerHTML` below cannot be used for injection.
 */
import { SITE } from "@/site.config";
import { LATEST_DOC_VERSION, PROJECT_VERSION } from "@/lib/docs-versions";
import { SITE_ORIGIN } from "@/lib/seo";

export interface JsonLdNode {
  "@context": string;
  "@type": string;
  [key: string]: unknown;
}

const ORG_ID = `${SITE_ORIGIN}/#organization`;
const LIB_ID = `${SITE_ORIGIN}/#software`;
const SITE_ID = `${SITE_ORIGIN}/#website`;

/** The `SoftwareSourceCode` / `SoftwareLibrary` node describing lauren-mcp itself. */
export function softwareLd(): JsonLdNode {
  return {
    "@context": "https://schema.org",
    "@type": "SoftwareLibrary",
    "@id": LIB_ID,
    name: SITE.name,
    description: SITE.description,
    url: SITE_ORIGIN,
    version: PROJECT_VERSION,
    programmingLanguage: "Python",
    runtimePlatform: SITE.runtimeSupport || "Python 3.11+",
    license: "https://opensource.org/licenses/MIT",
    codeRepository: SITE.repoUrl,
    installUrl: "https://pypi.org/project/lauren-mcp/",
    keywords: [
      "Model Context Protocol",
      "MCP server",
      "MCP client",
      "Python",
      "Lauren framework",
      "AI agent tools",
      "Streamable HTTP",
      "JSON-RPC",
    ],
    author: { "@id": ORG_ID },
    publisher: { "@id": ORG_ID },
    isPartOf: { "@id": SITE_ID },
  };
}

/** The site itself, so a search engine ties the pages to one entity. */
export function websiteLd(): JsonLdNode {
  return {
    "@context": "https://schema.org",
    "@type": "WebSite",
    "@id": SITE_ID,
    name: SITE.name,
    url: SITE_ORIGIN,
    description: SITE.description,
    publisher: { "@id": ORG_ID },
    inLanguage: "en",
  };
}

/** The publisher. `sameAs` is the one place to list canonical profiles. */
export function organizationLd(): JsonLdNode {
  return {
    "@context": "https://schema.org",
    "@type": "Organization",
    "@id": ORG_ID,
    name: SITE.operator,
    url: SITE.repoUrl,
    sameAs: [SITE.repoUrl],
  };
}

/** A documentation page, typed so answer engines treat it as technical writing. */
export function techArticleLd(input: {
  title: string;
  description: string;
  path: string;
  slug: string;
}): JsonLdNode {
  const url = `${SITE_ORIGIN}${input.path}`;
  return {
    "@context": "https://schema.org",
    "@type": "TechArticle",
    "@id": `${url}#article`,
    headline: input.title,
    description: input.description,
    url,
    mainEntityOfPage: { "@id": url },
    inLanguage: "en",
    isPartOf: { "@id": LIB_ID },
    about: { "@id": LIB_ID },
    author: { "@id": ORG_ID },
    publisher: { "@id": ORG_ID },
    version: LATEST_DOC_VERSION,
  };
}

/** A breadcrumb trail, so search results show the site hierarchy. */
export function breadcrumbLd(trail: { name: string; path: string }[]): JsonLdNode {
  return {
    "@context": "https://schema.org",
    "@type": "BreadcrumbList",
    itemListElement: trail.map((crumb, index) => ({
      "@type": "ListItem",
      position: index + 1,
      name: crumb.name,
      item: `${SITE_ORIGIN}${crumb.path}`,
    })),
  };
}

/** A FAQ block; pairs with the visible FAQ section on the home page. */
export function faqLd(items: { question: string; answer: string }[]): JsonLdNode {
  return {
    "@context": "https://schema.org",
    "@type": "FAQPage",
    mainEntity: items.map((item) => ({
      "@type": "Question",
      name: item.question,
      acceptedAnswer: { "@type": "Answer", text: item.answer },
    })),
  };
}
