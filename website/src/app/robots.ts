import type { MetadataRoute } from "next";
import { SITE_ORIGIN } from "@/lib/seo";

export const dynamic = "force-static";

/**
 * Crawl policy.
 *
 * Answer engines (ChatGPT, Claude, Perplexity, Gemini) and search engines are treated
 * differently on purpose: the docs exist to be quoted, so the retrieval bots are
 * explicitly allowed rather than left to a blanket `*` rule that some of them ignore.
 * Internal API routes stay out of the index.
 */
export default function robots(): MetadataRoute.Robots {
  const disallow = ["/api/"];

  return {
    rules: [
      // Search engines.
      { userAgent: "Googlebot", allow: "/", disallow },
      { userAgent: "Bingbot", allow: "/", disallow },
      { userAgent: "DuckDuckBot", allow: "/", disallow },

      // Answer engines and AI assistants: allowed, because being cited is the point.
      { userAgent: "GPTBot", allow: "/", disallow },
      { userAgent: "OAI-SearchBot", allow: "/", disallow },
      { userAgent: "ChatGPT-User", allow: "/", disallow },
      { userAgent: "ClaudeBot", allow: "/", disallow },
      { userAgent: "Claude-User", allow: "/", disallow },
      { userAgent: "PerplexityBot", allow: "/", disallow },
      { userAgent: "Perplexity-User", allow: "/", disallow },
      { userAgent: "Google-Extended", allow: "/", disallow },
      { userAgent: "Applebot-Extended", allow: "/", disallow },
      { userAgent: "cohere-ai", allow: "/", disallow },

      // Everyone else: the public pages.
      { userAgent: "*", allow: "/", disallow },
    ],
    sitemap: `${SITE_ORIGIN}/sitemap.xml`,
    host: SITE_ORIGIN,
  };
}
