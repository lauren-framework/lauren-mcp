/**
 * Server-only module: reads repository markdown from disk with node fs.
 * Never import this from a client component.
 *
 * - The **latest** version renders `docs/*.md` at request time. The markdown
 *   next to the code is the single source of truth, so the site cannot drift
 *   from the repository.
 * - **Archived** versions render frozen snapshots under
 *   `website/content/docs/<version>/`, written by `scripts/release_docs.py`.
 *   They never change.
 *
 * Navigation is data, not code: each docs directory may hold a `_nav.json`
 *
 *     [{ "name": "Start here", "docs": [{ "slug": "index", "title": "Overview" }] }]
 *
 * Because it lives next to the pages, a frozen snapshot keeps the navigation
 * it shipped with. With no `_nav.json`, every `*.md` is listed alphabetically
 * (`index` first). Pages missing from `_nav.json` are appended under "More"
 * so a forgotten entry never makes a page unreachable.
 */

import fs from "fs";
import path from "path";
import {
  DOC_VERSIONS,
  getVersionInfo,
  LATEST_DOC_VERSION,
  isKnownVersion,
  type DocVersionInfo,
} from "@/lib/docs-versions";
import { SITE } from "@/site.config";

export { DOC_VERSIONS, LATEST_DOC_VERSION, PROJECT_VERSION } from "@/lib/docs-versions";
export type { DocVersionInfo } from "@/lib/docs-versions";

const DOCS_ROOT_CANDIDATES = [
  path.join(process.cwd(), "..", "docs", "site"),
  // Bundled deployments (Docker image, Netlify) copy the repository's docs
  // into the app directory; `outputFileTracingIncludes` ships them.
  path.join(process.cwd(), "repo-docs"),
  path.join(process.cwd(), "content", "docs"),
];

function firstExisting(candidates: string[]): string {
  for (const dir of candidates) {
    if (fs.existsSync(dir) && fs.statSync(dir).isDirectory()) return dir;
  }
  return candidates[0];
}

export const DOCS_ROOT = firstExisting(DOCS_ROOT_CANDIDATES);

const SLUG_RE = /^[a-z0-9_-]+$/;

// ---------------------------------------------------------------------------
// Version resolution
// ---------------------------------------------------------------------------

/** Resolve a version URL segment ("1.2.0" or "latest"); null when unknown. */
export function resolveVersion(input: string | undefined): string | null {
  const value = (input ?? LATEST_DOC_VERSION).trim();
  if (value === "latest") return LATEST_DOC_VERSION;
  return isKnownVersion(value) ? value : null;
}

export function versionInfoOf(version: string): DocVersionInfo | null {
  if (version === LATEST_DOC_VERSION) return DOC_VERSIONS[0] ?? null;
  return getVersionInfo(version);
}

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface DocHeading {
  id: string;
  text: string;
  level: 2 | 3;
}

export interface DocMeta {
  slug: string;
  title: string;
  description: string;
  headings: DocHeading[];
}

export interface DocSection {
  name: string;
  docs: DocMeta[];
}

interface NavEntry {
  slug: string;
  title: string;
}
interface NavSection {
  name: string;
  docs: NavEntry[];
}

// ---------------------------------------------------------------------------
// File access
// ---------------------------------------------------------------------------

function docsRootFor(version: string): string {
  if (version === LATEST_DOC_VERSION) return DOCS_ROOT;
  return path.join(process.cwd(), "content", "docs", version);
}

function docPath(version: string, slug: string): string {
  return path.join(docsRootFor(version), `${slug}.md`);
}

/** Source location shown in the UI. */
export function docSourceLabel(version: string, slug: string): string {
  if (version === LATEST_DOC_VERSION) return `${SITE.docsDir}/${slug}.md`;
  return `content/docs/${version}/${slug}.md (archived snapshot)`;
}

function titleFromSlug(slug: string): string {
  const words = slug.replace(/[-_]+/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

// ---------------------------------------------------------------------------
// Navigation (per version)
// ---------------------------------------------------------------------------

function discoverSlugs(root: string): string[] {
  if (!fs.existsSync(root)) return [];
  const slugs = fs
    .readdirSync(root)
    .filter((f) => f.endsWith(".md"))
    .map((f) => f.slice(0, -3))
    .filter((s) => SLUG_RE.test(s))
    .sort();
  const i = slugs.indexOf("index");
  if (i > 0) slugs.unshift(...slugs.splice(i, 1));
  return slugs;
}

function readNavFile(root: string): NavSection[] | null {
  const file = path.join(root, "_nav.json");
  if (!fs.existsSync(file)) return null;
  const raw = JSON.parse(fs.readFileSync(file, "utf-8")) as unknown;
  if (!Array.isArray(raw)) throw new Error(`${file}: expected a JSON array of sections`);
  return raw.map((section) => {
    const s = section as { name?: unknown; docs?: unknown };
    if (typeof s.name !== "string" || !Array.isArray(s.docs)) {
      throw new Error(`${file}: each section needs a "name" and a "docs" array`);
    }
    return {
      name: s.name,
      docs: (s.docs as NavEntry[]).filter(
        (d) => typeof d.slug === "string" && SLUG_RE.test(d.slug)
      ),
    };
  });
}

const navCache = new Map<string, NavSection[]>();

/** Section/entry layout for one version (drives sidebar, pager and MCP). */
function navFor(version: string): NavSection[] {
  const cached = navCache.get(version);
  if (cached && process.env.NODE_ENV === "production") return cached;
  const root = docsRootFor(version);
  const existing = new Set(discoverSlugs(root));
  const fromFile = readNavFile(root);
  let nav: NavSection[];
  if (fromFile) {
    const listed = new Set<string>();
    nav = fromFile
      .map((section) => ({
        name: section.name,
        docs: section.docs.filter((d) => existing.has(d.slug) && !listed.has(d.slug)),
      }))
      .map((section) => {
        section.docs.forEach((d) => listed.add(d.slug));
        return section;
      })
      .filter((section) => section.docs.length > 0);
    const rest = [...existing].filter((s) => !listed.has(s));
    if (rest.length > 0) {
      nav.push({
        name: "More",
        docs: rest.map((slug) => ({ slug, title: titleFromSlug(slug) })),
      });
    }
  } else {
    nav = [
      {
        name: "Documentation",
        docs: [...existing].map((slug) => ({ slug, title: titleFromSlug(slug) })),
      },
    ];
  }
  navCache.set(version, nav);
  return nav;
}

interface SlugIndex {
  slugToTitle: Map<string, string>;
  slugToSection: Map<string, string>;
  slugs: string[];
}

function slugIndex(version: string): SlugIndex {
  const index: SlugIndex = { slugToTitle: new Map(), slugToSection: new Map(), slugs: [] };
  for (const section of navFor(version)) {
    for (const entry of section.docs) {
      index.slugToTitle.set(entry.slug, entry.title);
      index.slugToSection.set(entry.slug, section.name);
      index.slugs.push(entry.slug);
    }
  }
  return index;
}

export function listDocSlugs(version: string = LATEST_DOC_VERSION): string[] {
  return slugIndex(version).slugs;
}

export function isValidSlug(slug: string, version: string = LATEST_DOC_VERSION): boolean {
  return slugIndex(version).slugToSection.has(slug);
}

export function sectionOfSlug(slug: string, version: string = LATEST_DOC_VERSION): string {
  return slugIndex(version).slugToSection.get(slug) ?? "Reference";
}

// ---------------------------------------------------------------------------
// Markdown parsing
// ---------------------------------------------------------------------------

/** GitHub-style slug for heading anchors; shared by renderer and TOC. */
export function slugifyHeading(text: string): string {
  return text
    .toLowerCase()
    .trim()
    .replace(/[`*~]/g, "")
    .replace(/[^\p{L}\p{N}\s_-]/gu, "")
    .replace(/\s+/g, "-")
    .replace(/-+/g, "-");
}

function stripMarkdown(text: string): string {
  return text
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/[`*~]/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

function extractHeadings(content: string): DocHeading[] {
  const headings: DocHeading[] = [];
  let inFence = false;
  for (const line of content.split("\n")) {
    if (line.trimStart().startsWith("```")) {
      inFence = !inFence;
      continue;
    }
    if (inFence) continue;
    const match = /^(#{2,3})\s+(.+)$/.exec(line);
    if (!match) continue;
    const text = stripMarkdown(match[2]);
    headings.push({ id: slugifyHeading(text), text, level: match[1].length === 2 ? 2 : 3 });
  }
  return headings;
}

function parseDoc(slug: string, raw: string, version: string): DocMeta {
  const lines = raw.split("\n");
  let title = slugIndex(version).slugToTitle.get(slug) ?? titleFromSlug(slug);
  for (const line of lines) {
    const match = /^#\s+(.+)$/.exec(line);
    if (match) {
      title = stripMarkdown(match[1]);
      break;
    }
  }
  // Description: the first plain paragraph line between the title and the first
  // section heading. Headings themselves are skipped (a page whose h1 is followed
  // straight by "## Install" still has a body); a fence, list or blockquote ends the
  // search because those are not prose summaries.
  let description = "";
  let inFence = false;
  let seenTitle = false;
  for (const line of lines) {
    const trimmed = line.trim();
    if (trimmed.startsWith("```")) {
      inFence = !inFence;
      continue;
    }
    if (inFence) continue;
    if (!seenTitle) {
      if (/^#\s+/.test(trimmed)) seenTitle = true;
      continue;
    }
    if (!trimmed) continue;
    // Skip over section headings; a page whose h1 is followed straight by "## Install"
    // has its summary in the prose below, not above.
    if (/^#{2,}\s/.test(trimmed)) continue;
    if (/^([|\-*>])/.test(trimmed)) break;
    description = stripMarkdown(trimmed);
    break;
  }
  return { slug, title, description, headings: extractHeadings(raw) };
}

const metaCache = new Map<string, { mtimeMs: number; meta: DocMeta }>();

function getCachedMeta(slug: string, version: string): DocMeta {
  const file = docPath(version, slug);
  const stat = fs.statSync(file);
  const key = `${version}:${slug}`;
  const cached = metaCache.get(key);
  if (cached && cached.mtimeMs === stat.mtimeMs) return cached.meta;
  const meta = parseDoc(slug, fs.readFileSync(file, "utf-8"), version);
  metaCache.set(key, { mtimeMs: stat.mtimeMs, meta });
  return meta;
}

export function getDocMeta(slug: string, version: string = LATEST_DOC_VERSION): DocMeta | null {
  if (!isValidSlug(slug, version) || !fs.existsSync(docPath(version, slug))) return null;
  return getCachedMeta(slug, version);
}

export function getAllDocMetas(version: string = LATEST_DOC_VERSION): DocMeta[] {
  return listDocSlugs(version)
    .map((slug) => getDocMeta(slug, version))
    .filter((meta): meta is DocMeta => meta !== null);
}

export function getDocSections(version: string = LATEST_DOC_VERSION): DocSection[] {
  return navFor(version)
    .map((section) => ({
      name: section.name,
      docs: section.docs
        .map((entry) => getDocMeta(entry.slug, version))
        .filter((meta): meta is DocMeta => meta !== null),
    }))
    .filter((section) => section.docs.length > 0);
}

export interface DocContent extends DocMeta {
  content: string;
}

export function getDoc(slug: string, version: string = LATEST_DOC_VERSION): DocContent | null {
  if (!isValidSlug(slug, version)) return null;
  const file = docPath(version, slug);
  if (!fs.existsSync(file)) return null;
  return { ...getCachedMeta(slug, version), content: fs.readFileSync(file, "utf-8") };
}

/** The raw markdown file content (what the copy-as-markdown endpoints serve). */
export function getRawDoc(slug: string, version: string = LATEST_DOC_VERSION): string | null {
  return getDoc(slug, version)?.content ?? null;
}

/** Every page of a version concatenated with source separators, for LLMs. */
export function getDocBundle(version: string = LATEST_DOC_VERSION): string | null {
  const info = versionInfoOf(version);
  const metas = getAllDocMetas(version);
  if (!info || metas.length === 0) return null;
  const parts: string[] = [
    `# ${SITE.name} documentation bundle — version ${info.version} (${info.title})`,
    "",
    `Concatenated set of all ${metas.length} documentation pages for ${SITE.name}`,
    `${info.version}, joined in reading order. Each page starts at the`,
    `\`<!-- ${SITE.docsDir}/<slug>.md -->\` marker below.`,
  ];
  for (const meta of metas) {
    const raw = getRawDoc(meta.slug, version);
    if (raw !== null) parts.push(`<!-- ${SITE.docsDir}/${meta.slug}.md -->\n\n${raw}`);
  }
  return parts.join("\n\n---\n\n");
}

export interface DocNeighbors {
  prev: { slug: string; title: string } | null;
  next: { slug: string; title: string } | null;
}

export function getDocNeighbors(slug: string, version: string = LATEST_DOC_VERSION): DocNeighbors {
  const { slugs, slugToTitle } = slugIndex(version);
  const at = slugs.indexOf(slug);
  if (at === -1) return { prev: null, next: null };
  const pick = (s: string | undefined) =>
    s ? { slug: s, title: slugToTitle.get(s) ?? s } : null;
  return { prev: pick(slugs[at - 1]), next: pick(slugs[at + 1]) };
}

export interface SearchHit {
  slug: string;
  title: string;
  snippet: string;
  where: "title" | "heading" | "body";
}

/** Plain-text full-text search over one documentation version. */
export function searchDocs(
  query: string,
  version: string = LATEST_DOC_VERSION,
  limit = 12
): SearchHit[] {
  const needle = query.trim().toLowerCase();
  if (needle.length < 2) return [];
  const hits: SearchHit[] = [];
  for (const meta of getAllDocMetas(version)) {
    const raw = fs.readFileSync(docPath(version, meta.slug), "utf-8");
    if (meta.title.toLowerCase().includes(needle)) {
      hits.push({ slug: meta.slug, title: meta.title, snippet: meta.description, where: "title" });
      continue;
    }
    const heading = meta.headings.find((h) => h.text.toLowerCase().includes(needle));
    if (heading) {
      hits.push({ slug: meta.slug, title: meta.title, snippet: heading.text, where: "heading" });
      continue;
    }
    const line = raw
      .split("\n")
      .find(
        (l) =>
          !l.startsWith("#") &&
          !l.trimStart().startsWith("```") &&
          l.toLowerCase().includes(needle)
      );
    if (line) {
      hits.push({
        slug: meta.slug,
        title: meta.title,
        snippet: stripMarkdown(line).slice(0, 160),
        where: "body",
      });
    }
  }
  return hits.slice(0, limit);
}

// ---------------------------------------------------------------------------
// Link rewriting
// ---------------------------------------------------------------------------

/**
 * Rewrite the documentation's internal links for one version:
 *   [x](providers.md)          -> [x](/docs/<version>/providers)
 *   [x](providers.md#anchor)   -> [x](/docs/<version>/providers#anchor)
 *   [x](../CHANGELOG.md)       -> [x](/docs/<version>/changelog)
 * Anchors and external http(s) links pass through untouched.
 */
export function rewriteDocLinks(
  content: string,
  version: string = LATEST_DOC_VERSION
): string {
  return content.replace(
    /\]\(([^)\s]+?)(?:\.md)?(#[^)\s]*)?\)/g,
    (match, target: string, anchor: string | undefined) => {
      if (/^(https?:)?\/\//.test(target) || target.startsWith("#")) return match;
      if (target.startsWith("../")) {
        target = target.replace(/^\.\.\//, "").replace(/^CHANGELOG$/, "changelog");
      }
      if (!SLUG_RE.test(target)) return match;
      if (target === "index") return `](/docs/${version}${anchor ?? ""})`;
      return `](/docs/${version}/${target}${anchor ?? ""})`;
    }
  );
}
