import type { Metadata } from "next";
import { LegalPage } from "@/components/site/legal-page";
import { TERMS_MD } from "@/lib/legal";
import { buildMetadata } from "@/lib/seo";
import { SITE } from "@/site.config";

export const metadata: Metadata = buildMetadata({
  title: "Terms of Service",
  description: `The terms that apply when you use the ${SITE.name} website and documentation.`,
  path: "/terms-of-service",
});

export default function TermsOfServicePage() {
  return <LegalPage title="Terms of Service" body={TERMS_MD} />;
}
