/**
 * Draft legal copy, rendered from `SITE`. These are STARTING POINTS, written to describe what this
 * website actually does, and nothing more. Before launch:
 *
 *  1. Edit them to match the project's real practices (analytics, cookies, hosting region, who the
 *     operator is, governing law).
 *  2. Have a qualified person review them.
 *  3. Set `legalReviewed: true` in `site.config.ts` (this removes the draft notice) and update
 *     `effectiveDate`.
 *
 * They deliberately make no compliance claim (GDPR, CCPA, ...) the site cannot back up.
 */
import { SITE } from "@/site.config";

const email = SITE.contactEmail;

export const TERMS_MD = `
These terms govern your use of the ${SITE.name} website and documentation (the "Site"), operated by
${SITE.operator} ("we", "us"). By using the Site you agree to them. If you do not agree, do not use it.

## The Site and the software

The Site publishes documentation for ${SITE.name}. The software itself is distributed under its own
licence, shown in the project repository; these terms cover only the Site. Documentation is provided
for information and may be incomplete or out of date: check the version tag on each page.

## Acceptable use

Do not attempt to disrupt the Site, probe it for vulnerabilities without permission, send automated
traffic that degrades it, or use the contact form to send unlawful, abusive or unsolicited bulk
messages. Automated retrieval of the documentation through the published raw-markdown and MCP
endpoints is welcome within reasonable rate limits.

## Content and licence

The documentation text and the Site's code are available under the licence stated in the
repository. Trademarks and logos remain the property of their owners.

## No warranty

The Site and its content are provided "as is" and "as available", without warranties of any kind, to
the extent permitted by law. Code samples are examples: review and test them before relying on them.

## Limitation of liability

To the extent permitted by law, ${SITE.operator} is not liable for indirect or consequential loss
arising from your use of the Site or reliance on its documentation.

## Changes

We may update these terms; the date below changes when we do. Continued use after a change means you
accept the new terms.

## Contact

Questions about these terms: ${email ? `[${email}](mailto:${email}) or ` : ""}the [contact form](/contact).

*Effective ${SITE.effectiveDate}.*
`;

export const PRIVACY_MD = `
This policy explains what the ${SITE.name} website (the "Site") does with personal data. The operator
is ${SITE.operator}.

## What we collect

- **Contact messages.** If you use the [contact form](/contact), we receive the name, email address
  and message you type. We use them only to reply to you. They are forwarded to the operator's inbox
  or messaging channel and are not stored in a database by the Site.
- **Server logs.** Like most websites, the hosting provider records technical request data (IP
  address, user agent, requested URL, time) to deliver and secure the Site.
- **Theme preference.** Your light/dark choice is kept in your browser's local storage on your
  device. It is not sent to us.

The Site does not use advertising or cross-site tracking cookies, and this template adds no analytics.
If analytics are added later, this policy must be updated first.

## Why we use it (legal bases)

To answer your messages (our legitimate interest in supporting users) and to operate and secure the
Site (our legitimate interest in running a reliable service).

## Who sees it

- Our hosting provider, as a processor of server logs.
- The email or messaging service that delivers contact messages to us.
- Nobody else, unless the law requires disclosure.

## How long we keep it

Contact messages: only as long as needed to answer you and keep a record of the conversation in the
operator's mailbox. Server logs: according to the hosting provider's retention settings.

## Your choices

You can ask us what we hold about you, to correct it, or to delete it, by writing to
${email ? `[${email}](mailto:${email}) or ` : ""}through the [contact form](/contact). You may also lodge
a complaint with your local data-protection authority.

## Children

The Site is not directed at children and we do not knowingly collect their data.

## Changes

We will update this page when our practices change; the date below changes when we do.

*Effective ${SITE.effectiveDate}.*
`;

export const INFO_MD = `
**${SITE.name}** — ${SITE.tagline}.

${SITE.description}

## About this site

- **What it is:** the documentation website for ${SITE.name}, with every release's docs kept at a
  stable, version-tagged URL.
- **Operated by:** ${SITE.operator}.
- **Source:** ${SITE.repoUrl ? `[${SITE.repoUrl}](${SITE.repoUrl})` : "see the project repository"}.
- **Install:** \`${SITE.installCommand}\`

## For readers and for agents

Every documentation page can be copied as markdown and is also served raw at
\`/api/docs/<version>/<page>.md\`. A machine-readable index is at [/llms.txt](/llms.txt) and an MCP
server at \`/api/mcp\`.

## Get in touch

Use the [contact form](/contact)${email ? ` or write to [${email}](mailto:${email})` : ""}. Legal
documents: [Terms of Service](/terms-of-service) and [Privacy Policy](/privacy-policy).
`;
