import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { BookOpen } from "lucide-react";
import { SITE } from "@/site.config";
import { Markdown } from "@/components/markdown";
import { DocCopyButton } from "@/components/site/doc-copy-button";
import { DocPager } from "@/components/site/doc-pager";
import { ArchivedVersionNotice, VersionBadge } from "@/components/site/version-badge";
import { VersionSwitcher } from "@/components/site/version-switcher";
import {
  getDoc,
  getDocNeighbors,
  listDocSlugs,
  rewriteDocLinks,
  versionInfoOf,
} from "@/lib/docs-server";
import { DOC_VERSIONS, LATEST_DOC_VERSION } from "@/lib/docs-versions";
import { buildMetadata } from "@/lib/seo";

interface OverviewProps {
  params: Promise<{ version: string }>;
}

/** Pre-renders every version overview (required for the static export). */
export function generateStaticParams() {
  return DOC_VERSIONS.map((entry) => ({ version: entry.version }));
}

/** Page metadata straight from the markdown source. */
export async function generateMetadata({ params }: OverviewProps): Promise<Metadata> {
  const { version } = await params;
  const info = versionInfoOf(version);
  if (!info) return { title: "Not found", robots: { index: false } };
  return buildMetadata({
    title: `Documentation (v${info.version})`,
    description: `The ${SITE.name} documentation map: every guide and reference page for version ${info.version}.`,
    path: `/docs/${info.version}`,
    // An archived overview points search engines at the live docs.
    canonicalPath: info.status === "latest" ? undefined : `/docs/${LATEST_DOC_VERSION}`,
  });
}

/**
 * Documentation overview for one version: renders that version's
 * docs/index.md with the version badge and the copy-as-markdown control.
 */
export default async function DocsVersionOverview({ params }: OverviewProps) {
  const { version } = await params;
  const info = versionInfoOf(version);
  const doc = getDoc("index", version);
  if (!info || !doc) {
    notFound();
  }
  const neighbors = getDocNeighbors("index", version);
  // The overview page renders its own header, so drop the markdown h1.
  const body = rewriteDocLinks(doc.content.replace(/^#\s+.+\n+/, ""), version);
  const slugsByVersion: Record<string, string[]> = Object.fromEntries(
    DOC_VERSIONS.map((entry) => [entry.version, listDocSlugs(entry.version)])
  );

  return (
    <div className="grid gap-8 xl:grid-cols-[minmax(0,1fr)_240px]">
      <article className="min-w-0">
        <div className="mb-8 space-y-4">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="flex min-w-0 items-center gap-3">
              <span className="flex size-10 shrink-0 items-center justify-center rounded-lg bg-emerald-500/15 text-emerald-600 dark:text-emerald-400">
                <BookOpen className="size-5" />
              </span>
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">Documentation</h1>
                  <VersionBadge version={version} />
                  <VersionSwitcher
                    current={version}
                    slugsByVersion={slugsByVersion}
                    variant="compact"
                  />
                </div>
                <p className="text-muted-foreground mt-1 text-sm">
                  {info.status === "latest" ? (
                    <>
                      Served live from{" "}
                      <code className="bg-muted rounded px-1 py-0.5 text-xs">
                        {SITE.docsDir}/
                      </code>{" "}
                      — the same markdown ships to agents via{" "}
                      <code className="bg-muted rounded px-1 py-0.5 text-xs">
                        /api/mcp
                      </code>
                      .
                    </>
                  ) : (
                    <>
                      Frozen snapshot of the{" "}
                      <code className="bg-muted rounded px-1 py-0.5 text-xs">
                        {SITE.name}-{info.version}
                      </code>{" "}
                      release. The latest docs live at{" "}
                      <code className="bg-muted rounded px-1 py-0.5 text-xs">
                        /docs/latest
                      </code>
                      .
                    </>
                  )}
                </p>
              </div>
            </div>
            <DocCopyButton
              version={version}
              slug="index"
              title={doc.title}
              rawMarkdown={doc.content}
            />
          </div>
          <ArchivedVersionNotice version={version} slug="index" />
        </div>
        <Markdown content={body} />
        <DocPager prev={null} next={neighbors.next} version={version} />
      </article>
    </div>
  );
}
