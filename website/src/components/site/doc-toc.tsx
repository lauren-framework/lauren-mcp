import { ListTree } from "lucide-react";
import type { DocHeading } from "@/lib/docs-server";

/**
 * "On this page" table of contents for a documentation page. Anchors are
 * GitHub-style slugs produced by the same algorithm in the markdown renderer.
 */
export function DocToc({ headings }: { headings: DocHeading[] }) {
  if (headings.length === 0) return null;

  return (
    <nav aria-label="On this page" className="py-2 pr-2">
      <p className="text-muted-foreground mb-3 flex items-center gap-1.5 px-2 text-xs font-semibold tracking-wider uppercase">
        <ListTree className="size-3.5" />
        On this page
      </p>
      <ul className="border-border space-y-1.5 border-l pl-2 text-sm">
        {headings.map((heading) => (
          <li key={heading.id} className={heading.level === 3 ? "pl-4" : undefined}>
            <a
              href={`#${heading.id}`}
              className="text-muted-foreground hover:text-foreground block py-0.5 transition-colors"
            >
              {heading.text}
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}
