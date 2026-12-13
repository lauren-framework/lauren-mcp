/**
 * Server-only logic for the contact form (`src/app/api/contact/route.ts`).
 *
 * Delivery, in order of preference, all from the server environment:
 *   1. Resend email:  RESEND_API_KEY + CONTACT_TO_EMAIL + CONTACT_FROM_EMAIL
 *   2. Webhook:       CONTACT_WEBHOOK_URL (any endpoint that accepts a JSON POST: Slack/Discord
 *                     incoming webhook, Zapier, Formspree, your own service)
 * With neither configured the route answers 503 and the page falls back to a `mailto:` link, so a
 * message is never silently dropped. Nothing is stored by this site.
 */
import { z } from "zod";
import { SITE } from "@/site.config";

export const MAX_NAME = 100;
export const MAX_EMAIL = 200;
export const MAX_MESSAGE = 4000;
export const MIN_MESSAGE = 10;
export const RATE_LIMIT_REQUESTS = 5;
export const RATE_LIMIT_WINDOW_MS = 10 * 60 * 1000;

/** `website` is the honeypot: real users never see or fill it; bots do. */
export const contactSchema = z.object({
  name: z.string().trim().min(1, "Please tell us your name.").max(MAX_NAME),
  email: z.string().trim().email("Please enter a valid email address.").max(MAX_EMAIL),
  message: z
    .string()
    .trim()
    .min(MIN_MESSAGE, `Please write at least ${MIN_MESSAGE} characters.`)
    .max(MAX_MESSAGE),
  website: z.string().max(200).optional().default(""),
});
export type ContactInput = z.infer<typeof contactSchema>;

export type Delivery = "email" | "webhook" | null;

export function deliveryMethod(env: NodeJS.ProcessEnv = process.env): Delivery {
  const has = (k: string) => (env[k] ?? "").trim().length > 0;
  if (has("RESEND_API_KEY") && has("CONTACT_TO_EMAIL") && has("CONTACT_FROM_EMAIL")) return "email";
  if (has("CONTACT_WEBHOOK_URL")) return "webhook";
  return null;
}

const hits = new Map<string, number[]>();

/** Per-instance, in-memory: a courtesy limit against accidental floods, not a security boundary. */
export function rateLimited(clientId: string, now = Date.now()): boolean {
  const recent = (hits.get(clientId) ?? []).filter((t) => now - t < RATE_LIMIT_WINDOW_MS);
  if (recent.length >= RATE_LIMIT_REQUESTS) {
    hits.set(clientId, recent);
    return true;
  }
  recent.push(now);
  hits.set(clientId, recent);
  return false;
}

/** Strip control characters and CR/LF so a field can never inject headers or forge extra lines. */
function oneLine(value: string): string {
  return value.replace(/[\u0000-\u001f\u007f]+/g, " ").trim();
}

export async function deliver(input: ContactInput, env: NodeJS.ProcessEnv = process.env): Promise<boolean> {
  const method = deliveryMethod(env);
  const name = oneLine(input.name);
  const email = oneLine(input.email);
  const text = `New message from the ${SITE.name} website\n\nFrom: ${name} <${email}>\n\n${input.message}`;
  try {
    if (method === "email") {
      const res = await fetch("https://api.resend.com/emails", {
        method: "POST",
        headers: {
          Authorization: `Bearer ${env.RESEND_API_KEY}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          from: env.CONTACT_FROM_EMAIL,
          to: [env.CONTACT_TO_EMAIL],
          reply_to: email,
          subject: `[${SITE.name}] Message from ${name}`.slice(0, 200),
          text,
        }),
        signal: AbortSignal.timeout(15_000),
      });
      return res.ok;
    }
    if (method === "webhook") {
      const res = await fetch(env.CONTACT_WEBHOOK_URL as string, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        // `text`/`content` cover Slack and Discord; the structured fields serve everything else.
        body: JSON.stringify({ text, content: text.slice(0, 1900), site: SITE.name, name, email, message: input.message }),
        signal: AbortSignal.timeout(15_000),
      });
      return res.ok;
    }
  } catch {
    return false;
  }
  return false;
}
