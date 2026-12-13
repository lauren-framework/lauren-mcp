import type { Metadata } from "next";
import { LegalPage } from "@/components/site/legal-page";
import { INFO_MD } from "@/lib/legal";
import { buildMetadata } from "@/lib/seo";
import { SITE } from "@/site.config";

export const metadata: Metadata = buildMetadata({
  title: "Info",
  description: `About ${SITE.name}: what it is, who runs this site, where the source lives and how to reach us.`,
  path: "/info",
});

export default function InfoPage() {
  return <LegalPage title={`About ${SITE.name}`} body={INFO_MD} legal={false} />;
}
