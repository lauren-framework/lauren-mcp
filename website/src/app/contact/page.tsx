import type { Metadata } from "next";
import { ContactForm } from "@/components/site/contact-form";
import { buildMetadata } from "@/lib/seo";
import { SITE } from "@/site.config";

export const metadata: Metadata = buildMetadata({
  title: "Contact",
  description: `Send a message to the ${SITE.name} maintainers: questions, bug reports, security issues and privacy requests.`,
  path: "/contact",
});

export default function ContactPage() {
  return (
    <div className="mx-auto w-full max-w-xl min-w-0 px-4 py-10 sm:px-6 md:py-14">
      <h1 className="text-3xl font-bold tracking-tight sm:text-4xl">Contact</h1>
      <p className="text-muted-foreground mt-3 leading-7">
        Questions, bug reports or privacy requests about {SITE.name}? Send us a message
        {SITE.contactEmail ? (
          <>
            {" "}
            or write to{" "}
            <a className="text-foreground underline underline-offset-4" href={`mailto:${SITE.contactEmail}`}>
              {SITE.contactEmail}
            </a>
          </>
        ) : null}
        . For bugs and feature requests the project repository is usually fastest.
      </p>
      <div className="relative mt-8">
        <ContactForm />
      </div>
    </div>
  );
}
