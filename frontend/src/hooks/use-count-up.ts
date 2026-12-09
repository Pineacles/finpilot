"use client";

import { useEffect, useRef, useState } from "react";

const DURATION = 520;
const easeOut = (t: number) => 1 - Math.pow(1 - t, 3);

function reducedMotion(): boolean {
  return typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/** The number to show while `value` changes: it counts from the old value to the new one in about
 *  half a second (ease-out), and jumps straight there under reduced motion or when `enabled` is
 *  false. `duration` is in ms. A new target mid-count starts from the number on screen, so it never snaps back. */
export function useCountUp(value: number, enabled = true, duration = DURATION): number {
  const [shown, setShown] = useState(value);
  const shownRef = useRef(value);
  const frame = useRef(0);

  useEffect(() => {
    cancelAnimationFrame(frame.current);
    const from = shownRef.current;
    if (!enabled || from === value || reducedMotion() || !Number.isFinite(from)) {
      shownRef.current = value;
      frame.current = requestAnimationFrame(() => setShown(value));
      return () => cancelAnimationFrame(frame.current);
    }
    const start = performance.now();
    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / duration);
      const next = t >= 1 ? value : from + (value - from) * easeOut(t);
      shownRef.current = next;
      setShown(next);
      if (t < 1) frame.current = requestAnimationFrame(tick);
    };
    frame.current = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame.current);
  }, [value, enabled, duration]);

  return enabled ? shown : value;
}
