import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import "./globals.css";
import { OG_IMAGE_PATH, SITE_ORIGIN } from "@/lib/seo";
import { SITE } from "@/site.config";
import { Providers } from "@/components/providers";
import { SiteFooter } from "@/components/site/site-footer";
import { SiteHeader } from "@/components/site/site-header";
import { JsonLd } from "@/components/json-ld";
import { organizationLd, softwareLd, websiteLd } from "@/lib/structured-data";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  // Makes every relative canonical / Open Graph URL absolute. Pages build theirs with
  // `buildMetadata` (src/lib/seo.ts) because Next replaces, not merges, openGraph per page.
  metadataBase: new URL(SITE_ORIGIN),
  title: {
    default: `${SITE.name} — ${SITE.tagline}`,
    template: `%s · ${SITE.name}`,
  },
  description: SITE.description,
  applicationName: SITE.name,
  authors: [{ name: SITE.operator }],
  creator: SITE.operator,
  publisher: SITE.operator,
  category: "Developer Tools",
  keywords: [
    "Model Context Protocol",
    "MCP",
    "MCP server",
    "MCP client",
    "Python MCP",
    "Lauren framework",
    "AI agent tools",
    "Streamable HTTP",
    "JSON-RPC",
  ],
  openGraph: {
    type: "website",
    siteName: SITE.name,
    locale: "en_US",
    title: `${SITE.name} — ${SITE.tagline}`,
    description: SITE.description,
    url: SITE_ORIGIN,
    images: [{ url: `${SITE_ORIGIN}${OG_IMAGE_PATH}`, width: 1200, height: 630, alt: `${SITE.name} — ${SITE.tagline}` }],
  },
  twitter: {
    card: "summary_large_image",
    title: `${SITE.name} — ${SITE.tagline}`,
    description: SITE.description,
    images: [`${SITE_ORIGIN}${OG_IMAGE_PATH}`],
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <noscript>
          {/* Without JS the motion never runs, so nothing may stay hidden. */}
          <style>{`[data-anim]{opacity:1 !important;transform:none !important}`}</style>
        </noscript>
        {/* JSON-LD must live inside <head> (or <body>): React rejects a <script>
            that is a direct child of <html>, and that error breaks hydration —
            which silently stops every client-side effect on the page. */}
        <JsonLd data={[organizationLd(), websiteLd(), softwareLd()]} />
      </head>
      <body
        className={`${geistSans.variable} ${geistMono.variable} bg-background text-foreground antialiased`}
      >
        <Providers>
          <div className="flex min-h-screen flex-col">
            <SiteHeader />
            <main className="flex-1">{children}</main>
            <SiteFooter />
          </div>
        </Providers>
      </body>
    </html>
  );
}
