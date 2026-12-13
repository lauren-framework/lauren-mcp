import type { Metadata } from "next";
import Link from "next/link";
import { ArrowRight, BookCopy, Bot, ShieldCheck, TerminalSquare } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Markdown } from "@/components/markdown";
import { McpPlayground } from "@/components/site/mcp-playground";
import { LATEST_DOC_VERSION, PROJECT_VERSION } from "@/lib/docs-versions";
import { buildMetadata } from "@/lib/seo";
import { QUICKSTART_MD, SITE } from "@/site.config";
import { JsonLd } from "@/components/json-ld";
import { faqLd } from "@/lib/structured-data";
import { FAQ_ITEMS } from "@/lib/faq";
import { CapabilityTable } from "@/components/site/capability-table";
import { TransportStatusBoard } from "@/components/site/transport-status-board";
import { LandingMotion } from "@/components/site/landing-motion";

/** Icons cycle over the configured features so `site.config.ts` stays data-only. */
const ICONS = [ShieldCheck, BookCopy, Bot];

const MCP_CONFIG_MD = `Add the server to an MCP-capable client:

\`\`\`json
{
  "mcpServers": {
    "${SITE.mcpName}": {
      "type": "http",
      "url": "${SITE.siteUrl || "https://your-host"}/api/mcp"
    }
  }
}
\`\`\`

The server is stateless and read-only. It exposes **tools** (\`list_doc_versions\`, \`list_docs\`, \`get_doc\`, \`search_docs\`, \`get_quickstart\`, \`get_api_reference\`, \`get_changelog\` — each documentation tool accepts an optional \`version\` argument) and **resources** (\`${SITE.mcpName}://docs/<version>/<slug>\`). Prefer plain HTTP? Every page is raw markdown at \`/api/docs/${LATEST_DOC_VERSION}/<page>.md\`.`;

export const metadata: Metadata = {
  ...buildMetadata({
    title: `${SITE.name} — ${SITE.tagline}`,
    description: SITE.description,
    path: "/",
    fullTitle: `${SITE.name} — ${SITE.tagline}`,
  }),
  // The home page owns the whole title (no " · name" suffix).
  title: { absolute: `${SITE.name} — ${SITE.tagline}` },
};

export default function Home() {
  return (
    <LandingMotion>
      <div className="flex flex-col">
      {/* Hero */}
      <section className="border-border border-b bg-gradient-to-b from-emerald-500/5 via-transparent to-transparent">
        <div className="mx-auto flex max-w-7xl flex-col items-start gap-6 px-4 py-12 sm:px-6 md:py-28">
          <div className="flex flex-wrap items-center gap-2" data-anim="hero-badge">
            <Badge variant="secondary" className="font-mono">
              v{PROJECT_VERSION}
            </Badge>
            {SITE.runtimeSupport && (
              <Badge variant="secondary" className="font-mono">
                {SITE.runtimeSupport}
              </Badge>
            )}
          </div>
          <h1 className="max-w-3xl text-3xl font-bold tracking-tight sm:text-5xl" data-anim="hero-title">
            {SITE.name}
            <span className="text-emerald-500">.</span>{" "}
            <span className="text-muted-foreground">{SITE.tagline}</span>
          </h1>
          <p className="text-muted-foreground max-w-2xl text-lg leading-8" data-anim="hero-copy">
            {SITE.description}
          </p>
          <div className="flex flex-wrap gap-3" data-anim="hero-cta">
            <Button asChild size="lg" className="gap-2" data-anim="cta">
              <Link href={`/docs/${LATEST_DOC_VERSION}/${SITE.slugs.gettingStarted}`}>
                Get started
                <ArrowRight className="size-4" data-anim="cta-arrow" />
              </Link>
            </Button>
            <Button asChild size="lg" variant="outline">
              <Link href={`/docs/${LATEST_DOC_VERSION}`}>Browse the docs</Link>
            </Button>
            <Button asChild size="lg" variant="ghost">
              <a href="#mcp" className="gap-2">
                <TerminalSquare className="size-4" />
                MCP endpoint
              </a>
            </Button>
          </div>
        </div>
      </section>

      {/* Features */}
      <section className="mx-auto w-full max-w-7xl px-4 py-10 sm:px-6 md:py-16">
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 [&>*]:min-w-0">
          {SITE.features.map((feature, i) => {
            const Icon = ICONS[i % ICONS.length];
            return (
              <Card key={feature.title} className="p-6" data-anim="reveal">
                <CardHeader className="p-0">
                  <Icon className="mb-3 size-6 text-emerald-600 dark:text-emerald-400" />
                  <CardTitle className="text-base">{feature.title}</CardTitle>
                </CardHeader>
                <CardContent className="p-0">
                  <CardDescription className="leading-6">{feature.body}</CardDescription>
                </CardContent>
              </Card>
            );
          })}
        </div>
      </section>

      {/* Quickstart */}
      <section className="border-border bg-muted/30 border-y">
        <div className="mx-auto grid max-w-7xl gap-8 px-4 py-10 sm:px-6 md:py-16 lg:grid-cols-[1fr_1.2fr] lg:items-start [&>*]:min-w-0">
          <div className="space-y-4">
            <h2 className="text-2xl font-semibold tracking-tight" data-anim="reveal">Quickstart</h2>
            <p className="text-muted-foreground leading-7">
              The shortest path from nothing to a working {SITE.name}. Every page of
              these docs is version-tagged and copyable as markdown.
            </p>
            <Button asChild variant="outline" className="gap-2">
              <Link href={`/docs/${LATEST_DOC_VERSION}/${SITE.slugs.gettingStarted}`}>
                Read the full guide
                <ArrowRight className="size-4" />
              </Link>
            </Button>
          </div>
          <Markdown content={QUICKSTART_MD} />
        </div>
      </section>

      {/* MCP endpoint */}
      <section
        id="mcp"
        className="mx-auto w-full max-w-7xl scroll-mt-20 px-4 py-10 sm:px-6 md:py-16"
      >
        <div className="mb-8 space-y-3">
          <Badge variant="secondary" className="font-mono">
            Model Context Protocol
          </Badge>
          <h2 className="text-2xl font-semibold tracking-tight">
            An MCP endpoint for agents: <code className="font-mono text-xl">/api/mcp</code>
          </h2>
          <p className="text-muted-foreground max-w-3xl leading-7">
            The website exposes the {SITE.name} documentation over the Model Context
            Protocol (Streamable HTTP, JSON-RPC 2.0). Wire it into your editor or agent
            and the docs travel with the tools.
          </p>
        </div>
        <div className="grid gap-6 lg:grid-cols-[1.1fr_1fr] lg:items-start [&>*]:min-w-0">
          <McpPlayground />
          <Markdown content={MCP_CONFIG_MD} />
        </div>
      </section>

      {/* Transports + decorator surface, using adapted CPNUI blocks */}
      <section className="border-border border-t">
        <div className="mx-auto max-w-7xl space-y-8 px-4 py-12 sm:px-6 md:py-16">
          <div className="space-y-3">
            <h2 className="text-2xl font-semibold tracking-tight" data-anim="reveal">
              One server class, three transports
            </h2>
            <p className="text-muted-foreground max-w-3xl leading-7">
              <code className="font-mono">transport=&quot;all&quot;</code> mounts every
              endpoint on the same Lauren app. Point a host at whichever one it speaks.
            </p>
          </div>
          <div className="grid gap-6 lg:grid-cols-[1fr_1.1fr] lg:items-start [&>*]:min-w-0">
            <TransportStatusBoard
              transports={[
                { id: "ws", name: "WebSocket", endpoint: "/mcp/ws", status: "Operational", latency: "persistent" },
                { id: "sse", name: "HTTP + SSE", endpoint: "/mcp/sse", status: "Operational", latency: "2024-11-05" },
                { id: "http", name: "Streamable HTTP", endpoint: "/mcp/", status: "Operational", latency: "recommended" },
                { id: "stdio", name: "stdio", endpoint: "lmcp run --stdio", status: "Operational", latency: "local host" },
              ]}
            />
            <CapabilityTable
              title="Decorator surface"
              caption="The decorators lauren-mcp exposes and what each one produces"
              rows={[
                { name: "@mcp_server", detail: "Declare an MCP endpoint on a class", value: '@mcp_server("/mcp")', status: "class" },
                { name: "@mcp_tool", detail: "Expose a method as a tool", value: "@mcp_tool(timeout=30.0)", status: "method" },
                { name: "@mcp_resource", detail: "Serve a readable URI or template", value: '@mcp_resource("/files/{+p}")', status: "method" },
                { name: "@mcp_prompt", detail: "Build a reusable prompt", value: '@mcp_prompt(name="x")', status: "method" },
                { name: "@mcp_lifespan", detail: "Open shared state once, close it at shutdown", value: "@mcp_lifespan", status: "method" },
              ]}
            />
          </div>
        </div>
      </section>

      {/* FAQ — mirrored into FAQPage structured data for answer engines */}
      <section
        id="faq"
        className="border-border border-t bg-muted/30"
        aria-labelledby="faq-heading"
      >
        <div className="mx-auto max-w-4xl px-4 py-12 sm:px-6 md:py-16">
          <h2 id="faq-heading" className="text-2xl font-semibold tracking-tight" data-anim="reveal">
            Frequently asked questions
          </h2>
          <JsonLd
            data={faqLd(FAQ_ITEMS.map((item) => ({ question: item.question, answer: item.answer })))}
          />
          <dl className="mt-8 space-y-6">
            {FAQ_ITEMS.map((item) => (
              <div key={item.question} className="border-border border-b pb-6 last:border-0">
                <dt className="text-foreground text-base font-semibold">{item.question}</dt>
                <dd className="text-muted-foreground mt-2 text-sm leading-7">{item.answer}</dd>
              </div>
            ))}
          </dl>
        </div>
      </section>
    </div>
    </LandingMotion>
  );
}
