"use client";

import { useQuery } from "@tanstack/react-query";
import { FileText, Hash, Loader2, Search } from "lucide-react";
import { useRouter, usePathname } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/components/ui/command";
import { SITE } from "@/site.config";
import { Button } from "@/components/ui/button";
import {
  isKnownVersion,
  LATEST_DOC_VERSION,
  versionedDocsPath,
} from "@/lib/docs-versions";

interface ApiDoc {
  slug: string;
  title: string;
  description: string;
  headings: { id: string; text: string }[];
}

interface ApiDocsResponse {
  sections: { name: string; docs: ApiDoc[] }[];
  totalDocs: number;
}

/**
 * Global documentation search (Cmd/Ctrl+K), backed by TanStack Query over
 * /api/docs?version=… . Results are scoped to the documentation version the
 * user is currently browsing (latest outside /docs); navigation lands on
 * versioned URLs (/docs/<version>/<slug>).
 */
export function DocSearchDialog() {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const router = useRouter();
  const pathname = usePathname();

  // The docs version currently being browsed (defaults to latest elsewhere).
  const docsVersion = (() => {
    const match = /^\/docs\/([^/]+)/.exec(pathname);
    const segment = match?.[1];
    if (segment === "latest" || isKnownVersion(segment ?? "")) return segment!;
    return LATEST_DOC_VERSION;
  })();

  const { data, isLoading } = useQuery<ApiDocsResponse>({
    queryKey: ["docs-meta", docsVersion],
    queryFn: async () => {
      const res = await fetch(`/api/docs?version=${encodeURIComponent(docsVersion)}`);
      if (!res.ok) throw new Error("Failed to load documentation metadata");
      return res.json();
    },
    staleTime: 5 * 60_000,
  });

  useEffect(() => {
    const down = (event: KeyboardEvent) => {
      if (event.key === "k" && (event.metaKey || event.ctrlKey)) {
        event.preventDefault();
        setOpen((value) => !value);
      }
    };
    document.addEventListener("keydown", down);
    return () => document.removeEventListener("keydown", down);
  }, []);

  const navigate = useCallback(
    (href: string) => {
      setOpen(false);
      router.push(href);
    },
    [router]
  );

  const needle = query.trim().toLowerCase();
  const groups = useMemo(() => {
    if (!data) return [];
    return data.sections
      .map((section) => ({
        name: section.name,
        docs: section.docs.filter((doc) => {
          if (!needle) return true;
          return (
            doc.title.toLowerCase().includes(needle) ||
            doc.description.toLowerCase().includes(needle) ||
            doc.headings.some((h) => h.text.toLowerCase().includes(needle))
          );
        }),
      }))
      .filter((section) => section.docs.length > 0);
  }, [data, needle]);

  return (
    <>
      <Button
        variant="outline"
        size="sm"
        className="text-muted-foreground gap-2"
        onClick={() => setOpen(true)}
        aria-label="Search documentation"
      >
        <Search className="size-4" />
        <span className="hidden sm:inline">Search docs</span>
        <kbd className="bg-muted pointer-events-none hidden rounded border px-1.5 font-mono text-[10px] font-medium select-none sm:inline-flex">
          Ctrl K
        </kbd>
      </Button>
      <CommandDialog
        open={open}
        onOpenChange={setOpen}
        title="Search documentation"
        description={`Search the ${SITE.name} v${docsVersion} documentation`}
      >
        <CommandInput
          placeholder="Type a command or search..."
          value={query}
          onValueChange={setQuery}
        />
        <CommandList className="max-h-[400px]">
          {isLoading && (
            <div className="text-muted-foreground flex items-center justify-center gap-2 py-8 text-sm">
              <Loader2 className="size-4 animate-spin" />
              Loading documentation...
            </div>
          )}
          {!isLoading && groups.length === 0 && (
            <CommandEmpty>No results for &quot;{query}&quot;.</CommandEmpty>
          )}
          {groups.map((section) => (
            <CommandGroup key={section.name} heading={section.name}>
              {section.docs.map((doc) => (
                <CommandItem
                  key={doc.slug}
                  value={`${doc.title} ${doc.slug}`}
                  onSelect={() => navigate(versionedDocsPath(docsVersion, doc.slug))}
                >
                  <FileText className="text-muted-foreground size-4" />
                  <span>{doc.title}</span>
                </CommandItem>
              ))}
            </CommandGroup>
          ))}
          {needle.length >= 2 && (
            <CommandGroup heading="Jump to section">
              {data?.sections
                .flatMap((section) => section.docs)
                .flatMap((doc) =>
                  doc.headings
                    .filter((h) => h.text.toLowerCase().includes(needle))
                    .map((h) => (
                      <CommandItem
                        key={`${doc.slug}-${h.id}`}
                        value={`heading ${doc.slug} ${h.id}`}
                        onSelect={() =>
                          navigate(
                            `${versionedDocsPath(docsVersion, doc.slug)}#${h.id}`
                          )
                        }
                      >
                        <Hash className="text-muted-foreground size-4" />
                        <span className="text-muted-foreground">{doc.title}</span>
                        <span className="text-muted-foreground/50 mx-1">/</span>
                        <span>{h.text}</span>
                      </CommandItem>
                    ))
                )}
            </CommandGroup>
          )}
        </CommandList>
      </CommandDialog>
    </>
  );
}
