// What the Statistics page narrows to when a month bar or a category is clicked. Pure, node-testable.
// The selection lives in the URL (?month=2026-06&cat=ID&period=12), so a link or a reload keeps it.

import type { MonthLike } from "./plan.ts";

export type Period = "3" | "6" | "12";
export const PERIODS: readonly Period[] = ["3", "6", "12"];

export interface StatsSelection {
  period: Period;
  /** YYYY-MM of the selected month bar, or null for the whole period. */
  month: string | null;
  /** Key of the selected category ("uncategorized" for none), or null for all. */
  category: string | null;
}

export function parseSelection(get: (key: string) => string | null): StatsSelection {
  const p = get("period");
  const m = get("month");
  const c = get("cat");
  return {
    period: PERIODS.includes(p as Period) ? (p as Period) : "6",
    month: m && /^\d{4}-(0[1-9]|1[0-2])$/.test(m) ? m : null,
    category: c ? c : null,
  };
}

/** Months to pass to the breakdown: only the selected one, or all when none is selected or the month
 *  is not in the loaded window (a link for an older period). */
export function monthsFor(months: readonly MonthLike[], month: string | null): MonthLike[] {
  const hit = month ? months.find((m) => m.month === month) : undefined;
  return hit ? [hit] : [...months];
}

export interface TrendPoint { month: string; running: boolean; value: number }

/** One category's spending per month (0 for a month without it). */
export function categoryTrend(months: readonly MonthLike[], key: string): TrendPoint[] {
  return months.map((m) => ({
    month: m.month,
    running: m.running,
    value: Math.round(m.categories.filter((c) => (c.category_id ?? "uncategorized") === key).reduce((s, c) => s + c.total, 0) * 100) / 100,
  }));
}

/** The monthly average of a trend, leaving the running month out (it is not complete). Null without data. */
export function trendAverage(points: readonly TrendPoint[]): number | null {
  const done = points.filter((p) => !p.running);
  const use = done.length ? done : points;
  if (!use.length) return null;
  return Math.round((use.reduce((s, p) => s + p.value, 0) / use.length) * 100) / 100;
}

/** The category name and colour for a key, from whatever month has it. */
export function categoryInfo(months: readonly MonthLike[], key: string): { name: string; tone: number | null; categoryId: string | null } | null {
  for (const m of months) {
    for (const c of m.categories) {
      if ((c.category_id ?? "uncategorized") === key) return { name: c.name, tone: c.color_index, categoryId: c.category_id };
    }
  }
  return null;
}
