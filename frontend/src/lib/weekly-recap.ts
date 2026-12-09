// Weekly recap: types and the small pure helpers the card uses (the call is in weekly-recap-api.ts).

export interface RecapCategory { category_id: string | null; name: string; spent: number; previous: number; change: number }
export interface RecapBudget { weekly_share: number; used_pct: number; over: boolean }
export interface RecapUnusual { transaction_id: string; date: string; merchant: string; amount: number; category_name: string | null; reason: "large_for_category" | "new_merchant_large" }
export interface RecapUpcoming { date: string; label: string; amount: number; kind: "subscription" | "recurring" | "bill" }
export interface WeeklyRecap {
  currency: string; week_start: string; week_end: string; spent: number; previous_spent: number; change: number;
  change_pct: number | null; budget: RecapBudget | null; top_categories: RecapCategory[]; unusual: RecapUnusual[];
  upcoming: RecapUpcoming[]; upcoming_days: number; empty: boolean;
}

/** One plain sentence on the week against the week before. */
export function weekVerdict(r: Pick<WeeklyRecap, "spent" | "previous_spent" | "change" | "change_pct">): string {
  if (r.spent === 0 && r.previous_spent === 0) return "Nothing spent in either week.";
  if (r.previous_spent === 0) return "Nothing was spent the week before.";
  if (r.change === 0) return "The same as the week before.";
  const pct = r.change_pct === null ? "" : ` (${Math.abs(r.change_pct).toFixed(1)}%)`;
  return r.change > 0 ? `More than the week before${pct}.` : `Less than the week before${pct}.`;
}

/** Share of the weekly budget used, for a bar that stops at full. */
export function budgetBarPct(b: RecapBudget): number {
  return Math.max(0, Math.min(100, b.used_pct));
}

const REASON: Record<RecapUnusual["reason"], string> = {
  large_for_category: "Large for its category",
  new_merchant_large: "First payment here, and large",
};
export const unusualReason = (r: RecapUnusual["reason"]): string => REASON[r];

/** "30 Nov to 6 Dec" for the recap week. */
export function weekLabel(start: string, end: string, fmt: (d: string) => string): string {
  return `${fmt(start)} to ${fmt(end)}`;
}
