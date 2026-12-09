"use client";

import { useCallback, useState, useSyncExternalStore } from "react";
import { Button } from "@/components/ui/button";
import { amountInt } from "@/lib/format";

// Chart helpers that do not import recharts, so screens can use them without pulling the chart
// library into their first load. The chart components themselves live in chart.tsx and are loaded
// on demand (see lazy-chart.tsx).

/** Ready-made props. Spread them on the matching recharts element. */
export const chartTheme = {
  margin: { top: 8, right: 8, bottom: 0, left: 0 },
  grid: { vertical: false, strokeDasharray: "3 4", stroke: "var(--border)" },
  xAxis: { tickLine: false, axisLine: false, tickMargin: 8, tick: { fontSize: 11 } },
  yAxis: {
    tickLine: false,
    axisLine: false,
    width: 48,
    tickCount: 4,
    tick: { fontSize: 11 },
    tickFormatter: (v: number) => amountInt(v),
  },
  line: { strokeWidth: 2.25, type: "monotone" as const, dot: false },
  activeDot: { r: 5, strokeWidth: 2.5, stroke: "var(--card)" },
  /** One solid hairline that snaps to the nearest point (the crosshair). */
  cursor: { stroke: "var(--foreground)", strokeOpacity: 0.38, strokeWidth: 1 },
  /** Bars: a soft band behind the hovered month. */
  barCursor: { fill: "var(--foreground)", fillOpacity: 0.05 },
  bar: { radius: [5, 5, 0, 0] as [number, number, number, number] },
  barHorizontal: { radius: [0, 7, 7, 0] as [number, number, number, number] },
} as const;

/** Colour of a value line over the shown range: green when it ends higher than it started, red when
 *  lower, the accent when flat. */
export function trendStroke(trend: "gain" | "loss" | "flat"): string {
  return trend === "gain" ? "var(--gain)" : trend === "loss" ? "var(--loss)" : "var(--primary)";
}

/** Line and bar motion: the line draws in on first show and morphs to the new values when the range
 *  or the data changes (recharts interpolates between the two sets), 520 ms ease-out. Off under
 *  reduced motion. Spread on <Area>, <Line> or <Bar>. */
export function chartMotion(): { isAnimationActive: boolean; animationDuration: number; animationEasing: "ease-out" } {
  const reduced = typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  return { isAnimationActive: !reduced, animationDuration: 520, animationEasing: "ease-out" };
}

/** Recharts animation must be off under reduced motion. */
export function useReducedMotion(): boolean {
  return useSyncExternalStore(
    (cb) => {
      const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
      mq.addEventListener("change", cb);
      return () => mq.removeEventListener("change", cb);
    },
    () => window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    () => false,
  );
}

const MIN_ZOOM_POINTS = 30;

/** The visible stretch of a long chart: indexes into its rows. Not zoomed means everything. */
export function useZoom(count: number) {
  const [range, setRange] = useState<[number, number] | null>(null);
  const reset = useCallback(() => setRange(null), []);
  const last = Math.max(0, count - 1);
  const start = range ? Math.min(range[0], last) : 0;
  const end = range ? Math.min(range[1], last) : last;
  return {
    start,
    end,
    enabled: count >= MIN_ZOOM_POINTS,
    zoomed: range != null && (start > 0 || end < last),
    /** A moved handle never crosses the other (at least two points stay visible). */
    setStart: (v: number) => setRange([Math.min(v, end - 1), end]),
    setEnd: (v: number) => setRange([start, Math.max(v, start + 1)]),
    reset,
  };
}

/** Zoom controls under a long chart: two labelled sliders (native, so arrow keys, Home and End work and
 *  each has a 44 px hit area on touch) and a Reset zoom button once zoomed. */
export function ZoomControls({ zoom, count, label }: { zoom: ReturnType<typeof useZoom>; count: number; label: (index: number) => string }) {
  if (!zoom.enabled) return null;
  const slider = "h-11 w-full cursor-pointer accent-primary outline-none focus-visible:ring-3 focus-visible:ring-ring/25 md:h-8";
  return (
    <div className="grid grid-cols-1 gap-x-4 gap-y-1 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
      <label className="type-caption flex flex-col text-muted-foreground">
        <span>Start of range: <span className="font-semibold text-foreground">{label(zoom.start)}</span></span>
        <input type="range" min={0} max={count - 1} step={1} value={zoom.start} onChange={(e) => zoom.setStart(Number(e.target.value))} aria-label="Start of range" aria-valuetext={label(zoom.start)} className={slider} />
      </label>
      <label className="type-caption flex flex-col text-muted-foreground">
        <span>End of range: <span className="font-semibold text-foreground">{label(zoom.end)}</span></span>
        <input type="range" min={0} max={count - 1} step={1} value={zoom.end} onChange={(e) => zoom.setEnd(Number(e.target.value))} aria-label="End of range" aria-valuetext={label(zoom.end)} className={slider} />
      </label>
      {zoom.zoomed && (
        <Button variant="outline" size="sm" className="min-h-11 md:min-h-8" onClick={zoom.reset}>Reset zoom</Button>
      )}
    </div>
  );
}

