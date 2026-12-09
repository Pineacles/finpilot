"use client";

import { useLayoutEffect, useRef } from "react";
import { animate } from "motion/react";
import { COUNT_UP_EASE, COUNT_UP_SECONDS, shouldTween } from "@/lib/count-up";

function reducedMotion(): boolean {
  return typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/** Counts a number on screen from its old value to `value` without re-rendering React: the tween
 *  writes straight into the text of the element the returned ref is attached to. Render that element
 *  with the REAL final text as its only child (so server render, screen readers and a re-render all
 *  see the true value); this hook only moves what is painted in between.
 *
 *  It jumps straight to the target under reduced motion or when `enabled` is false, and a new target
 *  mid-count starts from the number on screen, so it never snaps back. */
export function useCountUpText<T extends HTMLElement = HTMLSpanElement>(value: number, enabled: boolean, format: (n: number) => string, durationMs = COUNT_UP_SECONDS * 1000) {
  const ref = useRef<T>(null);
  const shown = useRef(value);
  const formatRef = useRef(format);
  // Declared first, so it runs before the tween effect below in the same commit.
  useLayoutEffect(() => {
    formatRef.current = format;
  });

  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const from = shown.current;
    if (!shouldTween({ enabled, from, to: value, reducedMotion: reducedMotion() })) {
      shown.current = value;
      el.textContent = formatRef.current(value);
      return;
    }
    el.textContent = formatRef.current(from);
    const controls = animate(from, value, {
      duration: durationMs / 1000,
      ease: COUNT_UP_EASE,
      onUpdate: (v) => {
        shown.current = v;
        el.textContent = formatRef.current(v);
      },
      onComplete: () => {
        shown.current = value;
        el.textContent = formatRef.current(value);
      },
    });
    return () => controls.stop();
  }, [value, enabled, durationMs]);

  return ref;
}
