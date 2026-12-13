"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { ScrollArea } from "@/components/ui/scroll-area";
import { VersionSwitcher } from "@/components/site/version-switcher";
import { versionedDocsPath } from "@/lib/docs-versions";

export interface SidebarSection {
  name: string;
  docs: { slug: string; title: string }[];
}

interface DocsSidebarProps {
  sections: SidebarSection[];
  /** Concrete documentation version rendered by this sidebar. */
  version: string;
  /** Valid slugs per version (used by the version switcher). */
  slugsByVersion: Record<string, string[]>;
  /** Render without the fixed-height scroll area (inside a drawer). */
  mobile?: boolean;
}

/**
 * Documentation navigation sidebar with the version switcher on top. Links
 * are versioned: /docs/<version>/<slug>. The active entry highlights based
 * on the current route.
 */
export function DocsSidebar({ sections, version, slugsByVersion, mobile }: DocsSidebarProps) {
  const pathname = usePathname();

  const nav = (
      <nav aria-label="Documentation" className="space-y-6 py-2 pr-4">
        <div className="px-1">
          <p className="text-muted-foreground mb-1.5 px-2 text-xs font-semibold tracking-wider uppercase">
            Version
          </p>
          <VersionSwitcher
            current={version}
            slugsByVersion={slugsByVersion}
            variant="sidebar"
          />
        </div>
        {sections.map((section) => (
          <div key={section.name}>
            <p className="text-muted-foreground mb-2 px-2 text-xs font-semibold tracking-wider uppercase">
              {section.name}
            </p>
            <ul className="space-y-0.5">
              {section.docs.map((doc) => {
                const href = versionedDocsPath(version, doc.slug);
                const active = pathname === href;
                return (
                  <li key={doc.slug}>
                    <Link
                      href={href}
                      aria-current={active ? "page" : undefined}
                      className={`block rounded-md px-2 py-2 text-sm lg:py-1.5 transition-colors ${
                        active
                          ? "bg-emerald-500/10 font-medium text-emerald-700 dark:bg-emerald-400/10 dark:text-emerald-300"
                          : "text-muted-foreground hover:bg-accent hover:text-foreground"
                      }`}
                    >
                      {doc.title}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </nav>
  );

  if (mobile) return nav;
  return (
    <ScrollArea className="h-[calc(100vh-8rem)] lg:h-[calc(100vh-6rem)]">{nav}</ScrollArea>
  );
}
