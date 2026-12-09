// The height each Overview widget had the last time this browser showed it, so a reload can hold
// that space while the widget's data is still on its way (otherwise the card grows when the data
// arrives and pushes everything below it down: a layout shift). Kept per widget, width and bucket
// of screen size. No React, node-testable.

const KEY = "fp:widget-heights";

export type Bucket = "phone" | "tablet" | "desktop";

export function bucketFor(width: number): Bucket {
  return width < 768 ? "phone" : width < 1024 ? "tablet" : "desktop";
}

export const heightKey = (id: string, span: number, bucket: Bucket) => `${id}:${span}:${bucket}`;

/** The raw saved string, or null. Cheap and stable between calls, so it can feed useSyncExternalStore. */
export function readHeightsRaw(): string | null {
  try {
    return typeof localStorage === "undefined" ? null : localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

export function parseHeights(raw: string | null): Record<string, number> {
  if (!raw) return {};
  try {
    const v: unknown = JSON.parse(raw);
    if (!v || typeof v !== "object") return {};
    const out: Record<string, number> = {};
    for (const [k, n] of Object.entries(v as Record<string, unknown>)) {
      if (typeof n === "number" && Number.isFinite(n) && n >= 40 && n <= 4000) out[k] = Math.round(n);
    }
    return out;
  } catch {
    return {};
  }
}

export function writeHeights(update: Record<string, number>): void {
  try {
    if (typeof localStorage === "undefined") return;
    const merged = { ...parseHeights(readHeightsRaw()), ...update };
    localStorage.setItem(KEY, JSON.stringify(merged));
  } catch {
    // Storage blocked: widgets simply size themselves when their data arrives.
  }
}

/** What to hold on the very first visit, before this browser has measured anything. Only for the two
 *  cards that sit under the hero chart on a phone or tablet, whose loaded height depends on data
 *  (how many bills are due, which month figures exist): they reserve the height of a typical full
 *  card, so the data arriving fills the space instead of pushing the cards below it down. The next
 *  visit uses the measured height. Estimates from the card layouts, not from a browser. */
const FIRST_VISIT: Record<string, number> = {
  "month-summary:phone": 420,
  "month-summary:tablet": 420,
  "upcoming-payments:phone": 340,
  "upcoming-payments:tablet": 420,
};

export function firstVisitHeight(id: string, bucket: Bucket): number | undefined {
  return FIRST_VISIT[`${id}:${bucket}`];
}

/** The minimum height for a widget: what was measured last time, else the first-visit estimate. */
export function heldHeight(heights: Record<string, number>, id: string, span: number, bucket: Bucket): number | undefined {
  return heights[heightKey(id, span, bucket)] ?? firstVisitHeight(id, bucket);
}
