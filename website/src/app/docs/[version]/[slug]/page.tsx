import type { Metadata } from "next";
import { notFound, redirect } from "next/navigation";
import { FileCode2 } from "lucide-react";
import { SITE } from "@/site.config";
import { Markdown } from "@/components/markdown";
import { DocCopyButton } from "@/components/site/doc-copy-button";
import { DocPager } from "@/components/site/doc-pager";
import { DocToc } from "@/components/site/doc-toc";
import { ArchivedVersionNotice, VersionBadge } from "@/components/site/version-badge";
import { VersionSwitcher } from "@/components/site/version-switcher";
import {
  docSourceLabel,
  getDoc,
  getDocNeighbors,
  rewriteDocLinks,
  versionInfoOf,
} from "@/lib/docs-server";
import { DOC_VERSIONS, LATEST_DOC_VERSION } from "@/lib/docs-versions";
import { buildMetadata } from "@/lib/seo";
import { JsonLd } from "@/components/json-ld";
import { breadcrumbLd, techArticleLd } from "@/lib/structured-data";
import { isValidSlug, listDocSlugs } from "@/lib/docs-server";

interface DocPageProps {
  params: Promise<{ version: string; slug: string }>;
}

/** Pre-renders every versioned doc page (required for the static export). */
export function generateStaticParams() {
  return DOC_VERSIONS.flatMap((entry) =>
    listDocSlugs(entry.version)
      .filter((slug) => slug !== "index")
      .map((slug) => ({ version: entry.version, slug }))
  );
}

/** Page metadata straight from the markdown source. */
export async function generateMetadata({ params }: DocPageProps): Promise<Metadata> {
  const { version, slug } = await params;
  const doc = getDoc(slug, version);
  if (!doc) return { title: "Not found", robots: { index: false } };
  const archived = versionInfoOf(version)?.status === "archived";
  return buildMetadata({
    title: doc.title,
    description: doc.description || `${doc.title} — ${SITE.name} ${version} documentation.`,
    path: `/docs/${version}/${slug}`,
    type: "article",
    // An archived page canonicalises to its live counterpart when one exists.
    canonicalPath:
      archived && isValidSlug(slug, LATEST_DOC_VERSION) ? `/docs/${LATEST_DOC_VERSION}/${slug}` : undefined,
  });
}

/**
 * A single documentation page of one version: /docs/<version>/<slug>.
 * Content comes from that version's markdown source at request time — the
 * latest version from docs/, archived versions from the frozen
 * snapshots — so a page URL always shows exactly what that release shipped.
 */
export default async function VersionedDocPage({ params }: DocPageProps) {
  const { version, slug } = await params;
  if (slug === "index") {
    redirect(`/docs/${version}`);
  }
  const info = versionInfoOf(version);
  const doc = getDoc(slug, version);
  if (!info || !doc) {
    notFound();
  }

  const neighbors = getDocNeighbors(slug, version);
  // The page header shows the title, so drop the markdown h1.
  const body = rewriteDocLinks(doc.content.replace(/^#\s+.+\n+/, ""), version);
  const slugsByVersion: Record<string, string[]> = Object.fromEntries(
    DOC_VERSIONS.map((entry) => [entry.version, listDocSlugs(entry.version)])
  );

  return (
    <div className="grid gap-8 xl:grid-cols-[minmax(0,1fr)_240px]">
      <article className="min-w-0">
        <JsonLd
          data={[
            techArticleLd({
              title: doc.title,
              description:
                doc.description || `${doc.title} — ${SITE.name} ${version} documentation.`,
              path: `/docs/${version}/${slug}`,
              slug,
            }),
            breadcrumbLd([
              { name: SITE.name, path: "/" },
              { name: "Docs", path: `/docs/${LATEST_DOC_VERSION}` },
              { name: doc.title, path: `/docs/${version}/${slug}` },
            ]),
          ]}
        />
        <div className="border-border mb-8 space-y-3 border-b pb-6">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="space-y-3">
              <p className="text-muted-foreground flex flex-wrap items-center gap-2 text-xs tracking-wider uppercase">
                {SITE.name} docs
                <VersionBadge version={version} asLink />
                <VersionSwitcher
                  current={version}
                  slugsByVersion={slugsByVersion}
                  variant="compact"
                />
              </p>
              <h1 className="text-2xl font-bold sm:text-3xl tracking-tight">{doc.title}</h1>
              {doc.description && (
                <p className="text-muted-foreground max-w-3xl leading-7">
                  {doc.description}
                </p>
              )}
              <p className="text-muted-foreground flex items-center gap-1.5 text-xs">
                <FileCode2 className="size-3.5" />
                Source:{" "}
                <code className="bg-muted rounded px-1 py-0.5 font-mono">
                  {docSourceLabel(version, slug)}
                </code>
              </p>
            </div>
            <DocCopyButton
              version={version}
              slug={slug}
              title={doc.title}
              rawMarkdown={doc.content}
            />
          </div>
          <ArchivedVersionNotice version={version} slug={slug} />
        </div>
        <Markdown content={body} />
        <DocPager prev={neighbors.prev} next={neighbors.next} version={version} />
      </article>
      <aside className="sticky top-14 hidden max-h-[calc(100vh-3.5rem)] self-start xl:block">
        <DocToc headings={doc.headings} />
      </aside>
    </div>
  );
}
