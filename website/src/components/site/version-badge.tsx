import Link from "next/link";
import { SITE } from "@/site.config";
import { Archive } from "lucide-react";
import {
  LATEST_DOC_VERSION,
  getVersionInfo,
  versionedDocsPath,
} from "@/lib/docs-versions";
import { isValidSlug } from "@/lib/docs-server";

/**
 * Small version chip shown next to page titles: "v0.7.0 · latest" or
 * "v0.6.0 · archived". Server component (imported by docs pages).
 */
export function VersionBadge({
  version,
  asLink = false,
}: {
  version: string;
  asLink?: boolean;
}) {
  const info = getVersionInfo(version);
  if (!info) return null;
  const className =
    "bg-muted text-muted-foreground hover:border-foreground/30 inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[10px] font-medium tracking-normal transition-colors";
  const content = (
    <>
      <span className="font-mono">v{info.version}</span>
      {info.status === "latest" ? (
        <span className="text-emerald-600 dark:text-emerald-400">latest</span>
      ) : (
        <span className="text-amber-600 dark:text-amber-400">archived</span>
      )}
    </>
  );
  if (asLink) {
    return (
      <Link href={versionedDocsPath(info.version)} className={className}>
        {content}
      </Link>
    );
  }
  return <span className={className}>{content}</span>;
}

/**
 * Notice rendered on archived documentation pages: links to the same page
 * in the latest version when it exists there, otherwise to the latest
 * documentation overview.
 */
export function ArchivedVersionNotice({
  version,
  slug,
}: {
  version: string;
  slug: string;
}) {
  const info = getVersionInfo(version);
  if (!info || info.status === "latest") return null;
  const target = isValidSlug(slug, LATEST_DOC_VERSION)
    ? versionedDocsPath(LATEST_DOC_VERSION, slug)
    : versionedDocsPath(LATEST_DOC_VERSION);
  return (
    <div className="border-border text-muted-foreground bg-muted/40 flex items-start gap-2 rounded-lg border px-3 py-2 text-xs leading-5">
      <Archive className="mt-0.5 size-3.5 shrink-0" />
      <p>
        You are viewing the{" "}
        <strong className="text-foreground font-medium">
          frozen docs for {SITE.name} {info.version}
        </strong>{" "}
        (archived).{" "}
        <Link
          href={target}
          className="text-foreground font-medium underline underline-offset-4"
        >
          View this page in the latest version
        </Link>
        .
      </p>
    </div>
  );
}
