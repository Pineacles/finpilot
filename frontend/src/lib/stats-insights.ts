// The chips above the Statistics cards, worked out from the months already loaded. Pure, node-testable.

import type { MonthLike } from "./plan.ts";

export type InsightKind = "mover" | "pace" | "new";

export interface Insight {
  kind: InsightKind;
  /** Sentence for the chip, amounts rounded to whole francs. */
  text: string;
  /** Category a click narrows the page to, when the chip is about one. */
  categoryKey: string | null;
  tone: "loss" | "gain" | "neutral";
}

const NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const monthName = (ym: string) => NAMES[Number(ym.slice(5, 7)) - 1] ?? ym;
const key = (c: { category_id: string | null }) => c.category_id ?? "uncategorized";
const chf = (n: number) => `CHF ${Math.round(Math.abs(n)).toLocaleString("de-CH").replace(/’|'/g, "’")}`;

function byKey(m: MonthLike): Map<string, { name: string; total: number }> {
  const out = new Map<string, { name: string; total: number }>();
  for (const c of m.categories) {
    const cur = out.get(key(c));
    out.set(key(c), { name: c.name, total: (cur?.total ?? 0) + c.total });
  }
  return out;
}

/** Up to two insights: the category that moved most against the month before
 *  and categories that appear for the first time in the window. */
export function insights(months: readonly MonthLike[]): Insight[] {
  const out: Insight[] = [];
  if (months.length < 2) return out;
  const cur = months[months.length - 1];
  const prev = months[months.length - 2];
  const now = byKey(cur);

  // Compare like with like: a running month against a full one only by pace, so movers use full months.
  const a = cur.running ? prev : cur;
  const b = cur.running ? months[months.length - 3] : prev;
  if (b) {
    const A = byKey(a);
    const B = byKey(b);
    let best: { k: string; name: string; diff: number } | null = null;
    for (const [k, v] of A) {
      const diff = v.total - (B.get(k)?.total ?? 0);
      if (!best || Math.abs(diff) > Math.abs(best.diff)) best = { k, name: v.name, diff };
    }
    if (best && Math.abs(best.diff) >= 20) {
      out.push({ kind: "mover", text: `${best.name} ${best.diff > 0 ? "+" : "−"}${chf(best.diff)}, ${monthName(a.month)} vs ${monthName(b.month)}`, categoryKey: best.k, tone: best.diff > 0 ? "loss" : "gain" });
    }
  }

  const earlier = new Set(months.slice(0, -1).flatMap((m) => m.categories.filter((c) => c.total > 0).map(key)));
  const fresh = [...now].filter(([k, v]) => v.total > 0 && !earlier.has(k) && months.length > 2);
  if (fresh.length) {
    const top = fresh.sort((x, y) => y[1].total - x[1].total)[0];
    out.push({ kind: "new", text: fresh.length === 1 ? `New this month: ${top[1].name}` : `${fresh.length} categories are new this month`, categoryKey: fresh.length === 1 ? top[0] : null, tone: "neutral" });
  }
  return out;
}

const ordinal = (n: number) => `${n}${n % 100 >= 11 && n % 100 <= 13 ? "th" : ["th", "st", "nd", "rd"][n % 10 > 3 ? 0 : n % 10]}`;

export interface PaceFigures {
  day: number;
  spent: number;
  usual: number | null;
  vs_usual: number | null;
  vs_previous: number | null;
}

/** "CHF 2'452 by the 9th, CHF 310 more than usual by this day": this month against the same day of the
 *  earlier months (computed on the server, so fixed costs that land early do not distort it). Without a
 *  usual to compare with it says what last month was by this day, or only the amount so far. Null when
 *  nothing is spent yet. */
export function paceInsight(p: PaceFigures): Insight | null {
  if (!(p.spent > 0)) return null;
  const head = `${chf(p.spent)} by the ${ordinal(p.day)}`;
  const gap = p.vs_usual ?? p.vs_previous;
  const word = p.vs_usual != null ? "usual" : "last month";
  if (gap == null) return { kind: "pace", text: head, categoryKey: null, tone: "neutral" };
  if (Math.abs(gap) < 20) return { kind: "pace", text: `${head}, about as ${word === "usual" ? "usual" : "last month"} by this day`, categoryKey: null, tone: "neutral" };
  return {
    kind: "pace",
    text: `${head}, ${chf(gap)} ${gap > 0 ? "more" : "less"} than ${word === "usual" ? "usual" : "last month"} by this day`,
    categoryKey: null,
    tone: gap > 0 ? "loss" : "gain",
  };
}

interface DailyMonthLike {
  month: string;
  points: ReadonlyArray<{ day: number; total: number }>;
}

export type DailyRow = {
  day: number;
  /** This month's running total; null for days that have not happened yet. */
  current: number | null;
  /** Last month's running total; null past its last day. */
  previous: number | null;
};

/** The two running totals on one day axis, for the this-month-against-last-month line. */
export function dailyRows(current: DailyMonthLike, previous: DailyMonthLike): DailyRow[] {
  const cur = new Map(current.points.map((p) => [p.day, p.total]));
  const prev = new Map(previous.points.map((p) => [p.day, p.total]));
  const last = Math.max(0, ...cur.keys(), ...prev.keys());
  return Array.from({ length: last }, (_, i) => ({ day: i + 1, current: cur.get(i + 1) ?? null, previous: prev.get(i + 1) ?? null }));
}
