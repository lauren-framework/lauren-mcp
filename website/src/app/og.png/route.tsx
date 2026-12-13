import { ImageResponse } from "next/og";
import { SITE } from "@/site.config";

/**
 * The default Open Graph / Twitter card, served at /og.png (1200x630 PNG) and generated at build
 * time from the site name and tagline. A real `.png` path (not Next's extension-less
 * `opengraph-image` convention) so static hosts send `Content-Type: image/png`, which crawlers
 * check. To use a designed image instead, delete this folder and put a 1200x630 PNG at
 * `website/public/og.png` — see DEPLOYMENT.md.
 */
export const dynamic = "force-static";

const size = { width: 1200, height: 630 };

export function GET() {
  return new ImageResponse(
    (
      <div
        style={{
          width: "100%",
          height: "100%",
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
          padding: 80,
          background: "linear-gradient(140deg, #0f172a 0%, #131c31 55%, #16233a 100%)",
          color: "#f8fafc",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 28 }}>
          <svg width="88" height="88" viewBox="0 0 64 64" fill="none">
            <rect width="64" height="64" rx="14" fill="#1e293b" />
            <path d="M14 40V24" stroke="#22c55e" strokeWidth="5" strokeLinecap="round" />
            <path d="M14 32h10" stroke="#22c55e" strokeWidth="5" strokeLinecap="round" />
            <circle cx="38" cy="24" r="5" fill="#22c55e" />
            <circle cx="38" cy="40" r="5" fill="#22c55e" />
            <circle cx="52" cy="32" r="5" fill="#22c55e" />
            <path
              d="M24 32h9M43 24l7 6M43 40l7-6"
              stroke="#94a3b8"
              strokeWidth="2.5"
              strokeLinecap="round"
            />
          </svg>
          <div style={{ fontSize: 34, fontWeight: 600, color: "#94a3b8", letterSpacing: 1 }}>
            Model Context Protocol for Lauren
          </div>
        </div>

        <div style={{ display: "flex", flexDirection: "column" }}>
          <div style={{ fontSize: 108, fontWeight: 800, letterSpacing: -3 }}>{SITE.name}</div>
          <div style={{ fontSize: 42, color: "#94a3b8", marginTop: 18, maxWidth: 900 }}>
            {SITE.tagline}
          </div>
        </div>

        <div style={{ display: "flex", gap: 40, fontSize: 26, color: "#64748b" }}>
          <span>{SITE.installCommand}</span>
          <span style={{ color: "#22c55e" }}>Python 3.11+</span>
          <span>Streamable HTTP · SSE · WebSocket</span>
        </div>
      </div>
    ),
    size
  );
}
