# lauren-mcp documentation website — bare-metal deployment image.
#
# Multi-stage build producing a small standalone Next.js server. The image
# runs the FULL application: SSR pages, the /api/mcp MCP endpoint and the
# /api/docs raw-markdown endpoints.
#
# IMPORTANT: build from the PROJECT ROOT (the directory containing
# website/ and docs/), so the documentation sources
# can be baked into the image:
#
#   docker build -f website/Dockerfile -t lauren-mcp-website .
#   docker run --rm -p 3000:3000 lauren-mcp-website
#   # open http://<host>:3000  (docs at /docs/0.7.0/..., MCP at /api/mcp)
#
# Configuration:
#   PORT      — the port the server listens on inside the container (3000)
#   HOSTNAME  — bind address (0.0.0.0 by default, so it is reachable off-host)
#
# Reverse-proxy tip (bare metal): terminate TLS at Caddy/nginx and forward
# to this container; a Caddyfile example ships next to this Dockerfile.

# --- deps: install with bun (the repository is bun-locked) ---
FROM oven/bun:1 AS deps
WORKDIR /app/website
COPY website/package.json website/bun.lock* ./
RUN bun install

# --- build: compile the standalone output with the docs baked in ---
FROM oven/bun:1 AS builder
WORKDIR /app
COPY --from=deps /app/website/node_modules ./website/node_modules
COPY website/ ./website/
# The app resolves these at request time (see docs-server.ts candidates) and
# next.config.ts declares them in outputFileTracingIncludes, so they ship
# inside the standalone bundle.
COPY docs/site/ ./website/repo-docs/
ENV NEXT_TELEMETRY_DISABLED=1
ENV NODE_ENV=production
WORKDIR /app/website
RUN bun run build

# --- run: minimal Node runtime with the standalone server ---
FROM node:22-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production
ENV PORT=3000
ENV HOSTNAME=0.0.0.0
RUN addgroup --system --gid 1001 nodejs \
  && adduser --system --uid 1001 nextjs

# `next build` (see package.json) already copies `.next/static` and `public`
# into `.next/standalone`; `outputFileTracingIncludes` (see next.config.ts)
# pulls `repo-docs` and `content` into the same bundle.
COPY --from=builder --chown=nextjs:nodejs /app/website/.next/standalone ./

USER nextjs
EXPOSE 3000
CMD ["node", "server.js"]
