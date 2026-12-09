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

/** Up to three insights: the category that moved most against the month before, where the running
 *  month is heading, and categories that appear for the first time in the window. `day` and
 *  `daysInMonth` are the running month's progress. */
export function insights(months: readonly MonthLike[], day: number, daysInMonth: number): Insight[] {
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
      out.push({ kind: "mover", text: `${best.name} ${best.diff > 0 ? "+" : "−"}${chf(best.diff)} vs the month before`, categoryKey: best.k, tone: best.diff > 0 ? "loss" : "gain" });
    }
  }

  if (cur.running && day >= 5 && daysInMonth > 0 && cur.total > 0) {
    const projected = (cur.total / day) * daysInMonth;
    const against = prev.total;
    out.push({
      kind: "pace",
      text: `On pace for ${chf(projected)} this month${against > 0 ? `, last month ${chf(against)}` : ""}`,
      categoryKey: null,
      tone: against > 0 && projected > against ? "loss" : "neutral",
    });
  }

  const earlier = new Set(months.slice(0, -1).flatMap((m) => m.categories.filter((c) => c.total > 0).map(key)));
  const fresh = [...now].filter(([k, v]) => v.total > 0 && !earlier.has(k) && months.length > 2);
  if (fresh.length) {
    const top = fresh.sort((x, y) => y[1].total - x[1].total)[0];
    out.push({ kind: "new", text: fresh.length === 1 ? `New this month: ${top[1].name}` : `${fresh.length} categories are new this month`, categoryKey: fresh.length === 1 ? top[0] : null, tone: "neutral" });
  }
  return out;
}
