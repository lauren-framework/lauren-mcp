"use client";

import Link from "next/link";
import { ArrowLeft, ArrowRight } from "lucide-react";
import { Button } from "@/components/ui/button";
import { versionedDocsPath } from "@/lib/docs-versions";

export interface PagerEntry {
  slug: string;
  title: string;
}

/** Previous / next navigation at the bottom of every documentation page. */
export function DocPager({
  prev,
  next,
  version,
}: {
  prev: PagerEntry | null;
  next: PagerEntry | null;
  version: string;
}) {
  if (!prev && !next) return null;

  const hrefOf = (entry: PagerEntry) => versionedDocsPath(version, entry.slug);

  return (
    <nav
      aria-label="Documentation pagination"
      className="border-border mt-12 flex flex-col gap-3 border-t pt-6 sm:flex-row sm:items-stretch sm:justify-between"
    >
      {prev ? (
        <Button asChild variant="outline" className="justify-start sm:max-w-[48%]">
          <Link href={hrefOf(prev)} className="gap-2">
            <ArrowLeft className="size-4 shrink-0" />
            <span className="flex flex-col items-start">
              <span className="text-muted-foreground text-xs">Previous</span>
              <span className="font-medium">{prev.title}</span>
            </span>
          </Link>
        </Button>
      ) : (
        <span className="sm:max-w-[48%]" />
      )}
      {next ? (
        <Button
          asChild
          variant="outline"
          className="justify-end sm:ml-auto sm:max-w-[48%]"
        >
          <Link href={hrefOf(next)} className="flex-row-reverse gap-2">
            <ArrowRight className="size-4 shrink-0" />
            <span className="flex flex-col items-end">
              <span className="text-muted-foreground text-xs">Next</span>
              <span className="font-medium">{next.title}</span>
            </span>
          </Link>
        </Button>
      ) : (
        <span className="sm:max-w-[48%]" />
      )}
    </nav>
  );
}
