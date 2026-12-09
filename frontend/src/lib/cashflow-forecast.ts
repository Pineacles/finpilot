// Cash-flow projection: types and the pure helpers the screen uses. The call is in
// cashflow-forecast-api.ts so these stay free of the app's import aliases.

export interface ForecastMilestone { days: number; balance: number }
export interface ForecastLow { date: string; balance: number }
export interface ForecastSeries { start: number; milestones: ForecastMilestone[]; lowest: ForecastLow; series: number[] }
export interface ForecastAccount extends ForecastSeries { id: string; name: string; currency: string }
export interface ForecastEvent { date: string; label: string; amount: number; kind: "income" | "subscription" | "recurring"; account_id: string | null }
export interface ForecastAssumption { kind: string; text: string }
export interface CashFlowForecast {
  as_of: string; horizon_days: number; currency: string; dates: string[];
  total: ForecastSeries | null; accounts: ForecastAccount[]; events: ForecastEvent[]; assumptions: ForecastAssumption[];
}

export type Horizon = 30 | 60 | 90;
export const HORIZONS: readonly Horizon[] = [30, 60, 90];

export type ChartRow = { date: string; balance: number };

/** The days 0..horizon of a series as chart rows. */
export function chartRows(dates: readonly string[], series: readonly number[], horizon: number): ChartRow[] {
  const n = Math.min(horizon + 1, dates.length, series.length);
  return Array.from({ length: n }, (_, i) => ({ date: dates[i], balance: series[i] }));
}

/** About `count` evenly spaced x-axis dates, always including the first. */
export function evenTicks(rows: readonly ChartRow[], count = 4): string[] {
  if (rows.length === 0) return [];
  const step = Math.max(1, Math.round((rows.length - 1) / count));
  return rows.filter((_, i) => i % step === 0).map((r) => r.date);
}

/** Balance at `days` ahead, or null when the series is shorter. */
export function balanceAt(s: ForecastSeries, days: number): number | null {
  return s.milestones.find((m) => m.days === days)?.balance ?? null;
}

/** The lowest point inside the horizon (the series is cut to it). */
export function lowestWithin(dates: readonly string[], series: readonly number[], horizon: number): ForecastLow | null {
  const rows = chartRows(dates, series, horizon);
  if (rows.length === 0) return null;
  return rows.reduce((lo, r) => (r.balance < lo.balance ? { date: r.date, balance: r.balance } : lo), { date: rows[0].date, balance: rows[0].balance });
}

/** Events inside the horizon, oldest first. */
export function eventsWithin(events: readonly ForecastEvent[], asOf: string, horizon: number): ForecastEvent[] {
  const end = new Date(`${asOf}T12:00:00Z`);
  end.setUTCDate(end.getUTCDate() + horizon);
  const last = end.toISOString().slice(0, 10);
  return events.filter((e) => e.date <= last);
}

const KIND_WORD: Record<ForecastEvent["kind"], string> = { income: "Income", subscription: "Subscription", recurring: "Recurring" };
export const kindWord = (k: ForecastEvent["kind"]): string => KIND_WORD[k];
