# Changelog

All notable changes to the `lauren-mcp` website.

## [Unreleased]

### Added

- The site itself: Next.js 16 (App Router), Tailwind CSS, TanStack Query, shadcn/Radix
  primitives, version-tagged docs under `/docs/<version>/…`, copy-as-markdown on every
  page, and an MCP endpoint at `/api/mcp` that serves the same docs to agents.
- Home page sections: hero, three real feature cards, quickstart, MCP endpoint,
  transport board and decorator table (adapted from CPNUI blocks), and an FAQ.
- `docs/site/` — seven pages written from the repository README and source: overview,
  getting started, server, client, tool context, CLI and API reference.

### SEO / AEO

- JSON-LD structured data: `Organization`, `WebSite`, `SoftwareLibrary` site-wide,
  `TechArticle` + `BreadcrumbList` per doc page, and `FAQPage` for the home FAQ.
- `robots.txt` allows named answer engines (GPTBot, ClaudeBot, OAI-SearchBot,
  PerplexityBot, Google-Extended, …) explicitly, not just via `*`.
- `llms.txt` and a new `llms-full.txt` (whole documentation set in one plain-text file).
- Metadata gains `keywords`, `category`, `creator` and `publisher`.
- Open Graph card regenerated in the site's dark/green palette.

### Fixed

- Doc descriptions were empty for every page whose h1 was followed straight by a
  section heading; the parser now skips headings and reads the first prose paragraph.
- Mobile nav closed via a `setState`-in-effect; it is now derived from the pathname.
- `use-mobile` read the media query in an effect; it now initialises from `matchMedia`
  and syncs through the MediaQueryList event.
