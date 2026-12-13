#!/usr/bin/env node
/**
 * One entry point for the three supported deploy targets.
 *
 *   node scripts/deploy.mjs netlify    [--prod] [--dry-run]
 *   node scripts/deploy.mjs cloudflare [--dry-run]
 *   node scripts/deploy.mjs wasmer     [--dry-run]
 *
 * - netlify    full server (SSR + /api/mcp + /api/docs) via the Netlify CLI,
 *              run from the repository root so the root netlify.toml applies.
 * - cloudflare static export as an assets-only Worker via the Wrangler CLI
 *              (root wrangler.jsonc).
 * - wasmer     static export on Wasmer Edge via the Wasmer CLI; the export is
 *              staged into deploy/wasmer/public next to its Staticfile and
 *              settings/config.toml.
 *
 * `--dry-run` prints every command instead of running it, so the plan can be
 * reviewed (and tested) without credentials. Authentication is never handled
 * here: log in with `netlify login`, `wrangler login` or `wasmer login`, or
 * export NETLIFY_AUTH_TOKEN / CLOUDFLARE_API_TOKEN / WASMER_TOKEN in CI.
 */
import { spawnSync } from "node:child_process";
import { cpSync, existsSync, mkdirSync, rmSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const website = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const root = resolve(website, "..");
const [target, ...flags] = process.argv.slice(2);
const dry = flags.includes("--dry-run");
const prod = flags.includes("--prod");

function run(cmd, args, cwd) {
  const shown = `${cmd} ${args.join(" ")}`;
  console.log(`$ (cd ${cwd.replace(root, ".") || "."}) ${shown}`);
  if (dry) return;
  const result = spawnSync(cmd, args, { cwd, stdio: "inherit" });
  if (result.status !== 0) {
    console.error(`deploy: '${shown}' exited with ${result.status}`);
    process.exit(result.status ?? 1);
  }
}

function buildStatic() {
  run("node", ["scripts/build-pages.mjs"], website);
  if (!dry && !existsSync(join(website, "out", "index.html"))) {
    console.error("deploy: website/out/index.html is missing after build:pages");
    process.exit(1);
  }
}

switch (target) {
  case "netlify":
    run("netlify", ["deploy", "--build", ...(prod ? ["--prod"] : [])], root);
    break;
  case "cloudflare":
    buildStatic();
    run("wrangler", ["deploy"], root);
    break;
  case "wasmer": {
    buildStatic();
    const staged = join(root, "deploy", "wasmer", "public");
    console.log(`stage: website/out -> ${staged.replace(root, ".")}`);
    if (!dry) {
      rmSync(staged, { recursive: true, force: true });
      mkdirSync(staged, { recursive: true });
      cpSync(join(website, "out"), staged, { recursive: true });
    }
    run("wasmer", ["deploy"], join(root, "deploy", "wasmer"));
    break;
  }
  default:
    console.error("usage: deploy.mjs <netlify|cloudflare|wasmer> [--prod] [--dry-run]");
    process.exit(2);
}
