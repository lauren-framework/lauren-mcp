# Deploying the lauren-mcp website

This file tells a person **or another agent** how to build, check, deploy and maintain the
documentation website in `website/`. Everything here was written for this repository's layout;
commands marked *(untested)* have not been run against a live account.

```
docs/site/       the markdown the site renders (single source of truth for the latest version)
website/         the Next.js site (versioned docs, copy as markdown, MCP, contact form, legal pages)
netlify.toml     Netlify config (full server)
wrangler.jsonc   Cloudflare Workers config (static export)
deploy/wasmer/   Wasmer Edge config (static export)
```

## 1. Prerequisites

- Node 20+ and [bun](https://bun.sh) (or npm), git.
- Python 3.10+ for `website/scripts/release_docs.py`.
- For the mobile gate: `npx playwright install chromium` (once).
- The CLI of the host you deploy to, **already logged in** (`netlify login`, `wrangler login`,
  `wasmer login`) or its token in the environment for CI. Never commit tokens.

## 2. Before every deploy: run the gates

```bash
cd website
bun install
bun run typecheck
rm -rf repo-docs && mkdir repo-docs && cp -r ../docs/site/. repo-docs/
bun run build
(cd .next/standalone && PORT=3000 node server.js &)   # leave running
bun run check:mobile http://localhost:3000            # no horizontal overflow on phones; nav reachable; version tag + copy control on every doc page
bun run check:seo http://localhost:3000               # OG/Twitter tags, canonical, footer links, contact form, 404 noindex
python3 <skill>/scripts/validate_website.py ..        # static rules of the standard
```

All must pass. Do not weaken a gate to get green. `check:seo` prints **WARN** lines for the
placeholder logo and unreviewed legal pages: fix them before a public launch (sections 6 and 7).

## 3. Environment variables

All are optional; set them in the **server environment of the host**, never in a committed file.

| Variable | Secret? | Purpose |
| - | - | - |
| `RESEND_API_KEY`, `CONTACT_TO_EMAIL`, `CONTACT_FROM_EMAIL` | key: yes | Contact form delivery by email through Resend. All three needed. |
| `CONTACT_WEBHOOK_URL` | yes (URL is a credential) | Contact form delivery by JSON POST (Slack, Discord, Zapier, Formspree...). Used when the email trio is not complete. |
| `NEXT_PUBLIC_BASE_PATH` | no | Sub-path for static hosting under `/<repo>` (GitHub Pages project sites). Build-time. |

With neither contact method set, `/contact` shows a `mailto:` fallback instead of silently dropping
messages. Static targets (Cloudflare, Wasmer, GitHub Pages) have no server, so the form is replaced
by the `mailto:` link there by design.

Local development: `cp website/.env.example website/.env.local` and fill in what you need.

## 4. Choose a target

| | Netlify | Cloudflare Workers | Wasmer Edge | Docker |
| - | - | - | - | - |
| Serves | full site | static export | static export | full site |
| `/api/mcp`, `/api/docs`, `/api/contact` | yes | no | no | yes |
| Contact form | works if configured | mailto link | mailto link | works if configured |

Use Netlify or Docker when the MCP endpoint or the form must work. `node website/scripts/deploy.mjs
<netlify|cloudflare|wasmer> [--prod] [--dry-run]` wraps the commands below; run it with `--dry-run`
first and read the plan.

### Netlify (verified on a real site)

```bash
netlify login
netlify api listAccountsForUser | grep -E '"slug"|"name"'        # the account SLUG, not the team name
netlify sites:create --name lauren-mcp-docs --account-slug <slug>   # links this folder
# set variables from your shell, not typed inline:
netlify env:set CONTACT_WEBHOOK_URL "$CONTACT_WEBHOOK_URL"
netlify deploy --build --prod                                     # run from the repository root, ~2 min
```

- `sites:create` with the team *name* as `--account-slug` returns `404 Not Found`; use the slug.
- `publish` in `netlify.toml` is `.next`, because Netlify resolves it **relative to `base`**
  (`website/`). Writing `website/.next` there produces `website/website/.next` and fails with
  "Your publish directory was not found".
- Commit the `.netlify` line the CLI adds to `.gitignore`.

### Cloudflare Workers (static export, wrangler)

```bash
wrangler login            # CI: CLOUDFLARE_API_TOKEN + CLOUDFLARE_ACCOUNT_ID
node website/scripts/deploy.mjs cloudflare
```

`wrangler.jsonc` is an assets-only Worker serving `website/out`. `wrangler deploy --dry-run`
accepted it; a live deploy was *(untested)*. Custom domain: add
`"routes": [{ "pattern": "docs.example.com", "custom_domain": true }]` (the zone must be on the same
Cloudflare account).

### Wasmer Edge (static export, wasmer)

```bash
wasmer login              # CI: WASMER_TOKEN
node website/scripts/deploy.mjs wasmer     # builds, stages website/out into deploy/wasmer/public, runs `wasmer deploy`
```

*(untested)* — the layout mirrors Wasmer's official static-website template. The first run is
interactive and writes `deploy/wasmer/app.yaml`; commit it. For CI use
`wasmer deploy --non-interactive --app-name <name> --owner <namespace>`.

### Docker (any host)

```bash
docker build -f website/Dockerfile -t lauren-mcp-docs .
docker run --rm -p 3000:3000 -e CONTACT_WEBHOOK_URL lauren-mcp-docs
```

`website/Caddyfile` shows TLS termination in front of it.

## 5. Domain and TLS

Site URL in `website/src/site.config.ts`: `(not set yet: set it before launch)`. Keep `siteUrl` equal to the real public
origin: it drives canonical URLs, Open Graph URLs, `sitemap.xml` and `robots.txt`.

- **Netlify:** `netlify api updateSite --data '{"site_id":"<id>","body":{"custom_domain":"docs.example.com"}}'`.
  If the parent zone is on Netlify DNS the record is created for you; otherwise add a CNAME to
  `<site>.netlify.app`. The certificate can take a few minutes: poll with
  `curl -sI https://docs.example.com`, a certificate error (curl exit 60) right after attaching is
  normal.
- **Cloudflare / Wasmer:** see their sections; verify with `curl`.

## 6. Adding your logo

The scaffolder ships a **placeholder** monogram so the site is never logo-less. To use your own:

1. Replace `website/public/logo.svg` with your logo (SVG preferred; a square mark that reads at
   32×32, no text; keep the same filename, or change `logo.src` in `website/src/site.config.ts`
   if you use a PNG, e.g. `/logo.png`, 512×512 or larger).
2. Replace `website/src/app/icon.svg` (the favicon). For a PNG favicon delete `icon.svg` and add
   `icon.png` (at least 32×32; 512×512 recommended) in the same folder; also add
   `apple-icon.png` (180×180) for iOS.
3. Set `isPlaceholder: false` in `logo` in `website/src/site.config.ts`.
4. Optional, for a designed social card: delete the folder `website/src/app/og.png/` and put your
   image at `website/public/og.png` (exactly 1200×630, PNG, under 1 MB). Without it, a card with
   your site name, tagline and the monogram is generated at build time and served at `/og.png`.
5. Rebuild and run `bun run check:seo`: it must no longer print the placeholder-logo warning, and
   it fetches `/logo.svg`, the favicon and the OG image to prove they resolve.

The header and footer read `SITE.logo.src`; do not hard-code the path anywhere else.

## 7. Legal pages and contact details

`/terms-of-service`, `/privacy-policy`, `/info` and `/contact` are linked from the footer on every
page. The legal text in `website/src/lib/legal.ts` is a **draft** that describes what this site does
(contact form, hosting logs, theme preference). Before launch: edit it to match your real
practices, have a qualified person review it, set `legalReviewed: true` and update `effectiveDate` in
`site.config.ts`. Contact email in use: `hello@lauren-framework.dev`.

## 8. Verify the live site

```bash
SITE=https://docs.example.com
for p in / /info /terms-of-service /privacy-policy /contact /robots.txt /sitemap.xml /logo.svg \
         /docs/latest/getting-started; do printf '%s %s\n' "$(curl -sL -o /dev/null -w '%{http_code}' $SITE$p)" "$p"; done
curl -s $SITE/ | grep -o '<meta property="og:[a-z:]*" content="[^"]*"' | head      # Open Graph tags
curl -s -o /dev/null -w '%{http_code} %{content_type}\n' $SITE/og.png    # 200 image/png
curl -s $SITE/api/docs | head -c 200                                              # full-server targets only
curl -s -X POST $SITE/api/contact -H 'content-type: application/json' -d '{}' -w ' %{http_code}\n'   # 400 = validation works
bun run check:seo $SITE        # (from website/) the same checks, automated
bun run check:mobile $SITE     # full-server targets
```

Every line should be `200` (or `400` for the empty contact post). Preview a link card with the
platform's debugger (Facebook Sharing Debugger, LinkedIn Post Inspector, X card preview) after the
first deploy; they cache aggressively.

## 9. Releasing a new version

```bash
git tag v<old-version>                                  # tag the release you are freezing, BEFORE docs move on
# edit docs/ for the new version, update CHANGELOG.md
python3 website/scripts/release_docs.py <new-version> --title "What changed"
```

This freezes the old docs from their tag into `website/content/docs/<old>/`, marks it archived and
promotes the new version in `website/versions.json`. Re-run the gates, add a `CHANGELOG.md` entry, and
redeploy.

## 10. Rollback

- **Netlify:** Deploys tab → pick a previous deploy → *Publish deploy* (or `netlify api restoreSiteDeploy`).
- **Cloudflare:** `wrangler rollback`.
- **Wasmer:** `wasmer app version` lists versions *(untested)*.
- **Docker:** run the previous image tag.
- Always: `git revert` the change and redeploy so the repository matches production.

## 11. Troubleshooting

| Symptom | Cause / fix |
| - | - |
| `sites:create` → `404 Not Found` | Used the team name as `--account-slug`; use the slug from `listAccountsForUser` |
| Netlify: "publish directory was not found" | `publish` must be `.next` — it is relative to `base = "website"` |
| `check:mobile` / `check:seo` crash on "undefined" or find no pages | The server cannot see the docs: copy `docs/` to `website/repo-docs/` before `bun run build` |
| Link previews show no image | `siteUrl` empty or wrong; OG URLs must be absolute and public. Fix `site.config.ts`, redeploy, re-scrape |
| Contact form says "not configured" | Neither delivery method is set in the host's environment (section 3) |
| Page scrolls sideways on a phone | A grid/flex child lacks `min-w-0`; see the skill's `references/mobile.md`; `check:mobile` names the element |
| Styling fix not visible in `bun run dev` | The dev server can serve stale CSS; verify on a production build |
| `/api/*` is 404 on Cloudflare/Wasmer | Expected: static export. Use Netlify or Docker for MCP, `/api/docs` and the contact API |
