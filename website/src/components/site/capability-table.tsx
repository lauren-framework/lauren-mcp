/**
 * Tool capability table, adapted from CPNUI's `agent-execution-table`
 * (ai-agent-platforms). The original is client-side with row selection and
 * hardcoded violet; this is a server component with theme tokens, because the data is
 * static and nothing here needs interactivity.
 */
import { Badge } from "@/components/ui/badge";

export interface CapabilityRow {
  name: string;
  detail: string;
  value: string;
  status: string;
}

export function CapabilityTable({
  title,
  rows,
  caption,
}: {
  title: string;
  rows: CapabilityRow[];
  caption?: string;
}) {
  return (
    <section aria-label={title} className="border-border overflow-hidden rounded-xl border">
      <header className="border-border flex flex-wrap items-baseline justify-between gap-3 border-b p-4">
        <h3 className="text-base font-semibold">{title}</h3>
        <span className="text-muted-foreground text-xs">{rows.length} entries</span>
      </header>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[34rem] text-left text-sm">
          <caption className="sr-only">{caption ?? title}</caption>
          <thead className="bg-muted/50 text-muted-foreground text-xs">
            <tr>
              <th scope="col" className="px-4 py-3 font-medium">
                Item
              </th>
              <th scope="col" className="px-4 py-3 font-medium">
                What it does
              </th>
              <th scope="col" className="px-4 py-3 font-medium">
                Signature
              </th>
              <th scope="col" className="px-4 py-3 font-medium">
                Kind
              </th>
            </tr>
          </thead>
          <tbody className="divide-border divide-y">
            {rows.map((row) => (
              <tr key={row.name} className="hover:bg-muted/40">
                <th scope="row" className="px-4 py-3 text-left font-mono text-[13px] font-medium">
                  {row.name}
                </th>
                <td className="text-muted-foreground px-4 py-3">{row.detail}</td>
                <td className="text-muted-foreground max-w-56 truncate px-4 py-3 font-mono text-[12px]">
                  {row.value}
                </td>
                <td className="px-4 py-3">
                  <Badge variant="outline">{row.status}</Badge>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
