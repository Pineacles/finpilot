// Pure logic of the Overview screen: net worth change, split bar, budget status, the month pace bar
// and the editable widget layout. Erasable TypeScript only (see activity.ts).

export interface SeriesPoint { date: string; net_worth: number }

/** Change since the last value before the 1st of the month of `today` (or the first value we have). */
export function monthChange(points: readonly SeriesPoint[], current: number, today: string): { change: number; fraction: number | null } | null {
  if (points.length === 0) return null;
  const monthStart = `${today.slice(0, 7)}-01`;
  const before = points.filter((p) => p.date < monthStart);
  const base = (before.length ? before[before.length - 1] : points[0]).net_worth;
  const change = Math.round((current - base) * 100) / 100;
  return { change, fraction: base > 0 ? change / base : null };
}

export interface ShareInput { key: string; value: number }
export interface Share { key: string; value: number; fraction: number }

/** Proportions of the absolute values, for the split bar. Zero values drop out. */
export function splitShares(parts: readonly ShareInput[]): Share[] {
  const used = parts.filter((p) => p.value !== 0);
  const total = used.reduce((s, p) => s + Math.abs(p.value), 0);
  return total === 0 ? [] : used.map((p) => ({ ...p, fraction: Math.abs(p.value) / total }));
}

export type BudgetStatus = "on-track" | "close" | "over";

/** Close from 90% of the budget, over above 100%. */
export function budgetStatus(spent: number, budget: number): BudgetStatus {
  if (budget <= 0) return spent > 0 ? "over" : "on-track";
  const used = spent / budget;
  return used > 1 ? "over" : used >= 0.9 ? "close" : "on-track";
}

export interface Pace { spent: number; due: number }

/** Widths (0 to 1) of the spent and still-due parts of the plan bar. Scaled down together when they
 *  pass the plan, so the bar never overflows. */
export function paceBar(spent: number, stillDue: number, plan: number | null): Pace {
  if (!plan || plan <= 0) return { spent: 0, due: 0 };
  const s = Math.max(0, spent) / plan;
  const d = Math.max(0, stillDue) / plan;
  const sum = s + d;
  return sum > 1 ? { spent: s / sum, due: d / sum } : { spent: s, due: d };
}

// ---- Widget layout ---------------------------------------------------------------------------

export type WidgetSpan = 4 | 6 | 8 | 12;
export const SPANS: readonly WidgetSpan[] = [4, 6, 8, 12];

export interface LayoutEntry { id: string; visible: boolean; span?: WidgetSpan }

export function isSpan(v: unknown): v is WidgetSpan {
  return v === 4 || v === 6 || v === 8 || v === 12;
}

/**
 * Reads a saved layout. Unknown widgets are dropped; widgets added since it was saved are put next
 * to the widget that precedes them in the default order (so the month tile lands beside net worth
 * instead of at the end); bad spans are ignored.
 */
export function parseLayout(raw: string | undefined, defaults: readonly LayoutEntry[]): LayoutEntry[] {
  const fallback = defaults.map((d) => ({ ...d }));
  if (!raw) return fallback;
  let parsed: unknown;
  try { parsed = JSON.parse(raw); } catch { return fallback; }
  if (!Array.isArray(parsed) || parsed.length === 0) return fallback;
  const known = new Set(defaults.map((d) => d.id));
  const seen = new Set<string>();
  const result: LayoutEntry[] = [];
  for (const item of parsed as Partial<LayoutEntry>[]) {
    if (!item || typeof item.id !== "string" || !known.has(item.id) || seen.has(item.id)) continue;
    seen.add(item.id);
    result.push({ id: item.id, visible: item.visible !== false, ...(isSpan(item.span) ? { span: item.span } : {}) });
  }
  defaults.forEach((d, i) => {
    if (seen.has(d.id)) return;
    const prev = defaults[i - 1];
    const at = prev ? result.findIndex((r) => r.id === prev.id) : -1;
    result.splice(at >= 0 ? at + 1 : result.length, 0, { ...d });
    seen.add(d.id);
  });
  return result;
}

/** The next width in 4, 6, 8, 12 (wraps). */
export function nextSpan(span: WidgetSpan): WidgetSpan {
  return SPANS[(SPANS.indexOf(span) + 1) % SPANS.length];
}

/** Tailwind classes for a span: 12 columns from lg, 8 from md (4 and 6 are half, 8 and 12 are full). */
export const SPAN_CLASS: Record<WidgetSpan, string> = {
  4: "md:col-span-4 lg:col-span-4",
  6: "md:col-span-4 lg:col-span-6",
  8: "md:col-span-8 lg:col-span-8",
  12: "md:col-span-8 lg:col-span-12",
};

export function moveEntry<T>(list: readonly T[], index: number, direction: -1 | 1): T[] {
  const to = index + direction;
  if (index < 0 || to < 0 || to >= list.length) return [...list];
  const next = [...list];
  [next[index], next[to]] = [next[to], next[index]];
  return next;
}

export type NetWorthRange = "1M" | "3M" | "6M" | "1Y" | "all";
/** `days` for the net-worth API. "all" asks for the longest range; the API starts at the first day with data. */
export const NET_WORTH_DAYS: Record<NetWorthRange, number> = { "1M": 31, "3M": 92, "6M": 183, "1Y": 365, all: 3650 };

/** Balances step: a daily series holds its value until the next row. Weekly (downsampled) series
 *  are drawn with straight lines between the kept lows and highs. Never `monotone` for balances. */
export function balanceLineType(resolution: string | undefined): "stepAfter" | "linear" {
  return resolution === "weekly" ? "linear" : "stepAfter";
}

/** y domain for a balance chart: starts at 0 unless the balance goes negative. */
export function balanceDomain(values: readonly number[]): [number, number] {
  if (values.length === 0) return [0, 1];
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  return [Math.min(0, lo), hi > 0 ? hi : 0 === Math.min(0, lo) ? 1 : 0];
}

// ---- What this month cost ---------------------------------------------------------------------

export interface SpendMonthLike {
  month: string;
  categories: ReadonlyArray<{ category_id: string | null; name: string; color_index: number | null; total: number }>;
}

export interface SpendingRow {
  /** category id, "uncategorized", or "other" for the folded rest. */
  key: string;
  categoryId: string | null;
  name: string;
  /** Data hue slot 0 to 5, or null (muted). Belongs to the category, never to the rank. */
  tone: number | null;
  total: number;
  previous: number;
  /** Only on the Other row: how many categories it holds. */
  folded?: number;
}

export interface SpendingSummary {
  month: string | null;
  previousMonth: string | null;
  rows: SpendingRow[];
  total: number;
  previousTotal: number;
  /** Largest bar on the shared scale (this month or last month). */
  max: number;
}

const r2 = (n: number) => Math.round(n * 100) / 100;

/** This month's spending by category, largest first, with last month's amount for each; past `top`
 *  rows the rest folds into Other. Transfers and trips are already left out by the API. */
export function spendingRows(current: SpendMonthLike | undefined, previous: SpendMonthLike | undefined, top = 6): SpendingSummary {
  const prev = new Map<string, number>();
  for (const c of previous?.categories ?? []) prev.set(c.category_id ?? "uncategorized", c.total);
  const all: SpendingRow[] = (current?.categories ?? [])
    .filter((c) => c.total > 0)
    .map((c) => {
      const key = c.category_id ?? "uncategorized";
      return { key, categoryId: c.category_id, name: c.name, tone: c.color_index, total: c.total, previous: prev.get(key) ?? 0 };
    })
    .sort((a, b) => b.total - a.total);
  const rows = all.slice(0, top);
  const rest = all.slice(top);
  if (rest.length) {
    rows.push({
      key: "other", categoryId: null, name: "Other", tone: null,
      total: r2(rest.reduce((s, r) => s + r.total, 0)),
      previous: r2(rest.reduce((s, r) => s + r.previous, 0)),
      folded: rest.length,
    });
  }
  const total = r2(all.reduce((s, r) => s + r.total, 0));
  const previousTotal = r2((previous?.categories ?? []).reduce((s, c) => s + Math.max(0, c.total), 0));
  const max = rows.reduce((m, r) => Math.max(m, r.total, r.previous), 0);
  return { month: current?.month ?? null, previousMonth: previous?.month ?? null, rows, total, previousTotal, max };
}

/** Where a spending row leads: Activity filtered to that month and category. */
export function spendingHref(month: string, row: Pick<SpendingRow, "key" | "categoryId">): string {
  if (row.key === "other") return `/stats?month=${encodeURIComponent(month)}&period=3`;
  const m = encodeURIComponent(month);
  if (!row.categoryId) return `/transactions?month=${m}&chip=uncategorized`;
  return `/transactions?month=${m}&category=${encodeURIComponent(row.categoryId)}`;
}

/** X-axis ticks for a dated series: the first point of each month (never the same month twice),
 *  thinned evenly to at most `max` labels. */
export function monthTicks(dates: ReadonlyArray<string>, max = 7): string[] {
  const firsts: string[] = [];
  let last = "";
  for (const d of dates) {
    const m = d.slice(0, 7);
    if (m !== last) { firsts.push(d); last = m; }
  }
  if (firsts.length <= max) return firsts;
  const step = Math.ceil(firsts.length / max);
  return firsts.filter((_, i) => i % step === 0);
}
