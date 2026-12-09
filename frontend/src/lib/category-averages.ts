// Helpers of the averages page, the category page and the statistics breakdown. Pure, so they test
// without a browser.

import type { MonthLike } from "@/lib/plan";

/** The page of one category. Null (uncategorized) has no page. */
export function categoryHref(id: string | null | undefined): string | null {
  return id && id !== "uncategorized" && id !== "other" ? `/categories/${encodeURIComponent(id)}` : null;
}

/** Activity filtered to one category and, with `children`, everything below it. */
export function categoryTransactionsHref(id: string, children = false): string {
  return `/transactions?category=${encodeURIComponent(id)}${children ? "&children=1" : ""}`;
}

/** Activity filtered to the payments that have no category. */
export const UNCATEGORIZED_HREF = "/transactions?chip=uncategorized";

/** The payments behind one merchant of the merchants view: its exact name, the months of the view,
 *  spending only (the rule the view's figures use). */
export function merchantHref(merchant: string, fromMonth: string, toMonth: string): string {
  return `/transactions?merchant=${encodeURIComponent(merchant)}&from=${fromMonth}&to=${toMonth}&spending=1`;
}

/** Budgets with the new-budget dialog open and the category, its name and an amount filled in. */
export function suggestBudgetHref(categoryId: string, name: string, amount: number): string {
  return `/budgets?new=1&category=${encodeURIComponent(categoryId)}&name=${encodeURIComponent(name)}&amount=${encodeURIComponent(String(amount))}`;
}

export interface BreakdownRow {
  /** category id, "uncategorized", or "other" for the folded rest. */
  key: string;
  categoryId: string | null;
  name: string;
  /** Data hue slot 0 to 5, or null (muted). Belongs to the category, never to the rank. */
  tone: number | null;
  total: number;
  /** Percent of the whole, one decimal. */
  share: number;
}

export interface Breakdown {
  /** The largest categories, each its own row. */
  head: BreakdownRow[];
  /** Every category past `top`, largest first: what "Other" holds. Each one is a link. */
  rest: BreakdownRow[];
  /** The folded row (null when nothing is folded). */
  other: BreakdownRow | null;
  total: number;
}

const r2 = (n: number) => Math.round(n * 100) / 100;

/** Spending by category summed over the months given, largest first; past `top` the rest folds into
 *  Other, which keeps the list of what it holds so every small category stays reachable. */
export function breakdown(months: ReadonlyArray<MonthLike>, top = 7): Breakdown {
  const sums = new Map<string, { id: string | null; name: string; tone: number | null; total: number }>();
  for (const m of months) {
    for (const c of m.categories) {
      const key = c.category_id ?? "uncategorized";
      const cur = sums.get(key) ?? { id: c.category_id, name: c.name, tone: c.color_index, total: 0 };
      cur.total += c.total;
      sums.set(key, cur);
    }
  }
  const all = [...sums.entries()].filter(([, v]) => v.total > 0).sort((a, b) => b[1].total - a[1].total || a[1].name.localeCompare(b[1].name));
  const total = r2(all.reduce((s, [, v]) => s + v.total, 0));
  const share = (v: number) => (total > 0 ? Math.round((v / total) * 1000) / 10 : 0);
  const rows: BreakdownRow[] = all.map(([key, v]) => ({ key, categoryId: v.id, name: v.name, tone: v.tone, total: r2(v.total), share: share(v.total) }));
  // A single leftover category is shown as itself: an "Other" holding one entry hides it for nothing.
  const cut = rows.length - top === 1 ? top + 1 : top;
  const head = rows.slice(0, cut);
  const rest = rows.slice(cut);
  const other: BreakdownRow | null = rest.length
    ? { key: "other", categoryId: null, name: "Other", tone: null, total: r2(rest.reduce((s, r) => s + r.total, 0)), share: share(rest.reduce((s, r) => s + r.total, 0)) }
    : null;
  return { head, rest, other, total };
}

/** The key to light up in a list or chart that shows only `shown` keys: a category folded into Other
 *  lights Other. Null when nothing is active. */
export function resolveActive(active: string | null, shown: ReadonlySet<string>): string | null {
  if (active == null) return null;
  return shown.has(active) ? active : shown.has("other") ? "other" : null;
}

/** Over or under the budget, from the average of the category's own lines (the way a budget counts). */
export function budgetMarker(state: "under" | "over" | "on"): { word: string; tone: "loss" | "gain" | "muted" } {
  return state === "over" ? { word: "Over", tone: "loss" } : state === "under" ? { word: "Under", tone: "gain" } : { word: "On budget", tone: "muted" };
}

/** Heights (0 to 1) of a per-month strip. Missing months (before the first payment) are null, a
 *  negative month (refunds) draws as the baseline. */
export function sparkHeights(series: ReadonlyArray<number | null>): Array<number | null> {
  const max = Math.max(0, ...series.map((v) => (v == null ? 0 : v)));
  return series.map((v) => (v == null ? null : max > 0 ? Math.max(0, v) / max : 0));
}

/** One category's total in each month, oldest first, for a row's strip. `keys` is the row's key, or every
 *  folded category's key for the Other row. A month the category has no line in is 0. */
export function categorySeries(months: ReadonlyArray<MonthLike>, keys: ReadonlySet<string>): number[] {
  return months.map((m) => r2(m.categories.reduce((s, c) => (keys.has(c.category_id ?? "uncategorized") ? s + c.total : s), 0)));
}

/** The categories `stackMonths(months, top)` folds into Other, largest first, so the legend can list
 *  each one. Same ranking as `stackMonths`. */
export function foldedCategories(months: ReadonlyArray<MonthLike>, top = 5): BreakdownRow[] {
  const sums = new Map<string, { id: string | null; name: string; tone: number | null; total: number }>();
  for (const m of months) {
    for (const c of m.categories) {
      const key = c.category_id ?? "uncategorized";
      const cur = sums.get(key) ?? { id: c.category_id, name: c.name, tone: c.color_index, total: 0 };
      cur.total += c.total;
      sums.set(key, cur);
    }
  }
  const ranked = [...sums.entries()].sort((a, b) => b[1].total - a[1].total);
  const all = ranked.reduce((s, [, v]) => s + Math.max(0, v.total), 0);
  return ranked.slice(top).map(([key, v]) => ({
    key, categoryId: v.id, name: v.name, tone: v.tone, total: r2(v.total), share: all > 0 ? Math.round((Math.max(0, v.total) / all) * 1000) / 10 : 0,
  }));
}

/** Ids of a category and every category below it. */
export function categoryTree(id: string, categories: ReadonlyArray<{ id: string; parent_id: string | null }>): Set<string> {
  const out = new Set<string>([id]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const c of categories) {
      if (c.parent_id && out.has(c.parent_id) && !out.has(c.id)) { out.add(c.id); grew = true; }
    }
  }
  return out;
}
