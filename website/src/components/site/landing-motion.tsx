"use client";

import { useLayoutEffect, useRef } from "react";
import gsap from "gsap";

/**
 * Landing-page motion.
 *
 * GSAP core only (no plugins): a hero entrance timeline, a scroll reveal driven by
 * IntersectionObserver, and one hover micro-interaction on the primary call to action.
 *
 * Four rules this follows:
 *  - **No flash.** The stylesheet sets `opacity: 0` on `[data-anim]` under
 *    `no-preference`, so the server-rendered hero never paints and *then* blinks out
 *    when GSAP takes over. `<noscript>` in the layout undoes it without JavaScript.
 *  - **`fromTo`, never `from`.** With the CSS pre-state in place, `from()` reads the
 *    current value (0) as its end state and animates 0 to 0, leaving the hero invisible.
 *    `fromTo` states both ends explicitly.
 *  - **Nothing animates for someone who asked it not to.** A single
 *    `gsap.matchMedia()` handler branches on `prefers-reduced-motion`, so exactly one
 *    path runs — two separate `mm.add(query)` calls could let the reduce branch's
 *    `gsap.set` fire after the full-motion timeline.
 *  - **Everything is scoped and reverted.** The effect lives inside `gsap.context()`,
 *    so `ctx.revert()` on unmount kills tweens and restores the inline styles.
 *
 * Targets are found by `data-anim` attribute, so styling stays in Tailwind.
 */

const EASE_OUT = "power3.out";

export function LandingMotion({ children }: { children: React.ReactNode }) {
  const root = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    const el = root.current;
    if (!el) return;

    const ctx = gsap.context(() => {
      const mm = gsap.matchMedia();

      mm.add(
        {
          reduce: "(prefers-reduced-motion: reduce)",
          full: "(prefers-reduced-motion: no-preference)",
        },
        (context) => {
          const { reduce } = context.conditions as { reduce: boolean };

          if (reduce) {
            // Land on the final state immediately. No hero timeline, no reveals.
            gsap.set("[data-anim]", { clearProps: "all", opacity: 1, y: 0 });
            return;
          }

          // ---- Hero: one timeline, not a chain of delays ----------------------
          // Badges -> headline -> copy -> buttons, each overlapping the previous.
          const tl = gsap.timeline({ defaults: { ease: EASE_OUT, duration: 0.7 } });
          tl.fromTo(
            "[data-anim='hero-badge']",
            { y: 10, opacity: 0 },
            { y: 0, opacity: 1, stagger: 0.06 },
          )
            .fromTo(
              "[data-anim='hero-title']",
              { y: 22, opacity: 0 },
              { y: 0, opacity: 1, duration: 0.85 },
              "-=0.45",
            )
            .fromTo(
              "[data-anim='hero-copy']",
              { y: 16, opacity: 0 },
              { y: 0, opacity: 1 },
              "-=0.6",
            )
            .fromTo(
              "[data-anim='hero-cta'] > *",
              { y: 12, opacity: 0 },
              { y: 0, opacity: 1, stagger: 0.07 },
              "-=0.55",
            );

          // ---- Scroll reveal: transform + opacity only, so nothing reflows ----
          const reveals = gsap.utils.toArray<HTMLElement>("[data-anim='reveal']");
          const io = new IntersectionObserver(
            (entries) => {
              const visible = entries
                .filter((entry) => entry.isIntersecting)
                .map((entry) => entry.target as HTMLElement)
                // Document order, so a grid staggers left-to-right regardless of the
                // order the observer reports entries in.
                .sort((a, b) => reveals.indexOf(a) - reveals.indexOf(b));
              if (!visible.length) return;

              gsap.to(visible, {
                y: 0,
                opacity: 1,
                duration: 0.65,
                ease: EASE_OUT,
                stagger: 0.07,
                overwrite: "auto",
              });
              visible.forEach((node) => io.unobserve(node));
            },
            { rootMargin: "0px 0px -12% 0px", threshold: 0.15 },
          );
          reveals.forEach((node) => io.observe(node));

          // ---- CTA micro-interaction -----------------------------------------
          // quickTo gives a reusable interpolator instead of a tween per mouseenter.
          const cleanups: Array<() => void> = [];
          gsap.utils.toArray<HTMLElement>("[data-anim='cta']").forEach((cta) => {
            const arrow = cta.querySelector<HTMLElement>("[data-anim='cta-arrow']");
            if (!arrow) return;

            const xTo = gsap.quickTo(arrow, "x", { duration: 0.25, ease: "power2.out" });
            const yTo = gsap.quickTo(cta, "y", { duration: 0.25, ease: "power2.out" });

            const enter = () => {
              xTo(4);
              yTo(-1);
            };
            const leave = () => {
              xTo(0);
              yTo(0);
            };
            cta.addEventListener("mouseenter", enter);
            cta.addEventListener("mouseleave", leave);
            cta.addEventListener("focusin", enter);
            cta.addEventListener("focusout", leave);

            cleanups.push(() => {
              cta.removeEventListener("mouseenter", enter);
              cta.removeEventListener("mouseleave", leave);
              cta.removeEventListener("focusin", enter);
              cta.removeEventListener("focusout", leave);
            });
          });

          return () => {
            io.disconnect();
            cleanups.forEach((fn) => fn());
          };
        },
      );
    }, el);

    return () => ctx.revert();
  }, []);

  return <div ref={root}>{children}</div>;
}
