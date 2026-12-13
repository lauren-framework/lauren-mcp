import type { NextConfig } from "next";

/**
 * Build modes:
 *
 * - default (`next build`): standalone Node output, used by Docker and
 *   Netlify, with the /api/mcp and /api/docs server routes intact.
 * - `PAGES_EXPORT=1` (via `scripts/build-pages.mjs`): a fully static export
 *   for GitHub Pages, Cloudflare Workers static assets and Wasmer Edge. The
 *   server routes are removed from that build and the raw markdown is baked
 *   into /api-data static files. Set NEXT_PUBLIC_BASE_PATH when the site is
 *   served from a sub-path.
 */
const isStaticExport = process.env.PAGES_EXPORT === "1";

const nextConfig: NextConfig = {
  output: isStaticExport ? "export" : "standalone",
  basePath: process.env.NEXT_PUBLIC_BASE_PATH || undefined,
  images: { unoptimized: true },
  // The docs are read from disk at request time. Bundled deployments copy
  // them into the app directory (repo-docs); this ships them with the bundle.
  outputFileTracingIncludes: {
    "/**": ["./repo-docs/**", "./content/**"],
  },
  reactStrictMode: true,
};

export default nextConfig;
