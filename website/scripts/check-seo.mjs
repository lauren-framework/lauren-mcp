#!/usr/bin/env node
/**
 * SEO / legal-pages gate. Fetches the RENDERED site (so it checks what crawlers and link previews
 * actually see) and exits 1 on any violation:
 *
 *   node scripts/check-seo.mjs [base-url]       (default http://localhost:3000)
 *
 * Works against the server build and a static export (`npx serve website/out`); the contact API
 * check is skipped when the host has no /api/contact.
 *
 * Pages checked: every URL in /sitemap.xml plus the four footer pages. For each page:
 *   - 200 and HTML; non-empty <title>, meta description, <link rel="canonical">;
 *   - Open Graph: og:title, og:description, og:url, og:type, og:site_name, og:image;
 *   - Twitter: twitter:card, twitter:title, twitter:description, twitter:image;
 *   - og:url equals the canonical URL; og:image resolves to a real image (200, image/*);
 *   - the footer links to /terms-of-service, /privacy-policy, /info and /contact.
 * Plus: top-level page titles are unique; the legal pages contain no unresolved placeholders; the
 * contact page has name/email/message fields and a hidden honeypot; /robots.txt and /sitemap.xml
 * exist; the 404 page is noindex; the logo and favicon resolve. A placeholder logo is a WARNING
 * (printed, not failed) so a real launch cannot miss it.
 */
const base = (process.argv[2] ?? "http://localhost:3000").replace(/\/$/, "");
const FOOTER = ["/terms-of-service", "/privacy-policy", "/info", "/contact"];
const failures = [];
const warnings = [];
const fail = (m) => {
  failures.push(m);
  console.error(`FAIL ${m}`);
};

const get = async (path, init) => {
  const res = await fetch(path.startsWith("http") ? path : base + path, { redirect: "follow", ...init });
  return { res, text: init?.method === "HEAD" ? "" : await res.text() };
};

/** Meta tag content by attribute (name|property), tolerant of attribute order and quotes. */
function meta(html, key) {
  for (const tag of html.match(/<meta\b[^>]*>/gi) ?? []) {
    const k = /(?:name|property)=["']([^"']+)["']/i.exec(tag)?.[1];
    if (k === key) return /content=["']([^"']*)["']/i.exec(tag)?.[1] ?? "";
  }
  return null;
}
const decode = (s) => s.replace(/&amp;/g, "&").replace(/&quot;/g, '"').replace(/&#x27;/g, "'").replace(/&lt;/g, "<").replace(/&gt;/g, ">");
const canonical = (html) => {
  for (const tag of html.match(/<link\b[^>]*>/gi) ?? []) {
    if (/rel=["']canonical["']/i.test(tag)) return /href=["']([^"']+)["']/i.exec(tag)?.[1] ?? null;
  }
  return null;
};
/** Map an absolute URL from the page onto the host under test (the site URL may differ from base). */
const local = (url) => {
  try {
    const u = new URL(url, base);
    return base + u.pathname + u.search;
  } catch {
    return url;
  }
};

// --- which pages ---------------------------------------------------------------------------------
let paths = new Set(FOOTER.concat(["/"]));
{
  const { res, text } = await get("/sitemap.xml");
  if (!res.ok) fail(`/sitemap.xml -> ${res.status}`);
  for (const m of text.matchAll(/<loc>([^<]+)<\/loc>/g)) paths.add(new URL(m[1]).pathname);
}
{
  const { res, text } = await get("/robots.txt");
  if (!res.ok) fail(`/robots.txt -> ${res.status}`);
  else if (!/sitemap:/i.test(text)) fail("/robots.txt does not point at the sitemap");
}

const titles = new Map();
const imagesChecked = new Set();
let placeholderLogo = false;

for (const path of [...paths].sort()) {
  const { res, text: html } = await get(path);
  if (!res.ok) {
    fail(`${path}: HTTP ${res.status}`);
    continue;
  }
  const title = decode(/<title[^>]*>([^<]*)<\/title>/i.exec(html)?.[1] ?? "").trim();
  if (!title) fail(`${path}: empty <title>`);
  const description = meta(html, "description");
  if (!description?.trim()) fail(`${path}: missing meta description`);
  const canon = canonical(html);
  if (!canon) fail(`${path}: missing <link rel="canonical">`);

  for (const key of [
    "og:title", "og:description", "og:url", "og:type", "og:site_name", "og:image",
    "twitter:card", "twitter:title", "twitter:description", "twitter:image",
  ]) {
    if (!meta(html, key)?.trim()) fail(`${path}: missing ${key}`);
  }
  const ogUrl = meta(html, "og:url");
  if (ogUrl && canon && new URL(ogUrl).pathname !== new URL(canon).pathname) {
    fail(`${path}: og:url (${ogUrl}) differs from canonical (${canon})`);
  }
  const image = meta(html, "og:image");
  if (image && !imagesChecked.has(image)) {
    imagesChecked.add(image);
    const img = await fetch(local(image));
    const type = img.headers.get("content-type") ?? "";
    if (!img.ok || !type.startsWith("image/")) fail(`${path}: og:image ${image} -> ${img.status} ${type}`);
  }
  if (meta(html, "twitter:card") && !/summary/.test(meta(html, "twitter:card"))) {
    fail(`${path}: twitter:card should be summary or summary_large_image`);
  }
  for (const href of FOOTER) {
    if (!new RegExp(`href=["']${href}/?["']`).test(html)) fail(`${path}: footer does not link to ${href}`);
  }
  if (!/rel=["'](?:shortcut )?icon["']/i.test(html)) fail(`${path}: no favicon <link rel="icon">`);

  const top = path.split("/").filter(Boolean).length <= 1;
  if (top && title) {
    if (titles.has(title)) fail(`${path}: title "${title}" duplicates ${titles.get(title)}`);
    titles.set(title, path);
  }
  if (["/terms-of-service", "/privacy-policy", "/info", "/contact"].includes(path)) {
    const body = html.replace(/<script[\s\S]*?<\/script>/gi, "");
    for (const bad of [/\{\{\w+\}\}/, /\bTODO\b/, /lorem ipsum/i, /\[placeholder/i, /undefined/]) {
      if (bad.test(body)) fail(`${path}: contains placeholder text matching ${bad}`);
    }
  }
}

// --- contact page and endpoint --------------------------------------------------------------------
{
  const post = await fetch(base + "/api/contact", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ name: "", email: "not-an-email", message: "x" }),
  });
  const staticHost = post.status === 404 || post.status === 405;
  const { res, text } = await get("/contact");
  if (res.ok && staticHost) {
    // No server: the form is replaced by a mailto link, never by a dead form.
    console.log("contact API: skipped (static host, no /api/contact); expecting the mailto fallback");
    if (!/href=["']mailto:[^"']+["']/i.test(text)) fail("/contact: static host but no mailto: fallback link");
  } else if (res.ok) {
    for (const field of ["name", "email", "message"]) {
      if (!new RegExp(`<(?:input|textarea)[^>]*name=["']${field}["']`, "i").test(text)) {
        fail(`/contact: form has no "${field}" field`);
      }
    }
    if (!/name=["']website["'][^>]*tabindex=["']-1["']|tabindex=["']-1["'][^>]*name=["']website["']/i.test(text)) {
      fail('/contact: no hidden honeypot field (name="website", tabindex=-1)');
    }
    if (post.status !== 400) fail(`POST /api/contact with an invalid body returned ${post.status}, expected 400`);
  }
}

// --- 404 is noindex ---------------------------------------------------------------------------------
{
  const { res, text } = await get("/this-page-does-not-exist-seo-gate");
  if (res.status !== 404) fail(`unknown path returned ${res.status}, expected 404`);
  else if (!/noindex/i.test(meta(text, "robots") ?? "")) fail("the 404 page is not <meta robots noindex>");
}

// --- logo ------------------------------------------------------------------------------------------
for (const path of ["/logo.svg", "/icon.svg"]) {
  const r = await fetch(base + path);
  if (!r.ok) {
    if (path === "/logo.svg") fail(`/logo.svg -> ${r.status} (add your logo, see DEPLOYMENT.md)`);
    continue;
  }
  if (/data-placeholder-logo/.test(await r.text())) placeholderLogo = true;
}
if (placeholderLogo) {
  warnings.push("the PLACEHOLDER logo is still in use: replace public/logo.svg and src/app/icon.svg (DEPLOYMENT.md, \"Adding your logo\")");
}
{
  const { text } = await get("/privacy-policy");
  if (/not yet been reviewed/i.test(text)) {
    warnings.push("legal pages still show the draft notice: have them reviewed, then set legalReviewed: true in site.config.ts");
  }
}

for (const w of warnings) console.warn(`WARN ${w}`);
if (failures.length) {
  console.error(`\nseo gate: ${failures.length} failure(s)`);
  process.exit(1);
}
console.log(`seo gate: OK (${paths.size} pages: OG + Twitter tags, canonical, footer links, contact form, 404 noindex)`);
