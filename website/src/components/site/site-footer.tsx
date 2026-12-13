import Link from "next/link";
import { SITE } from "@/site.config";
import { LATEST_DOC_VERSION, SITE_BASE_PATH } from "@/lib/docs-versions";

/**
 * Site-wide footer. The four legal/contact links are a requirement of the standard
 * (`validate_website.py` and `check-seo.mjs` both look for them): /terms-of-service,
 * /privacy-policy, /info and /contact. Links wrap on narrow screens instead of overflowing.
 */
export const LEGAL_LINKS = [
  { href: "/terms-of-service", label: "Terms of Service" },
  { href: "/privacy-policy", label: "Privacy Policy" },
  { href: "/info", label: "Info" },
  { href: "/contact", label: "Contact" },
] as const;

export function SiteFooter() {
  return (
    <footer className="border-border mt-auto border-t py-8">
      <div className="text-muted-foreground mx-auto flex max-w-7xl flex-col gap-6 px-4 text-sm sm:px-6">
        <div className="flex min-w-0 flex-col gap-6 md:flex-row md:items-start md:justify-between">
          <div className="min-w-0 space-y-2">
            <Link href="/" className="text-foreground flex items-center gap-2 font-semibold">
                  <img
                src={`${SITE_BASE_PATH}${SITE.logo.src}`}
                alt=""
                width={24}
                height={24}
                className="size-6 rounded-md"
              />
              {SITE.name}
            </Link>
            <p className="max-w-md break-words">{SITE.tagline}</p>
          </div>
          <nav aria-label="Footer" className="min-w-0">
            <ul className="flex flex-wrap gap-x-6 gap-y-2">
              {LEGAL_LINKS.map((link) => (
                <li key={link.href}>
                  <Link href={link.href} className="hover:text-foreground underline-offset-4 hover:underline">
                    {link.label}
                  </Link>
                </li>
              ))}
              <li>
                <Link
                  href={`/docs/${LATEST_DOC_VERSION}`}
                  className="hover:text-foreground underline-offset-4 hover:underline"
                >
                  Docs
                </Link>
              </li>
              <li>
                <a href="/api/mcp" className="hover:text-foreground underline-offset-4 hover:underline">
                  MCP
                </a>
              </li>
              {SITE.repoUrl && (
                <li>
                  <a href={SITE.repoUrl} className="hover:text-foreground underline-offset-4 hover:underline">
                    Source
                  </a>
                </li>
              )}
            </ul>
          </nav>
        </div>
        <p className="border-border border-t pt-4 break-words">
          © {new Date().getFullYear()} {SITE.operator}. Documentation is served straight from the
          repository <code className="bg-muted rounded px-1 py-0.5 text-xs">{SITE.docsDir}/</code>{" "}
          markdown.
        </p>
      </div>
    </footer>
  );
}
