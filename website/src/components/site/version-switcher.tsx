"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Archive, Check, ChevronsUpDown, Rocket } from "lucide-react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  DOC_VERSIONS,
  LATEST_DOC_VERSION,
  versionedDocsPath,
  type DocVersionInfo,
} from "@/lib/docs-versions";

interface VersionSwitcherProps {
  /** The version currently displayed (must be a concrete version). */
  current: string;
  /** Valid slugs per version, used to keep the current page when switching. */
  slugsByVersion: Record<string, string[]>;
  /** "sidebar" renders a labelled control; "compact" renders a chip. */
  variant?: "sidebar" | "compact";
}

function StatusIcon({ status }: { status: DocVersionInfo["status"] }) {
  if (status === "latest") {
    return <Rocket className="size-3.5 text-emerald-600 dark:text-emerald-400" />;
  }
  return <Archive className="size-3.5 text-amber-600 dark:text-amber-400" />;
}

/**
 * Documentation version picker. Switching keeps the current page when the
 * target version ships it, otherwise lands on that version's overview.
 */
export function VersionSwitcher({
  current,
  slugsByVersion,
  variant = "sidebar",
}: VersionSwitcherProps) {
  const router = useRouter();
  const pathname = usePathname();
  const currentInfo = DOC_VERSIONS.find((info) => info.version === current);

  const currentSlug = (() => {
    const match = /^\/docs\/[^/]+(?:\/([^/?#]+))?/.exec(pathname);
    return match?.[1] ?? "index";
  })();

  const switchTo = (target: DocVersionInfo) => {
    const slugs = slugsByVersion[target.version] ?? [];
    const slug =
      currentSlug !== "index" && slugs.includes(currentSlug) ? currentSlug : "index";
    router.push(versionedDocsPath(target.version, slug));
  };

  const trigger = (
    <DropdownMenuTrigger
      aria-label={`Documentation version: v${current}`}
      className={
        variant === "sidebar"
          ? "hover:border-foreground/30 hover:bg-accent flex w-full items-center justify-between gap-2 rounded-lg border px-3 py-2 text-sm transition-colors"
          : "bg-muted text-muted-foreground hover:border-foreground/30 inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs transition-colors"
      }
    >
      <span className="flex items-center gap-2">
        <StatusIcon status={currentInfo?.status ?? "archived"} />
        <span className="font-mono">v{current}</span>
        {variant === "sidebar" && (
          <span className="text-muted-foreground text-xs">
            {currentInfo?.status === "archived" ? "archived" : "latest"}
          </span>
        )}
      </span>
      <ChevronsUpDown className="text-muted-foreground size-3.5" />
    </DropdownMenuTrigger>
  );

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>{trigger}</DropdownMenuTrigger>
      <DropdownMenuContent
        align={variant === "sidebar" ? "start" : "end"}
        className="w-64"
      >
        <DropdownMenuLabel className="text-xs">
          Documentation versions
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        {DOC_VERSIONS.map((info) => {
          const active = info.version === current;
          return (
            <DropdownMenuItem
              key={info.version}
              onSelect={() => switchTo(info)}
              className="items-start gap-2 py-2"
            >
              <StatusIcon status={info.status} />
              <span className="flex-1">
                <span className="flex items-center gap-2">
                  <span className="font-mono text-sm font-medium">v{info.version}</span>
                  {info.status === "latest" ? (
                    <span className="rounded-full bg-emerald-500/10 px-1.5 py-px text-[10px] font-medium text-emerald-700 dark:text-emerald-400">
                      latest
                    </span>
                  ) : (
                    <span className="rounded-full bg-amber-500/10 px-1.5 py-px text-[10px] font-medium text-amber-700 dark:text-amber-400">
                      archived
                    </span>
                  )}
                </span>
                <span className="text-muted-foreground block text-xs">
                  {info.title} · released {info.released}
                </span>
              </span>
              {active && <Check className="mt-1 size-4 shrink-0" />}
            </DropdownMenuItem>
          );
        })}
        <DropdownMenuSeparator />
        <DropdownMenuItem asChild className="text-xs">
          <Link
            href={versionedDocsPath(LATEST_DOC_VERSION, "docs-website")}
            className="text-muted-foreground"
          >
            How documentation versioning works
          </Link>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
