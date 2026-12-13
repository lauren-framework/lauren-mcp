#!/usr/bin/env node
/**
 * Mobile-friendliness gate. Fails (exit 1) when any page overflows a phone
 * viewport, when navigation is unreachable on a phone, or when an MCP
 * playground response widens the page. Run against a running site:
 *
 *   node scripts/check-mobile.mjs [base-url]      (default http://localhost:3000)
 *
 * One-time browser install: `npx playwright install chromium`.
 *
 * What it asserts, at 320, 375 and 414 px wide:
 *   1. <meta name="viewport"> is present.
 *   2. No page has horizontal overflow (documentElement.scrollWidth <= width),
 *      and no element pokes past the right edge outside a scroll container.
 *      Pages: home, docs overview, and every doc page of the latest version.
 *   3. The header hamburger is visible and opens a navigation drawer; on a
 *      docs page the "Browse documentation" drawer opens and lists pages.
 *   4. On the home page, sending every MCP playground preset keeps the page
 *      inside the viewport (a long JSON response must scroll inside its box,
 *      not widen the layout).
 *   5. The footer pages (/info, /terms-of-service, /privacy-policy, /contact) fit the viewport too,
 *      and a very long contact message does not widen the page.
 *   6. Every doc page shows its version tag and a "Copy page" control.
 *   7. If the docs chat is installed, its panel (driven against a mocked /api/chat, so no
 *      API key or network is needed) stays inside the viewport with a long answer and question.
 */
import { chromium } from "playwright";

const base = (process.argv[2] ?? "http://localhost:3000").replace(/\/$/, "");
const WIDTHS = [320, 375, 414];
const failures = [];
const fail = (msg) => {
  failures.push(msg);
  console.error(`FAIL ${msg}`);
};

const overflow = () => {
  const w = document.documentElement.clientWidth;
  const bad = [];
  document.querySelectorAll("body *").forEach((el) => {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.right <= w + 1) return;
    for (let a = el.parentElement; a && a !== document.body; a = a.parentElement) {
      const o = getComputedStyle(a).overflowX;
      if (o !== "visible") return; // contained by a scroll/clip box
    }
    bad.push(`${el.tagName.toLowerCase()}.${String(el.className).slice(0, 40)} right=${Math.round(r.right)}`);
  });
  return { sw: document.documentElement.scrollWidth, w, bad: bad.slice(0, 4) };
};

async function docPaths() {
  const meta = await (await fetch(`${base}/api/docs`)).json();
  const version = meta.latest;
  const slugs = meta.sections.flatMap((s) => s.docs.map((d) => d.slug));
  return slugs.map((s) => (s === "index" ? `/docs/${version}` : `/docs/${version}/${s}`));
}

// Container-friendly launch flags. Chromium's default multi-process model spawns one
// renderer per page plus a GPU process; in a memory-constrained container that is what
// makes it die mid-run ("Target page, context or browser has been closed"). These flags
// cut the process count and the shared-memory reliance without affecting layout, which
// is all this gate measures.
const browser = await chromium.launch({
  args: [
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--disable-extensions",
    "--js-flags=--max-old-space-size=512",
  ],
});
try {
  const docs = await docPaths();
  if (docs.length === 0) {
    console.error(
      `FAIL ${base}/api/docs lists no pages: the server cannot find the docs (copy docs/ to website/repo-docs before building) or is not the full-server build`
    );
    process.exit(1);
  }
  for (const width of WIDTHS) {
    const ctx = await browser.newContext({
      viewport: { width, height: 800 },
      isMobile: true,
      hasTouch: true,
    });
    const page = await ctx.newPage();
    const tag = `@${width}px`;

    for (const path of ["/", "/info", "/terms-of-service", "/privacy-policy", "/contact", ...docs]) {
      await page.goto(base + path, { waitUntil: "networkidle" });
      if ((await page.locator('meta[name="viewport"]').count()) === 0) {
        fail(`${path} ${tag}: no <meta name="viewport">`);
      }
      const o = await page.evaluate(overflow);
      if (o.sw > o.w || o.bad.length) {
        fail(`${path} ${tag}: overflow scrollWidth=${o.sw} > ${o.w} ${o.bad.join("; ")}`);
      }
      if (path.startsWith("/docs/")) {
        if ((await page.getByText(/Copy page/i).count()) === 0) {
          fail(`${path} ${tag}: no "Copy page" control`);
        }
        if ((await page.getByText(/^v\d/).count()) === 0) {
          fail(`${path} ${tag}: no version tag on the page`);
        }
      }
    }

    // Navigation reachable on a phone.
    await page.goto(base + (docs[1] ?? docs[0]), { waitUntil: "networkidle" });
    const burger = page.getByRole("button", { name: /open navigation menu/i });
    if (!(await burger.isVisible())) fail(`header hamburger not visible ${tag}`);
    else {
      await burger.click();
      if (!(await page.getByRole("navigation", { name: /mobile main/i }).isVisible())) {
        fail(`hamburger did not open the nav drawer ${tag}`);
      }
      await page.keyboard.press("Escape");
    }
    const browse = page.getByText("Browse documentation");
    if (!(await browse.isVisible())) fail(`"Browse documentation" not visible ${tag}`);
    else {
      await browse.click();
      if ((await page.getByRole("navigation", { name: /^documentation$/i }).count()) === 0) {
        fail(`docs drawer did not open ${tag}`);
      }
    }

    // MCP playground responses must not widen the page.
    await page.goto(base + "/", { waitUntil: "networkidle" });
    const presets = page.locator("#mcp button.font-mono");
    const n = await presets.count();
    for (let i = 0; i < n; i++) {
      await presets.nth(i).click();
      await page.getByText("Send request").click();
      await page.waitForTimeout(700);
      const o = await page.evaluate(overflow);
      if (o.sw > o.w) {
        fail(`MCP preset #${i} ${tag}: page widened to ${o.sw}px (> ${o.w})`);
      }
    }
    // Contact form: a long unbroken message must not widen the page, and the form must be usable.
    await page.goto(base + "/contact", { waitUntil: "networkidle" });
    const msg = page.getByLabel("Message");
    if ((await msg.count()) > 0) {
      await msg.fill("y".repeat(3000));
      const o = await page.evaluate(overflow);
      if (o.sw > o.w || o.bad.length) fail(`/contact long message ${tag}: overflow scrollWidth=${o.sw} > ${o.w}`);
      if (!(await page.getByRole("button", { name: /send message/i }).isVisible())) {
        fail(`/contact submit button not visible ${tag}`);
      }
    }

    // Docs chat (only when installed): drive the real widget against a mocked
    // /api/chat so no key or network is needed. A long unbreakable answer and a
    // long unbreakable question must not widen the page.
    const chat = await ctx.newPage();
    const long = "x".repeat(400);
    await chat.route("**/api/chat", async (route) => {
      if (route.request().method() === "GET") {
        return route.fulfill({ json: { enabled: true, model: "openrouter/free" } });
      }
      const delta = `Answer with a long token ${long} and code:\n\n\`\`\`\n${long}${long}\n\`\`\`\n`;
      return route.fulfill({
        status: 200,
        headers: {
          "content-type": "text/event-stream",
          "x-chat-sources": encodeURIComponent(JSON.stringify([{ slug: "index", title: "Overview" }])),
        },
        body: `data: ${JSON.stringify({ choices: [{ delta: { content: delta } }] })}\n\ndata: [DONE]\n\n`,
      });
    });
    await chat.goto(base + "/", { waitUntil: "networkidle" });
    const ask = chat.getByRole("button", { name: /ask the docs/i });
    // The widget probes /api/chat after hydration; give it a moment to appear.
    await ask.first().waitFor({ timeout: 4000 }).catch(() => {});
    if ((await ask.count()) === 0) {
      if (width === WIDTHS[0]) console.log("chat gate: skipped (chat widget not installed)");
    } else {
      await ask.click();
      const box = chat.getByLabel("Your question");
      await box.fill(long + long);
      await chat.getByRole("button", { name: /send question/i }).click();
      await chat.getByText(/Answer with a long token/).waitFor({ timeout: 5000 }).catch(() => {
        fail(`chat answer never rendered ${tag}`);
      });
      const o = await chat.evaluate(overflow);
      if (o.sw > o.w || o.bad.length) fail(`chat panel ${tag}: overflow scrollWidth=${o.sw} > ${o.w} ${o.bad.join("; ")}`);
      if (!(await box.isVisible())) fail(`chat input not visible ${tag}`);
    }
    await chat.close();
    await ctx.close();
  }
} finally {
  await browser.close();
}

if (failures.length) {
  console.error(`\nmobile gate: ${failures.length} failure(s)`);
  process.exit(1);
}
console.log("mobile gate: OK (no overflow, nav reachable, version tag + copy control on every doc page)");
