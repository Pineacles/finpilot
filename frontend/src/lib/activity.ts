// Pure logic of the Activity screen: states, grouping, filters and the month card. No React, no
// non-erasable TypeScript, relative imports with extensions, so node --test can run activity.test.mjs.

import { dayHeader, zurichDay } from "./format.ts";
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
export interface Grouped { pending: DayGroup | null; days: DayGroup[] }

function sum(items: readonly ActivityItem[]): number {
  return Math.round(items.filter(counts).reduce((s, t) => s + t.amount, 0) * 100) / 100;
}

/** Pending rows first in one group, then the rest by day, newest first. Group totals leave transfers out. */
export function groupActivity(items: readonly ActivityItem[], now: Date = new Date()): Grouped {
  const visible = items.filter((t) => t.status !== "void");
  const pending = visible.filter((t) => t.status === "pending");
  const byDay = new Map<string, ActivityItem[]>();
  for (const t of visible) {
    if (t.status === "pending") continue;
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
