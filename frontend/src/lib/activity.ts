// Pure logic of the Activity screen: states, grouping, filters and the month card. No React, no
// non-erasable TypeScript, relative imports with extensions, so node --test can run activity.test.mjs.

import { amount as money, dayDiff, dayHeader, dayMonthYear, zurichDay } from "./format.ts";
import type { ActivityItem } from "./types.ts";

export type ActivityChip = "all" | "pending" | "review" | "transfers" | "uncategorized";

export type RowState = "pending" | "transfer" | "income" | "booked";

/** A transfer is a card bill, savings move or own-account move: it never counts as spending. */
export function isTransfer(t: Pick<ActivityItem, "kind">): boolean {
  return t.kind === "transfer" || t.kind === "settlement";
}

export function rowState(t: Pick<ActivityItem, "status" | "kind" | "amount">): RowState {
  if (t.status === "pending") return "pending";
  if (isTransfer(t)) return "transfer";
  return t.amount > 0 ? "income" : "booked";
}

/** Counts toward the month's spending or income (not a transfer, not void). */
export function counts(t: Pick<ActivityItem, "status" | "kind">): boolean {
  return t.status !== "void" && !isTransfer(t);
}

export function monthOf(date: string): string {
  return zurichDay(date).slice(0, 7);
}

export interface ChipCounts { pending: number; review: number; transfers: number; uncategorized: number }

export interface DayGroup { key: string; label: string; total: number; items: ActivityItem[] }

/** One line of the quiet derived group: a card bill payment with the "not itemised" row that balances
 *  it (one line for the pair), a payment alone, or an adjustment alone. `open` is the row it opens. */
export interface DerivedEntry { key: string; text: string; amount: number; open: string; items: ActivityItem[]; bill: boolean }

/** Pending bookkeeping rows the system derived. They wait for a bank debit that may never be
 *  imported, so they are not pending purchases: collapsed, one line per pair. */
export interface DerivedGroup {
  key: "derived";
  /** "7 card bill payments waiting for their bank debit". */
  summary: string;
  /** Set once when a bill payment is older than STALE_DAYS and still unmatched. */
  hint: string | null;
  entries: DerivedEntry[];
  items: ActivityItem[];
}
export interface Grouped { pending: DayGroup | null; derived: DerivedGroup | null; days: DayGroup[] }

export const STALE_DAYS = 45;
const STALE_HINT = "Upload the bank statement that covers these dates to match them.";

function sum(items: readonly ActivityItem[]): number {
  return Math.round(items.filter(counts).reduce((s, t) => s + t.amount, 0) * 100) / 100;
}

const cents = (v: number) => Math.round(Math.abs(v) * 100);

function derivedGroup(rows: readonly ActivityItem[], now: Date): DerivedGroup | null {
  if (!rows.length) return null;
  const bills = rows.filter((t) => t.kind === "settlement");
  const gaps = rows.filter((t) => t.kind !== "settlement");
  const taken = new Set<string>();
  const entries: DerivedEntry[] = [];
  for (const b of bills) {
    const when = zurichDay(b.date);
    const mate = gaps.find((g) => !taken.has(g.id) && g.account_id === b.account_id && zurichDay(g.date) === when && cents(g.amount) === cents(b.amount) && g.amount * b.amount < 0);
    if (mate) taken.add(mate.id);
    const base = `Card bill of ${dayMonthYear(b.date)}, ${money(Math.abs(b.amount))}`;
    entries.push({ key: b.id, text: mate ? `${base}, purchases not itemised` : base, amount: Math.abs(b.amount), open: b.id, items: mate ? [b, mate] : [b], bill: true });
  }
  for (const g of gaps) {
    if (taken.has(g.id)) continue;
    entries.push({ key: g.id, text: `Card spending not itemised on ${dayMonthYear(g.date)}, ${money(Math.abs(g.amount))}`, amount: Math.abs(g.amount), open: g.id, items: [g], bill: false });
  }
  entries.sort((a, b) => (a.items[0].date < b.items[0].date ? 1 : a.items[0].date > b.items[0].date ? -1 : 0));
  const n = bills.length;
  const other = entries.length - n;
  const parts: string[] = [];
  if (n) parts.push(`${n} card bill payment${n === 1 ? "" : "s"} waiting for their bank debit`);
  if (other) parts.push(n ? `${other} balancing row${other === 1 ? "" : "s"}` : `${other} card balancing row${other === 1 ? "" : "s"}`);
  const stale = bills.some((b) => dayDiff(b.date, now) > STALE_DAYS);
  return { key: "derived", summary: parts.join(", "), hint: stale ? STALE_HINT : null, entries, items: [...rows] };
}

/** Real pending rows first in one group, then the rest by day, newest first. Group totals leave transfers
 *  out. Derived bookkeeping rows never join the pending group: with `quietDerived` (default) the pending
 *  ones are collected in `derived`; without it (the Transfers view) they list by day like any row. */
export function groupActivity(items: readonly ActivityItem[], now: Date = new Date(), quietDerived = true): Grouped {
  const visible = items.filter((t) => t.status !== "void");
  const quiet = (t: ActivityItem) => quietDerived && !!t.derived && t.status === "pending";
  const pending = visible.filter((t) => t.status === "pending" && !t.derived);
  const derived = visible.filter(quiet);
  const byDay = new Map<string, ActivityItem[]>();
  for (const t of visible) {
    if ((t.status === "pending" && !t.derived) || quiet(t)) continue;
    const key = zurichDay(t.date);
    const list = byDay.get(key);
    if (list) list.push(t);
    else byDay.set(key, [t]);
  }
  const days = [...byDay.entries()]
    .sort(([a], [b]) => (a < b ? 1 : a > b ? -1 : 0))
    .map(([key, list]) => ({ key, label: dayHeader(key, now), total: sum(list), items: list }));
  return {
    pending: pending.length ? { key: "pending", label: "Pending, not yet on a statement", total: sum(pending), items: pending } : null,
    derived: derivedGroup(derived, now),
    days,
  };
}

/** The ids from `a` to `b` in list order, both ends included (shift-click on a row). Either end that
 *  is not in the list gives just `b`. */
export function rangeBetween(order: readonly string[], a: string, b: string): string[] {
  const i = order.indexOf(a);
  const j = order.indexOf(b);
  if (i < 0 || j < 0) return [b];
  return order.slice(Math.min(i, j), Math.max(i, j) + 1);
}

export interface MonthGroup { month: string; items: ActivityItem[] }

/** Rows (already newest first) in one group per month, newest month first, order kept inside a month. */
export function groupByMonth(items: readonly ActivityItem[]): MonthGroup[] {
  const groups: MonthGroup[] = [];
  const at = new Map<string, MonthGroup>();
  for (const t of items) {
    const month = monthOf(t.date);
    let g = at.get(month);
    if (!g) { g = { month, items: [] }; at.set(month, g); groups.push(g); }
    g.items.push(t);
  }
  return groups.sort((a, b) => (a.month < b.month ? 1 : a.month > b.month ? -1 : 0));
}

export interface MonthTotals { spent: number; pending: number; income: number; transfers: number }

/** The side card: spent including pending, the pending part, money in, and transfers (not counted). */
export function monthTotals(items: readonly ActivityItem[], month: string): MonthTotals {
  let spent = 0, pending = 0, income = 0, transfers = 0;
  for (const t of items) {
    if (t.status === "void" || monthOf(t.date) !== month) continue;
    if (isTransfer(t)) { transfers += Math.abs(t.amount); continue; }
    if (t.amount < 0) {
      spent += -t.amount;
      if (t.status === "pending") pending += -t.amount;
    } else income += t.amount;
  }
  const r = (v: number) => Math.round(v * 100) / 100;
  return { spent: r(spent), pending: r(pending), income: r(income), transfers: r(transfers) };
}

/** The first letter shown in a row avatar. */
export function initial(merchant: string): string {
  const m = merchant.trim().match(/[\p{L}\p{N}]/u);
  return m ? m[0].toUpperCase() : "?";
}

/** A split is valid when the parts add up to the full amount to the cent and every part is positive. */
export function splitIsValid(total: number, parts: readonly number[]): boolean {
  if (parts.length < 2 || parts.some((p) => !(p > 0))) return false;
  return Math.round(parts.reduce((s, p) => s + p, 0) * 100) === Math.round(Math.abs(total) * 100);
}

/** Parses 12.50 and 12,50. NaN when it is not a number. */
export function parseAmount(text: string): number {
  const t = text.trim().replace(/['’\s]/g, "").replace(",", ".");
  return /^\d*\.?\d+$|^\d+\.$/.test(t) ? Number(t) : Number.NaN;
}
