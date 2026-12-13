import type { Metadata } from "next";
import { LegalPage } from "@/components/site/legal-page";
import { PRIVACY_MD } from "@/lib/legal";
import { buildMetadata } from "@/lib/seo";
import { SITE } from "@/site.config";

export const metadata: Metadata = buildMetadata({
  title: "Privacy Policy",
  description: `What personal data the ${SITE.name} website collects, why, who sees it and how to exercise your rights.`,
  path: "/privacy-policy",
});

export default function PrivacyPolicyPage() {
  return <LegalPage title="Privacy Policy" body={PRIVACY_MD} />;
}
