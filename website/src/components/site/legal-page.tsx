import { Markdown } from "@/components/markdown";
import { SITE } from "@/site.config";

/** Shared shell for /terms-of-service, /privacy-policy and /info. */
export function LegalPage({
  title,
  lead,
  body,
  legal = true,
}: {
  title: string;
  lead?: string;
  body: string;
  /** Legal pages show the draft notice until `SITE.legalReviewed` is true. */
  legal?: boolean;
}) {
  return (
    <div className="mx-auto w-full max-w-3xl min-w-0 px-4 py-10 sm:px-6 md:py-14">
      <h1 className="text-3xl font-bold tracking-tight sm:text-4xl">{title}</h1>
      {lead && <p className="text-muted-foreground mt-3 leading-7">{lead}</p>}
      {legal && !SITE.legalReviewed && (
        <p
          role="note"
          className="bg-muted text-muted-foreground mt-6 rounded-lg border border-dashed px-3 py-2 text-xs leading-5"
        >
          Draft: this text has not yet been reviewed by a qualified person.
        </p>
      )}
      <div className="mt-6 min-w-0">
        <Markdown content={body} />
      </div>
    </div>
  );
}
