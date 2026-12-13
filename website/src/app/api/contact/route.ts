import { NextRequest, NextResponse } from "next/server";
import { contactSchema, deliver, deliveryMethod, rateLimited } from "@/lib/contact";
import { SITE } from "@/site.config";

/**
 * Contact form endpoint. Validates with Zod, drops honeypot hits silently (a bot must not learn it
 * was caught), rate-limits per client, and forwards the message by email or webhook. Answers 503
 * with a mailto fallback when no delivery is configured. Never logs message content.
 */

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const BODY_LIMIT_BYTES = 16 * 1024;

function clientId(request: NextRequest): string {
  return (
    request.headers.get("x-nf-client-connection-ip") ??
    request.headers.get("cf-connecting-ip") ??
    request.headers.get("x-forwarded-for")?.split(",")[0]?.trim() ??
    "unknown"
  );
}

export async function POST(request: NextRequest) {
  const length = Number(request.headers.get("content-length") ?? "0");
  if (Number.isFinite(length) && length > BODY_LIMIT_BYTES) {
    return NextResponse.json({ ok: false, error: "Message too large." }, { status: 413 });
  }
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ ok: false, error: "Invalid request." }, { status: 400 });
  }
  const parsed = contactSchema.safeParse(body);
  if (!parsed.success) {
    const fields = Object.fromEntries(
      parsed.error.issues.map((issue) => [String(issue.path[0] ?? "form"), issue.message])
    );
    return NextResponse.json({ ok: false, error: "Please check the form.", fields }, { status: 400 });
  }
  // Honeypot: pretend success, deliver nothing.
  if (parsed.data.website.trim() !== "") {
    return NextResponse.json({ ok: true });
  }
  if (rateLimited(clientId(request))) {
    return NextResponse.json(
      { ok: false, error: "Too many messages. Please wait a few minutes and try again." },
      { status: 429 }
    );
  }
  if (deliveryMethod() === null) {
    return NextResponse.json(
      {
        ok: false,
        error: "The contact form is not configured on this deployment.",
        mailto: SITE.contactEmail || null,
      },
      { status: 503 }
    );
  }
  if (!(await deliver(parsed.data))) {
    return NextResponse.json(
      { ok: false, error: "We could not send your message. Please email us instead.", mailto: SITE.contactEmail || null },
      { status: 502 }
    );
  }
  return NextResponse.json({ ok: true });
}
