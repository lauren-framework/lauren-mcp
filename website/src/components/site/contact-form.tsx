"use client";

import { useState } from "react";
import { Loader2, Send } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { STATIC_ONLY } from "@/lib/docs-versions";
import { SITE } from "@/site.config";

type Status =
  | { kind: "idle" }
  | { kind: "sending" }
  | { kind: "sent" }
  | { kind: "error"; message: string; fields?: Record<string, string>; mailto?: string | null };

/**
 * Contact form. On static hosts (no /api/contact) it degrades to a mailto link. The hidden
 * `website` field is a honeypot: it is off-screen and skipped by keyboards and screen readers.
 */
export function ContactForm() {
  const [status, setStatus] = useState<Status>({ kind: "idle" });

  if (STATIC_ONLY) {
    return (
      <p className="text-muted-foreground leading-7">
        This is a static deployment without a form handler.{" "}
        {SITE.contactEmail ? (
          <>
            Email us at{" "}
            <a className="text-foreground underline underline-offset-4" href={`mailto:${SITE.contactEmail}`}>
              {SITE.contactEmail}
            </a>
            .
          </>
        ) : (
          "See the project repository for how to reach the maintainers."
        )}
      </p>
    );
  }

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = Object.fromEntries(new FormData(form)) as Record<string, string>;
    setStatus({ kind: "sending" });
    try {
      const res = await fetch("/api/contact", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(data),
      });
      const json = (await res.json().catch(() => ({}))) as {
        ok?: boolean;
        error?: string;
        fields?: Record<string, string>;
        mailto?: string | null;
      };
      if (res.ok && json.ok) {
        form.reset();
        setStatus({ kind: "sent" });
      } else {
        setStatus({
          kind: "error",
          message: json.error ?? `Request failed (${res.status}).`,
          fields: json.fields,
          mailto: json.mailto,
        });
      }
    } catch {
      setStatus({ kind: "error", message: "Network error. Please try again.", mailto: SITE.contactEmail || null });
    }
  }

  const errors = status.kind === "error" ? (status.fields ?? {}) : {};
  const sending = status.kind === "sending";

  return (
    <form onSubmit={onSubmit} noValidate className="min-w-0 space-y-5" aria-describedby="contact-status">
      <div className="space-y-2">
        <Label htmlFor="contact-name">Name</Label>
        <Input
          id="contact-name"
          name="name"
          autoComplete="name"
          required
          maxLength={100}
          aria-invalid={errors.name ? true : undefined}
          aria-describedby={errors.name ? "contact-name-error" : undefined}
        />
        {errors.name && (
          <p id="contact-name-error" className="text-destructive text-sm">
            {errors.name}
          </p>
        )}
      </div>
      <div className="space-y-2">
        <Label htmlFor="contact-email">Email</Label>
        <Input
          id="contact-email"
          name="email"
          type="email"
          autoComplete="email"
          required
          maxLength={200}
          aria-invalid={errors.email ? true : undefined}
          aria-describedby={errors.email ? "contact-email-error" : undefined}
        />
        {errors.email && (
          <p id="contact-email-error" className="text-destructive text-sm">
            {errors.email}
          </p>
        )}
      </div>
      <div className="space-y-2">
        <Label htmlFor="contact-message">Message</Label>
        <Textarea
          id="contact-message"
          name="message"
          rows={6}
          required
          maxLength={4000}
          className="min-w-0"
          aria-invalid={errors.message ? true : undefined}
          aria-describedby={errors.message ? "contact-message-error" : undefined}
        />
        {errors.message && (
          <p id="contact-message-error" className="text-destructive text-sm">
            {errors.message}
          </p>
        )}
      </div>
      {/* Honeypot: hidden from people and assistive tech; bots fill it in. */}
      <div aria-hidden="true" className="absolute -left-[9999px] h-0 w-0 overflow-hidden">
        <label htmlFor="contact-website">Leave this field empty</label>
        <input id="contact-website" name="website" type="text" tabIndex={-1} autoComplete="off" />
      </div>
      <Button type="submit" disabled={sending} className="gap-2">
        {sending ? <Loader2 className="size-4 animate-spin" /> : <Send className="size-4" />}
        Send message
      </Button>
      <div id="contact-status" role="status" aria-live="polite" className="min-h-6 text-sm">
        {status.kind === "sent" && (
          <p className="text-emerald-600 dark:text-emerald-400">Thanks — your message was sent.</p>
        )}
        {status.kind === "error" && (
          <p className="text-destructive break-words">
            {status.message}
            {status.mailto && (
              <>
                {" "}
                <a className="underline underline-offset-4" href={`mailto:${status.mailto}`}>
                  {status.mailto}
                </a>
              </>
            )}
          </p>
        )}
      </div>
    </form>
  );
}
