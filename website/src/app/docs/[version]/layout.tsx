import { notFound, redirect } from "next/navigation";
import { MobileDocsNav } from "@/components/site/mobile-nav";
import { DocsSidebar, type SidebarSection } from "@/components/site/docs-sidebar";
import { DOC_VERSIONS, LATEST_DOC_VERSION } from "@/lib/docs-versions";
import {
  getDocSections,
  isValidSlug,
  listDocSlugs,
  resolveVersion,
} from "@/lib/docs-server";

interface DocsVersionLayoutProps {
  children: React.ReactNode;
  params: Promise<{ version: string }>;
}

/**
 * Shell for every versioned docs URL: /docs/<version>/...
 *
 * - validates the version segment (with a "latest" alias),
 * - redirects legacy unversioned URLs (/docs/<slug>) to the latest version,
 * - renders the sidebar with the per-version navigation and the version
 *   switcher.
 */
export default async function DocsVersionLayout({
  children,
  params,
}: DocsVersionLayoutProps) {
  const { version } = await params;

  if (version === "latest" || version === "index") {
    redirect(`/docs/${LATEST_DOC_VERSION}`);
  }
  if (!resolveVersion(version)) {
    // Legacy unversioned link (e.g. /docs/getting-started): keep the page,
    // pin it to the latest documentation version.
    if (isValidSlug(version)) {
      redirect(`/docs/${LATEST_DOC_VERSION}/${version}`);
    }
    notFound();
  }

  const sections: SidebarSection[] = getDocSections(version).map((section) => ({
    name: section.name,
    docs: section.docs.map((meta) => ({ slug: meta.slug, title: meta.title })),
  }));
  const slugsByVersion: Record<string, string[]> = Object.fromEntries(
    DOC_VERSIONS.map((info) => [info.version, listDocSlugs(info.version)])
  );

  return (
    <div className="mx-auto grid w-full max-w-7xl gap-4 px-4 py-6 lg:gap-8 lg:py-8 sm:px-6 lg:grid-cols-[240px_minmax(0,1fr)]">
      <aside className="sticky top-14 hidden max-h-[calc(100vh-3.5rem)] self-start lg:block">
        <DocsSidebar
          sections={sections}
          version={version}
          slugsByVersion={slugsByVersion}
        />
      </aside>
      <div className="min-w-0">
        <div className="mb-6 lg:hidden">
          <MobileDocsNav
            sections={sections}
            version={version}
            slugsByVersion={slugsByVersion}
          />
        </div>
        {children}
      </div>
    </div>
  );
}
