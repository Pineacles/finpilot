// Pure logic for the portfolio screen: sorting by weight, live totals, the value line's range,
// marker placement on the holding chart and the selected holding. No imports, so node --test
// runs it.

export interface PositionLike {
  symbol: string;
  quantity: number;
  avg_cost_price: number;
  last_price: number | null;
  market_value: number;
  weight_pct: number;
}

export type LivePrices = Record<string, { price: number; change: number; change_pct: number }>;

/** Largest weight first; ties by symbol so the order never jumps. */
export function byWeight<T extends { weight_pct: number; symbol: string }>(positions: ReadonlyArray<T>): T[] {
  return [...positions].sort((a, b) => b.weight_pct - a.weight_pct || a.symbol.localeCompare(b.symbol));
}

/** The selected holding: the one named in the URL when it exists, else the heaviest. */
export function selectHolding<T extends { weight_pct: number; symbol: string }>(
  positions: ReadonlyArray<T>,
  requested: string | null,
): string | null {
  if (requested && positions.some((p) => p.symbol === requested)) return requested;
  return byWeight(positions)[0]?.symbol ?? null;
}

// A position's own implied exchange rate: its CHF value over the native price and quantity.
function impliedFx(p: PositionLike): number {
  const ref = p.last_price || p.avg_cost_price || 0;
  return ref && p.quantity ? p.market_value / (ref * p.quantity) : 1;
}

/** Day change in base currency summed over positions with live quotes, and as a share of the value
 *  at the previous close. */
export function dayTotals(positions: ReadonlyArray<PositionLike>, live: LivePrices): { amount: number; fraction: number } {
  let change = 0;
  let atOpen = 0;
  for (const p of positions) {
    const q = live[p.symbol];
    const fx = impliedFx(p);
    const price = q?.price ?? p.last_price ?? p.avg_cost_price ?? 0;
    const perUnit = q?.change ?? 0;
    change += perUnit * p.quantity * fx;
    atOpen += (price - perUnit) * p.quantity * fx;
  }
  return { amount: change, fraction: atOpen > 0 ? change / atOpen : 0 };
}

/** Total value at live prices plus cash. */
export function liveTotal(positions: ReadonlyArray<PositionLike>, live: LivePrices, cash: number): number {
  let value = cash;
  for (const p of positions) {
    const q = live[p.symbol];
    const price = q?.price ?? p.last_price ?? p.avg_cost_price ?? 0;
    value += price * p.quantity * impliedFx(p);
  }
  return value;
}

/** Total return against the money put in when there is any (the whole value, cash included), else
 *  against the cost basis. `invested` is the API's net deposits plus buys that moved no cash (money
 *  from outside the portfolio), so such a buy is not counted as profit. The cost basis covers the holdings only, so the cash balance is taken out of
 *  the value before comparing: cash from a sale is not a gain. */
export function totalReturn(
  value: number,
  invested: number,
  totalCost: number,
  cash = 0,
): { amount: number; fraction: number; basis: "deposits" | "cost" } {
  if (invested > 0) {
    return { amount: value - invested, fraction: (value - invested) / invested, basis: "deposits" };
  }
  const holdings = value - cash;
  return { amount: holdings - totalCost, fraction: totalCost > 0 ? (holdings - totalCost) / totalCost : 0, basis: "cost" };
}

/** The value line closed on today: the live total replaces the history's point of today (it is the
 *  same quantity, one fresher), or is appended when the history ends earlier. */
export function closeLine<T extends { date: string; value: number }>(points: ReadonlyArray<T>, value: number, today: string): { date: string; value: number }[] {
  const rows = points.map((p) => ({ date: p.date, value: p.value }));
  if (!(value > 0)) return rows;
  const last = rows[rows.length - 1];
  if (last && last.date === today) rows[rows.length - 1] = { date: today, value };
  else if (!last || last.date < today) rows.push({ date: today, value });
  return rows;
}

export type ValueRange = "1M" | "6M" | "1Y" | "ALL";

/** First day shown for a range, as YYYY-MM-DD, or null for All. `today` is YYYY-MM-DD. */
export function rangeStart(range: ValueRange, today: string): string | null {
  if (range === "ALL") return null;
  const [y, m, d] = today.split("-").map(Number);
  const back = range === "1M" ? 1 : range === "6M" ? 6 : 12;
  const dt = new Date(Date.UTC(y, m - 1 - back, 1));
  const lastDay = new Date(Date.UTC(dt.getUTCFullYear(), dt.getUTCMonth() + 1, 0)).getUTCDate();
  dt.setUTCDate(Math.min(d, lastDay));
  return dt.toISOString().slice(0, 10);
}

export function inRange<T extends { date: string }>(points: ReadonlyArray<T>, range: ValueRange, today: string): T[] {
  const from = rangeStart(range, today);
  return from ? points.filter((p) => p.date >= from) : [...points];
}

/** Value axis that does not start at zero: padded min and max on a round step, with the ticks to
 *  draw (three to five round gridlines). */
export function niceScale(values: ReadonlyArray<number>): { domain: [number, number]; ticks: number[] } {
  const finite = values.filter((v) => Number.isFinite(v));
  if (finite.length === 0) return { domain: [0, 1], ticks: [0, 1] };
  const lo = Math.min(...finite);
  const hi = Math.max(...finite);
  const span = hi - lo || Math.max(Math.abs(hi) * 0.02, 1);
  // Padding never takes an all-positive axis below zero (a -5'000 tick on a portfolio of positive values).
  const padLo = lo >= 0 ? Math.max(0, lo - span * 0.05) : lo - span * 0.05;
  const padHi = hi + span * 0.05;
  const pow = 10 ** Math.floor(Math.log10((padHi - padLo) / 4));
  let step = pow;
  for (const f of [1, 2, 2.5, 5, 10, 20, 25, 50, 100]) {
    step = f * pow;
    if (Math.ceil(padHi / step) - Math.floor(padLo / step) <= 4) break;
  }
  const start = Math.floor(padLo / step);
  const end = Math.ceil(padHi / step);
  const ticks: number[] = [];
  for (let i = start; i <= end; i++) ticks.push(Math.round(i * step * 1e6) / 1e6);
  return { domain: [ticks[0], ticks[ticks.length - 1]], ticks };
}

export function niceDomain(values: ReadonlyArray<number>): [number, number] {
  return niceScale(values).domain;
}

export interface MarkerTrade {
  id: string;
  type: string;
  executed_at: string;
  date: string;
}

export interface Marker<T extends MarkerTrade> {
  trade: T;
  /** The `date` key of the chart point the marker sits on. */
  at: string;
}

/** Puts each trade on the chart point it belongs to: the same day for daily series, the closest
 *  time for 1D and 1W. Trades outside the series window get no marker. */
export function placeMarkers<T extends MarkerTrade>(
  points: ReadonlyArray<{ date: string }>,
  trades: ReadonlyArray<T>,
): Marker<T>[] {
  if (points.length === 0) return [];
  const intraday = points[0].date.length > 10;
  const out: Marker<T>[] = [];
  for (const t of trades) {
    if (t.type !== "buy" && t.type !== "sell" && t.type !== "dividend") continue;
    if (intraday) {
      const ts = Date.parse(t.executed_at);
      const first = Date.parse(points[0].date.replace(" ", "T") + ":00Z");
      const last = Date.parse(points[points.length - 1].date.replace(" ", "T") + ":00Z");
      if (Number.isNaN(ts) || ts < first || ts > last) continue;
      let best = points[0].date;
      let gap = Infinity;
      for (const p of points) {
        const d = Math.abs(Date.parse(p.date.replace(" ", "T") + ":00Z") - ts);
        if (d < gap) {
          gap = d;
          best = p.date;
        }
      }
      out.push({ trade: t, at: best });
    } else {
      if (t.date < points[0].date || t.date > points[points.length - 1].date) continue;
      // the last point on or before the trade day
      let at = points[0].date;
      for (const p of points) {
        if (p.date <= t.date) at = p.date;
        else break;
      }
      out.push({ trade: t, at });
    }
  }
  return out;
}

/** Latest trades first, buys and sells and dividends only. */
export function latestTrades<T extends { type: string; executed_at: string }>(trades: ReadonlyArray<T>, n: number): T[] {
  return trades
    .filter((t) => t.type === "buy" || t.type === "sell" || t.type === "dividend")
    .sort((a, b) => b.executed_at.localeCompare(a.executed_at))
    .slice(0, n);
}

/** Short ticker for a chip: the symbol without its exchange suffix, at most 5 characters. */
export function tickerShort(symbol: string): string {
  return symbol.split(".")[0].slice(0, 5).toUpperCase();
}

export interface AllocationSegment {
  key: string;
  label: string;
  weight: number;
  /** Data hue slot 0 to 5, or null for the muted Other tone. */
  tone: number | null;
}

/** Allocation bar segments: the `keep` heaviest holdings with their own colour, the rest folded into
 *  Other. Zero weights are left out. */
export function allocation<T extends { symbol: string; name: string; weight_pct: number; color_index: number | null }>(
  positions: ReadonlyArray<T>,
  keep = 6,
): AllocationSegment[] {
  const sorted = byWeight(positions).filter((p) => p.weight_pct > 0);
  const head = sorted.slice(0, keep).map((p) => ({ key: p.symbol, label: p.name || p.symbol, weight: p.weight_pct, tone: p.color_index }));
  const rest = sorted.slice(keep).reduce((s, p) => s + p.weight_pct, 0);
  return rest > 0 ? [...head, { key: "other", label: "Other", weight: rest, tone: null }] : head;
}

// ---- Holding groups --------------------------------------------------------------------------

export type InstrumentGroup = "etf" | "stock" | "other";

/** Fund names from the large issuers, and the words a fund carries in its name. Used only for holdings
 *  priced by hand (`private`), whose type the price feed never saw. */
const FUND_NAME = /\b(etf|ucits|etc|index fund|ishares|vanguard|xtrackers|spdr|amundi|lyxor|invesco|wisdomtree|ubs etf|swisscanto|vaneck|franklin ftse)\b/i;

/** ETF, stock or other. The broker's stored type (`instrument_type`, from the Saxo import) decides;
 *  without one, the symbol's classification does, and a fund name wins over a default `equity`. */
export function instrumentGroup(p: { instrument_type?: string | null; asset_type?: string | null; name?: string | null }): InstrumentGroup {
  const broker = (p.instrument_type ?? "").toLowerCase();
  if (broker === "etf") return "etf";
  if (broker === "stock") return "stock";
  if (broker && broker !== "cash") return "other";
  const type = (p.asset_type ?? "equity").toLowerCase();
  if (type === "etf" || type === "index") return "etf";
  if (type === "equity" || type === "private") return FUND_NAME.test(p.name ?? "") ? "etf" : "stock";
  return "other";
}

const GROUP_LABEL: Record<InstrumentGroup, string> = { etf: "ETFs", stock: "Stocks", other: "Other" };
const GROUP_ORDER: readonly InstrumentGroup[] = ["etf", "stock", "other"];

export interface HoldingGroup<T> {
  key: InstrumentGroup;
  label: string;
  positions: T[];
  /** Sum of market values in the base currency (holdings without a rate left out). */
  value: number;
  weight: number;
  pnl: number;
  /** pnl over what the group cost (value minus pnl); 0 when nothing was paid. */
  pnlFraction: number;
  /** A holding without an exchange rate is in the group but not in its sums. */
  partial: boolean;
}

type Groupable = { symbol: string; name?: string | null; asset_type?: string | null; instrument_type?: string | null; market_value: number; weight_pct: number; unrealized_pnl: number; fx_unavailable?: boolean };

/** Holdings split into ETFs, Stocks and Other (in that order, empty groups left out), each by weight. */
export function groupHoldings<T extends Groupable>(positions: ReadonlyArray<T>): HoldingGroup<T>[] {
  return GROUP_ORDER.flatMap((key) => {
    const members = byWeight(positions.filter((p) => instrumentGroup(p) === key));
    if (members.length === 0) return [];
    const counted = members.filter((p) => !p.fx_unavailable);
    const value = counted.reduce((s, p) => s + p.market_value, 0);
    const pnl = counted.reduce((s, p) => s + p.unrealized_pnl, 0);
    const cost = value - pnl;
    return [{
      key,
      label: GROUP_LABEL[key],
      positions: members,
      value: Math.round(value * 100) / 100,
      weight: Math.round(counted.reduce((s, p) => s + p.weight_pct, 0) * 100) / 100,
      pnl: Math.round(pnl * 100) / 100,
      pnlFraction: cost > 0 ? pnl / cost : 0,
      partial: counted.length !== members.length,
    }];
  });
}

/** Direction over the shown range, for the line colour: gain when the last value is above the first. */
export function rangeTrend(values: ReadonlyArray<number>): "gain" | "loss" | "flat" {
  if (values.length < 2) return "flat";
  const d = values[values.length - 1] - values[0];
  return d > 0 ? "gain" : d < 0 ? "loss" : "flat";
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function shortDay(iso: string): string {
  const [, m, d] = iso.split("-").map(Number);
  return `${d} ${MONTHS[m - 1] ?? ""}`.trim();
}

export interface FxLine { text: string; lastKnown: boolean }

/** "1 USD = 0.8124 CHF, today" or "1 USD = 0.79 CHF, last known rate from 3 Dec": the rate a foreign
 *  holding's base-currency value is converted at. Null for a holding in the base currency or without a
 *  rate (the value then says "No rate"). `today` is the day to call "today" (YYYY-MM-DD). */
export function fxLine(h: { currency: string; base_currency: string; fx_rate?: number | null; fx_rate_date?: string | null; fx_rate_last_known?: boolean }, today: string): FxLine | null {
  if (h.currency === h.base_currency || !h.fx_rate || !(h.fx_rate > 0)) return null;
  const rate = `1 ${h.currency} = ${Number(h.fx_rate.toFixed(4))} ${h.base_currency}`;
  const date = h.fx_rate_date ?? null;
  if (h.fx_rate_last_known) {
    return { text: `${rate}, last known rate${date ? ` from ${shortDay(date)}` : ""}`, lastKnown: true };
  }
  return { text: `${rate}, ${date && date !== today ? shortDay(date) : "today"}`, lastKnown: false };
}
