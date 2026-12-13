import type { JsonLdNode } from "@/lib/structured-data";

/**
 * Renders a JSON-LD block. `data` is built from `site.config.ts` and literals, never
 * from user input; the `<` escape keeps a stray `</script>` out of the payload anyway.
 */
export function JsonLd({ data }: { data: JsonLdNode | JsonLdNode[] }) {
  const json = JSON.stringify(data).replace(/</g, "\\u003c");
  return (
    <script
      type="application/ld+json"
      dangerouslySetInnerHTML={{ __html: json }}
    />
  );
}
