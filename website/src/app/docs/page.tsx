import { redirect } from "next/navigation";
import { LATEST_DOC_VERSION } from "@/lib/docs-versions";

/**
 * /docs redirects to the current documentation version so every page URL
 * is version-explicit: /docs/0.5.0/...
 */
export default function DocsIndexPage() {
  redirect(`/docs/${LATEST_DOC_VERSION}`);
}
