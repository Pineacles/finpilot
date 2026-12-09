// "Plan from averages": every spending category with its average and median, a suggested amount
// (the averages endpoint's own rule, on the category's own lines because a budget counts those only)
// and the running total of what is chosen against the average monthly income. Pure, node-testable.

import type { CategoryAverage } from "./finance-types.ts";

export interface PlanRow {
  id: string;
  name: string;
  tone: number | null;
  /** Nesting level: 0 for a main category, 1 for one below it. */
  depth: number;
  average: number;
  median: number;
  /** The server's suggestion, null when the median month is 0. */
  suggested: number | null;
  /** A budget already follows this category. */
  hasBudget: boolean;
}

/** Spending categories one by one, parents first with their children under them. Skips uncategorized
 *  (a budget needs a category), categories with no spending of their own and the ones with no suggestion. */
export function planRows(categories: readonly CategoryAverage[]): PlanRow[] {
  const out: PlanRow[] = [];
  const visit = (c: CategoryAverage, depth: number) => {
    if (c.category_id && c.own_suggested_budget != null) {
      out.push({
        id: c.category_id, name: c.name, tone: c.color_index, depth,
        average: c.own.monthly_average, median: c.own.median_month, suggested: c.own_suggested_budget, hasBudget: c.budget != null,
      });
    }
    for (const k of c.children) visit(k, depth + 1);
  };
  for (const c of categories) visit(c, 0);
  return out;
}

/** The text of an amount field as a number: 12.5 and 12,5 both work; anything else is NaN. */
export function parseAmount(text: string): number {
  const t = text.trim().replace(/['’\s]/g, "").replace(",", ".");
  return /^\d+(\.\d{1,2})?$/.test(t) && Number(t) > 0 ? Number(t) : Number.NaN;
}

export interface PlanChoice { id: string; amount: number }

/** The rows that are ticked with a valid amount, in list order. `text` holds edited amounts by id. */
export function chosen(rows: readonly PlanRow[], ticked: ReadonlySet<string>, text: Readonly<Record<string, string>>): PlanChoice[] {
  const out: PlanChoice[] = [];
  for (const r of rows) {
    if (!ticked.has(r.id)) continue;
    const amount = parseAmount(text[r.id] ?? (r.suggested != null ? String(r.suggested) : ""));
    if (Number.isFinite(amount)) out.push({ id: r.id, amount });
  }
  return out;
}

export interface PlanTotal { total: number; income: number | null; share: number | null; over: boolean }

/** What the chosen budgets add up to, and how much of the average monthly income that is. */
export function planTotal(picked: readonly PlanChoice[], income: number | null): PlanTotal {
  const total = Math.round(picked.reduce((s, p) => s + p.amount, 0) * 100) / 100;
  const has = income != null && income > 0;
  return { total, income: has ? income : null, share: has ? Math.round((total / (income as number)) * 1000) / 10 : null, over: has && total > (income as number) };
}

/** Rows ticked at the start: those with a suggestion and no budget yet. */
export function initialTicks(rows: readonly PlanRow[]): Set<string> {
  return new Set(rows.filter((r) => r.suggested != null && !r.hasBudget).map((r) => r.id));
}
