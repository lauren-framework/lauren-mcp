#!/usr/bin/env node
/**
 * Builds the website as a fully static export for GitHub Pages.
 *
 * What it does:
 * 1. Bakes the raw markdown of every documentation version (latest from
 *    docs/, archived versions from content/docs) into
 *    `public/api-data/<version>/<slug>.md` so the copy/download controls and
 *    raw-markdown links work without the server-side /api/docs routes.
 * 2. Temporarily moves `src/app/api` out of the build (route handlers cannot
 *    be statically exported) and runs `next build` with `PAGES_EXPORT=1`
 *    (see next.config.ts), then restores the routes.
 * 3. Removes the generated `public/api-data` afterwards — the files are
 *    already copied into `out/` by the export.
 *
 * Environment:
 * - NEXT_PUBLIC_BASE_PATH — the sub-path the site is served under (GitHub
 *   Pages project sites: "/<repo>"). Baked into client links.
 * - NEXT_PUBLIC_STATIC_ONLY — set to "1" automatically (client fallbacks
 *   switch to the baked static files).
 *
 * Output: `out/` (deploy that directory to GitHub Pages).
 */
import { execSync } from "node:child_process";
import {
  copyFileSync,
  cpSync,
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  rmSync,
} from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const website = resolve(here, "..");
const repoDocs = resolve(website, "..", "docs");
const content = join(website, "content", "docs");
const apiDir = join(website, "src", "app", "api");
const stash = join(website, ".pages-excluded-api");
const apiData = join(website, "public", "api-data");

// --- 1. Resolve versions (order in versions.json is newest first) ---
const versions = JSON.parse(
  readFileSync(join(website, "versions.json"), "utf8")
).map((entry) => entry.version);
if (versions.length === 0) throw new Error("no versions found in versions.json");
const latest = versions[0];
const archived = existsSync(content)
  ? readdirSync(content).filter((entry) => /^\d+(\.\d+)*([-+.][0-9A-Za-z.]+)?$/.test(entry))
  : [];

// --- 2. Bake raw markdown ---
rmSync(apiData, { recursive: true, force: true });
mkdirSync(join(apiData, latest), { recursive: true });
let baked = 0;
for (const file of readdirSync(repoDocs)) {
  if (!file.endsWith(".md")) continue;
  copyFileSync(join(repoDocs, file), join(apiData, latest, file));
  baked += 1;
}
for (const version of archived) {
  mkdirSync(join(apiData, version), { recursive: true });
  for (const file of readdirSync(join(content, version))) {
    if (!file.endsWith(".md")) continue;
    copyFileSync(join(content, version, file), join(apiData, version, file));
    baked += 1;
  }
}
console.log(`build-pages: baked ${baked} raw markdown files into public/api-data`);

// --- 3. Stash server routes and build the export ---
let stashed = false;
if (existsSync(apiDir)) {
  rmSync(stash, { recursive: true, force: true });
  cpSync(apiDir, stash, { recursive: true });
  rmSync(apiDir, { recursive: true, force: true });
  stashed = true;
  console.log("build-pages: server routes stashed for the static build");
}

try {
  const env = {
    ...process.env,
    PAGES_EXPORT: "1",
    NEXT_PUBLIC_STATIC_ONLY: "1",
    NEXT_TELEMETRY_DISABLED: "1",
  };
  execSync("bun run build:export", { cwd: website, env, stdio: "inherit" });
} finally {
  if (stashed) {
    rmSync(apiDir, { recursive: true, force: true });
    cpSync(stash, apiDir, { recursive: true });
    rmSync(stash, { recursive: true, force: true });
    console.log("build-pages: server routes restored");
  }
  rmSync(apiData, { recursive: true, force: true });
}

console.log("build-pages: static export written to out/");
