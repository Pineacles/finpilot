// Subscriptions: types, calls and the grouping the screen shows (the calls are in subscriptions-api.ts, so these stay free of the app's import aliases).

export type SubscriptionDecision = "suggested" | "confirmed" | "ignored" | "cancelled";
export type SubscriptionFrequency = "weekly" | "monthly" | "quarterly" | "yearly";

export interface PriceChange { previous: number; current: number; pct: number; since: string }
export interface Subscription {
  key: string; merchant: string; currency: string; frequency: SubscriptionFrequency;
  amount: number; monthly_cost: number; yearly_cost: number;
  first_date: string; last_date: string; next_expected: string; occurrences: number;
  late: boolean; stopped: boolean; price_change: PriceChange | null;
  status: SubscriptionDecision; cancelled_on: string | null; charged_after_cancel: boolean;
}
export interface SubscriptionTotal { currency: string; monthly: number; yearly: number; count: number }
export interface SubscriptionsResponse { subscriptions: Subscription[]; totals: SubscriptionTotal[] }

export interface SubscriptionGroups {
  /** Something changed or went wrong: a price rise, a charge after cancelling, a late charge. */
  attention: Subscription[];
  /** Suggestions and confirmed subscriptions that are still being charged. */
  active: Subscription[];
  /** Not charged for two periods (probably over). */
  stopped: Subscription[];
  cancelled: Subscription[];
  ignored: Subscription[];
}

export function needsAttention(s: Subscription): boolean {
  if (s.status === "ignored") return false;
  if (s.status === "cancelled") return s.charged_after_cancel;
  return !s.stopped && (s.price_change !== null || s.late);
}

export function groupSubscriptions(subs: readonly Subscription[]): SubscriptionGroups {
  const g: SubscriptionGroups = { attention: [], active: [], stopped: [], cancelled: [], ignored: [] };
  for (const s of subs) {
    if (s.status === "ignored") g.ignored.push(s);
    else if (s.status === "cancelled") (s.charged_after_cancel ? g.attention : g.cancelled).push(s);
    else if (s.stopped) g.stopped.push(s);
    else if (needsAttention(s)) g.attention.push(s);
    else g.active.push(s);
  }
  return g;
}

const PERIOD: Record<SubscriptionFrequency, string> = { weekly: "a week", monthly: "a month", quarterly: "a quarter", yearly: "a year" };
export const periodWord = (f: SubscriptionFrequency): string => PERIOD[f];

/** "Price up 23.3 %" or "Price down 5.0 %" for a price change. */
export function priceChangeLabel(c: PriceChange): string {
  return `Price ${c.pct >= 0 ? "up" : "down"} ${Math.abs(c.pct).toFixed(1)}%`;
}

/** The total to lead with: the base currency when present, else the largest. */
export function leadTotal(totals: readonly SubscriptionTotal[], base = "CHF"): SubscriptionTotal | null {
  return totals.find((t) => t.currency === base) ?? totals[0] ?? null;
}
