// Pure logic for Budgets and goals and Statistics: budget status and bars, the one suggestion
// line, goal pace, stacked month rows and sorted category bars. No imports, so node --test runs it.

export type BudgetState = "on-track" | "close" | "over";

/** From this share of the amount a budget is Close; above 100 percent it is Over. */
export const CLOSE_AT = 0.85;

export function budgetState(spent: number, amount: number): BudgetState {
  if (!(amount > 0)) return spent > 0 ? "over" : "on-track";
  const used = spent / amount;
  if (used > 1) return "over";
  if (used >= CLOSE_AT) return "close";
  return "on-track";
}

export interface BudgetBar {
  /** Width of the whole bar as a share of the track (0 to 1). */
  fill: number;
  /** Where the hatched over part starts inside the bar (0 to 1), or null when not over. */
  overFrom: number | null;
}

/** An Over bar spans the whole track: solid up to the budget, hatched for the part above it. */
export function budgetBar(spent: number, amount: number): BudgetBar {
  if (!(amount > 0)) return { fill: spent > 0 ? 1 : 0, overFrom: spent > 0 ? 0 : null };
  if (spent > amount) return { fill: 1, overFrom: amount / spent };
  return { fill: Math.max(0, spent) / amount, overFrom: null };
}

export interface BudgetLike {
  id: string;
  name: string;
  amount: number;
  spent: number;
  remaining: number;
  period: string;
  /** Null for the overall budget, which never takes part in a suggestion. */
  category_id: string | null;
}

export interface Suggestion {
  /** The budget that runs hot. */
  id: string;
  name: string;
  /** Used share of the amount, 0 to more than 1. */
  used: number;
  daysLeft: number;
  /** A budget with room to give, and how much to move (a multiple of 10, within its room). */
  donor: { id: string; name: string; remaining: number } | null;
  move: number;
}

/** One line at most: the monthly category budget furthest into Close or Over, and where room can come from.
 *  `day` is the day of the month (1-based), `daysInMonth` its length. */
export function suggest(budgets: ReadonlyArray<BudgetLike>, day: number, daysInMonth: number): Suggestion | null {
  const monthly = budgets.filter((b) => b.period === "monthly" && b.amount > 0 && b.category_id !== null);
  const hot = monthly
    .filter((b) => budgetState(b.spent, b.amount) !== "on-track")
    .sort((a, b) => b.spent / b.amount - a.spent / a.amount)[0];
  if (!hot) return null;
  const daysLeft = Math.max(0, daysInMonth - day);
  const projected = day > 0 ? (hot.spent / day) * daysInMonth : hot.spent;
  const short = Math.max(projected - hot.amount, hot.spent - hot.amount, 0);
  const donor = monthly
    .filter((b) => b.id !== hot.id && budgetState(b.spent, b.amount) === "on-track" && b.remaining >= 10)
    .sort((a, b) => b.remaining - a.remaining)[0];
  let move = 0;
  if (donor) {
    const wanted = Math.max(10, Math.ceil(short / 10) * 10);
    move = Math.min(wanted, Math.floor(donor.remaining / 2 / 10) * 10);
  }
  return {
    id: hot.id,
    name: hot.name,
    used: hot.spent / hot.amount,
    daysLeft,
    donor: donor && move >= 10 ? { id: donor.id, name: donor.name, remaining: donor.remaining } : null,
    move: donor && move >= 10 ? move : 0,
  };
}

export interface GoalLike {
  target_amount: number;
  current_amount: number;
  target_date: string | null;
}

/** Percent complete, whole number, capped for the bar at 100. */
export function goalPercent(g: GoalLike): number {
  if (!(g.target_amount > 0)) return 0;
  return Math.max(0, Math.round((g.current_amount / g.target_amount) * 100));
}

/** What to put aside each month to reach the target by its date. Null without a date, when the goal
 *  is reached or when the date has passed. `today` is YYYY-MM-DD. */
export function goalMonthly(g: GoalLike, today: string): number | null {
  if (!g.target_date) return null;
  const left = g.target_amount - g.current_amount;
  if (left <= 0) return null;
  const [ty, tm] = g.target_date.split("-").map(Number);
  const [ny, nm] = today.split("-").map(Number);
  const months = (ty - ny) * 12 + (tm - nm);
  if (months < 1) return null;
  return Math.ceil((left / months) * 100) / 100;
}

// ---- Statistics ---------------------------------------------------------------------------------

export interface MonthLike {
  month: string;
  running: boolean;
  total: number;
  categories: ReadonlyArray<{ category_id: string | null; name: string; color_index: number | null; total: number }>;
}

export interface StackSeries {
  key: string;
  label: string;
  /** Data hue slot 0 to 5, or null for the muted "Other" tone. */
  tone: number | null;
}

export interface StackRow {
  month: string;
  running: boolean;
  total: number;
  [seriesKey: string]: number | string | boolean;
}

/** Stacks months by category: the `top` largest categories over the window keep their own colour,
 *  the rest fold into Other. Colours belong to the category (its color_index), never to its rank. */
export function stackMonths(months: ReadonlyArray<MonthLike>, top = 5, keep?: readonly string[]): { series: StackSeries[]; rows: StackRow[] } {
  const totals = new Map<string, { label: string; tone: number | null; total: number }>();
  for (const m of months) {
    for (const c of m.categories) {
      const key = c.category_id ?? "uncategorized";
      const cur = totals.get(key) ?? { label: c.name, tone: c.color_index, total: 0 };
      cur.total += c.total;
      totals.set(key, cur);
    }
  }
  const ranked = [...totals.entries()].sort((a, b) => b[1].total - a[1].total);
  // `keep` names the series to show on their own (the caller's own ranking, so a list beside the chart
  // folds the same ones); everything else goes into Other when it adds up to something.
  const kept = keep ? keep.flatMap((k) => { const v = totals.get(k); return v ? [[k, v] as const] : []; }) : ranked.slice(0, top);
  const keptKeys = new Set(kept.map(([k]) => k));
  const series: StackSeries[] = kept.map(([key, v]) => ({ key, label: v.label, tone: v.tone }));
  const folds = keep ? ranked.some(([k, v]) => !keptKeys.has(k) && v.total > 0) : ranked.length > top;
  if (folds) series.push({ key: "other", label: "Other", tone: null });
  const rows = months.map((m) => {
    const row: StackRow = { month: m.month, running: m.running, total: m.total };
    for (const s of series) row[s.key] = 0;
    for (const c of m.categories) {
      const key = c.category_id ?? "uncategorized";
      const target = keptKeys.has(key) ? key : "other";
      row[target] = (row[target] as number) + c.total;
    }
    return row;
  });
  return { series, rows };
}

export interface CategoryBar {
  key: string;
  name: string;
  tone: number | null;
  total: number;
  previous: number;
  /** current minus previous month, in money. */
  change: number;
}

/** Sorted bars for the running month with the previous month as the tick. Categories that only
 *  appear last month are left out: nothing is spent on them now. */
export function categoryBars(
  current: MonthLike | undefined,
  previous: MonthLike | undefined,
): CategoryBar[] {
  if (!current) return [];
  const prev = new Map<string, number>();
  for (const c of previous?.categories ?? []) prev.set(c.category_id ?? "uncategorized", c.total);
  return current.categories
    .filter((c) => c.total > 0)
    .map((c) => {
      const key = c.category_id ?? "uncategorized";
      const before = prev.get(key) ?? 0;
      return { key, name: c.name, tone: c.color_index, total: c.total, previous: before, change: c.total - before };
    })
    .sort((a, b) => b.total - a.total);
}

/** "2026-11" to a short month name, in English, without touching Intl time zones. */
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const LONG_MONTHS = [
  "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December",
];
export function monthShort(ym: string): string {
  return MONTHS[Number(ym.slice(5, 7)) - 1] ?? ym;
}
export function monthLong(ym: string): string {
  return LONG_MONTHS[Number(ym.slice(5, 7)) - 1] ?? ym;
}

/** Monthly cost of a recurring item. */
export function monthlyEquivalent(amountValue: number, frequency: string): number {
  switch (frequency) {
    case "weekly": return (amountValue * 52) / 12;
    case "quarterly": return amountValue / 3;
    case "yearly": return amountValue / 12;
    default: return amountValue;
  }
}

/** The last `count` months as YYYY-MM, oldest first, ending on the month of `today` (YYYY-MM-DD). */
export function recentMonths(today: string, count: number): string[] {
  const [y, m] = today.split("-").map(Number);
  const out: string[] = [];
  for (let k = count - 1; k >= 0; k--) {
    const d = new Date(Date.UTC(y, m - 1 - k, 1));
    out.push(`${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}`);
  }
  return out;
}

export interface Pace {
  /** How much of the period has passed, 0 to 1. */
  elapsed: number;
  /** Spent so far spread over the whole period. */
  projected: number;
  /** The projection stays within the amount. */
  within: boolean;
}

/** Where a budget stands in its period on `asOf` (YYYY-MM-DD): the tick on the bar and what the pace
 *  adds up to. Monthly (day of month), weekly (Monday first) and yearly (day of year). Null in the
 *  first tenth of the period (too little to project from) or without an amount. */
export function budgetPace(spent: number, amount: number, period: string, asOf: string): Pace | null {
  if (!(amount > 0)) return null;
  const [y, m, d] = asOf.split("-").map(Number);
  let elapsed: number;
  if (period === "weekly") {
    const wd = (new Date(Date.UTC(y, m - 1, d)).getUTCDay() + 6) % 7; // Monday = 0
    elapsed = (wd + 1) / 7;
  } else if (period === "yearly") {
    const day = Math.round((Date.UTC(y, m - 1, d) - Date.UTC(y, 0, 0)) / 86400000);
    const days = (y % 4 === 0 && (y % 100 !== 0 || y % 400 === 0)) ? 366 : 365;
    elapsed = day / days;
  } else {
    elapsed = d / new Date(Date.UTC(y, m, 0)).getUTCDate();
  }
  if (elapsed < 0.1) return null;
  const projected = Math.round((Math.max(0, spent) / elapsed) * 100) / 100;
  return { elapsed, projected, within: projected <= amount };
}

/** A projection needs spending that is spread out: at least this many payments on at least this many
 *  different days in the period. One big early payment, or rent, would project to nonsense. */
export const PACE_MIN_PAYMENTS = 6;
export const PACE_MIN_DAYS = 4;

export interface BudgetStatus {
  /** The one status shown on the chip; the sentence next to it comes from the same value. */
  state: BudgetState;
  /** The projection, or null when the spending is lumpy or the period is too young. */
  pace: Pace | null;
}

/** The single source for a budget's chip and its pace sentence. `lumpy` marks a category with a
 *  recurring payment. A budget that is within its amount so far but on pace to pass it is Close, so
 *  the chip never says On track beside "On pace for ..., over". */
export function budgetStatus(
  b: { spent: number; amount: number; period: string; payment_count?: number; payment_days?: number },
  asOf: string,
  opts: { running: boolean; lumpy?: boolean },
): BudgetStatus {
  const spread = (b.payment_count ?? 0) >= PACE_MIN_PAYMENTS && (b.payment_days ?? 0) >= PACE_MIN_DAYS;
  const pace = opts.running && !opts.lumpy && spread ? budgetPace(b.spent, b.amount, b.period, asOf) : null;
  let state = budgetState(b.spent, b.amount);
  if (state === "on-track" && pace && !pace.within) state = "close";
  return { state, pace };
}
