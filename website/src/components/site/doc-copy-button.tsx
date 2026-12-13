"use client";

import { SITE } from "@/site.config";
import { useQuery } from "@tanstack/react-query";
import {
  Check,
  ChevronDown,
  Copy,
  Download,
  ExternalLink,
  Link2,
  Loader2,
} from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useToast } from "@/hooks/use-toast";
import { rawDocsPath, staticRawPath, STATIC_ONLY } from "@/lib/docs-versions";

interface DocCopyButtonProps {
  version: string;
  slug: string;
  title: string;
  /**
   * The page's raw markdown, passed from the server render. When present,
   * "Copy as markdown" works without any fetch — including on static
   * hosts (GitHub Pages) where the /api/docs endpoints do not exist.
   */
  rawMarkdown?: string;
}

/** Clipboard write with a textarea fallback for non-secure contexts. */
async function writeClipboard(text: string): Promise<void> {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.appendChild(area);
  area.select();
  document.execCommand("copy");
  document.body.removeChild(area);
}

/**
 * "Copy page" control shown on every documentation page. The primary action
 * copies the page's raw markdown source (taken from the server-rendered
 * content when available, otherwise fetched from
 * /api/docs/<version>/<slug>.md through TanStack Query); the menu offers the
 * page URL, the raw markdown view and a .md download.
 */
export function DocCopyButton({
  version,
  slug,
  title,
  rawMarkdown,
}: DocCopyButtonProps) {
  const [copied, setCopied] = useState(false);
  const { toast } = useToast();
  const rawPath = STATIC_ONLY
    ? staticRawPath(version, slug)
    : rawDocsPath(version, slug);

  const { refetch, isFetching } = useQuery({
    queryKey: ["doc-raw", version, slug],
    queryFn: async () => {
      const response = await fetch(`/api/docs/${version}/${slug}`);
      if (!response.ok) {
        throw new Error("Failed to fetch the markdown source");
      }
      return response.text();
    },
    enabled: false,
    staleTime: Infinity,
  });

  const copyMarkdown = async () => {
    try {
      let text = rawMarkdown ?? "";
      if (!text) {
        const { data } = await refetch();
        text = typeof data === "string" ? data : "";
      }
      if (!text) throw new Error("empty markdown payload");
      await writeClipboard(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
      toast({
        title: "Copied as markdown",
        description: `${title} — ${SITE.name} ${version}, raw .md source is on your clipboard.`,
      });
    } catch {
      toast({
        title: "Copy failed",
        description:
          "Clipboard access was blocked. Open the raw markdown page and copy manually.",
        variant: "destructive",
      });
    }
  };

  const copyUrl = async () => {
    try {
      await writeClipboard(window.location.origin + window.location.pathname);
      toast({ title: "Page URL copied" });
    } catch {
      toast({ title: "Copy failed", variant: "destructive" });
    }
  };

  return (
    <div className="flex items-center">
      <Button
        size="sm"
        onClick={copyMarkdown}
        disabled={isFetching}
        aria-label={`Copy ${title} as markdown`}
        className="gap-1.5 rounded-r-none pr-2"
      >
        {isFetching ? (
          <Loader2 className="size-3.5 animate-spin" />
        ) : copied ? (
          <Check className="size-3.5 text-emerald-500" />
        ) : (
          <Copy className="size-3.5" />
        )}
        {copied ? "Copied" : "Copy page"}
      </Button>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            size="sm"
            variant="default"
            aria-label="More copy options"
            className="border-l-border gap-0.5 rounded-l-none border-l px-1.5"
          >
            <ChevronDown className="size-3.5" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-56">
          <DropdownMenuItem onSelect={copyMarkdown}>
            <Copy className="size-4" />
            Copy as markdown
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={copyUrl}>
            <Link2 className="size-4" />
            Copy page URL
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem asChild>
            <a href={rawPath} target="_blank" rel="noopener noreferrer">
              <ExternalLink className="size-4" />
              View raw markdown
            </a>
          </DropdownMenuItem>
          <DropdownMenuItem asChild>
            <a href={`${rawPath}${rawPath.includes("?") ? "&" : "?"}download=1`}>
              <Download className="size-4" />
              Download .md
            </a>
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}
