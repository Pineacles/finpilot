import assert from "node:assert/strict";
import test from "node:test";

import {
  groupByMonth, rangeBetween, groupActivity, initial, isTransfer, monthTotals, parseAmount, rowState, splitIsValid,
} from "./activity.ts";

const base = { account_id: "a1", currency: "CHF", original_amount: null, original_currency: null, category_id: "c1", category_name: "Groceries", parent_category_name: null, notes: null, external_ref: null, created_at: "2026-11-12T10:00:00Z", amount_estimated: false, needs_review: false };
let n = 0;
const tx = (o) => ({ ...base, id: `t${++n}`, merchant: "Migros", status: "booked", kind: "regular", ...o });

const NOW = new Date("2026-11-12T12:00:00Z");

const items = [
  tx({ merchant: "Migros", date: "2026-11-12", amount: -64.35, status: "pending" }),
  tx({ merchant: "SBB", date: "2026-11-12", amount: -28.4, status: "pending", category_id: null, category_name: null }),
  tx({ merchant: "Coop", date: "2026-11-11", amount: -18.9 }),
  tx({ merchant: "Lena", date: "2026-11-11", amount: 45 }),
  tx({ merchant: "To savings", date: "2026-11-10", amount: -500, kind: "transfer", category_id: null }),
  tx({ merchant: "Swisscom", date: "2026-11-10", amount: -59.9, needs_review: true }),
  tx({ merchant: "Old", date: "2026-10-30", amount: -10 }),
  tx({ merchant: "Gone", date: "2026-11-09", amount: -5, status: "void" }),
];

test("states: pending, transfer, income, booked", () => {
  assert.equal(rowState(items[0]), "pending");
  assert.equal(rowState(items[4]), "transfer");
  assert.equal(rowState(items[3]), "income");
  assert.equal(rowState(items[2]), "booked");
  assert.equal(isTransfer({ kind: "settlement" }), true);
  assert.equal(isTransfer({ kind: "adjustment" }), false);
});

test("grouping puts pending first, days newest first, void rows out, transfers out of totals", () => {
  const g = groupActivity(items, NOW);
  assert.equal(g.pending.items.length, 2);
  assert.equal(g.pending.total, -92.75);
  assert.deepEqual(g.days.map((d) => d.key), ["2026-11-11", "2026-11-10", "2026-10-30"]);
  assert.equal(g.days[0].label, "Yesterday");
  assert.equal(g.days[0].total, 26.1);
  assert.equal(g.days[1].total, -59.9);
  assert.equal(g.days[1].items.length, 2);
  assert.equal(groupActivity([], NOW).pending, null);
});

test("month totals: pending counts, transfers do not", () => {
  assert.deepEqual(monthTotals(items, "2026-11"), { spent: 171.55, pending: 92.75, income: 45, transfers: 500 });
});

test("initial skips symbols", () => {
  assert.equal(initial("*SUMUP cafe"), "S");
  assert.equal(initial("  migros"), "M");
  assert.equal(initial("***"), "?");
});

test("split needs two positive parts that add up to the cent", () => {
  assert.equal(splitIsValid(-64.35, [52.1, 12.25]), true);
  assert.equal(splitIsValid(-64.35, [52.1, 12.2]), false);
  assert.equal(splitIsValid(-64.35, [64.35]), false);
  assert.equal(splitIsValid(-0.3, [0.1, 0.2]), true);
  assert.equal(splitIsValid(-10, [11, -1]), false);
});

test("amounts accept a dot or a comma", () => {
  assert.equal(parseAmount("12.50"), 12.5);
  assert.equal(parseAmount("12,50"), 12.5);
  assert.equal(parseAmount("1'234.5"), 1234.5);
  assert.ok(Number.isNaN(parseAmount("abc")));
  assert.ok(Number.isNaN(parseAmount("")));
});

test("groupByMonth: newest month first, order kept inside a month", () => {
  const rows = [tx({ date: "2026-11-12" }), tx({ date: "2026-11-02" }), tx({ date: "2026-10-30" }), tx({ date: "2026-09-01" })];
  const groups = groupByMonth(rows);
  assert.deepEqual(groups.map((g) => [g.month, g.items.length]), [["2026-11", 2], ["2026-10", 1], ["2026-09", 1]]);
  assert.deepEqual(groups[0].items.map((t) => t.date), ["2026-11-12", "2026-11-02"]);
  assert.deepEqual(groupByMonth([]), []);
});

test("rangeBetween: both ends included, either direction, unknown end gives the target", () => {
  const order = ["a", "b", "c", "d", "e"];
  assert.deepEqual(rangeBetween(order, "b", "d"), ["b", "c", "d"]);
  assert.deepEqual(rangeBetween(order, "d", "b"), ["b", "c", "d"]);
  assert.deepEqual(rangeBetween(order, "c", "c"), ["c"]);
  assert.deepEqual(rangeBetween(order, "zz", "c"), ["c"]);
});

const bill = (o) => tx({ merchant: "Card bill payment", kind: "settlement", status: "pending", derived: true, category_id: null, category_name: null, account_id: "card1", ...o });
const gap = (o) => tx({ merchant: "Card spending not itemised", kind: "adjustment", status: "pending", derived: true, category_id: null, category_name: null, account_id: "card1", ...o });

test("derived rows never join the pending group or its total", () => {
  const rows = [
    tx({ merchant: "SBB", date: "2026-11-12", amount: -28.4, status: "pending" }),
    bill({ date: "2026-11-10", amount: 120 }),
    gap({ date: "2026-11-10", amount: -120 }),
  ];
  const g = groupActivity(rows, NOW);
  assert.equal(g.pending.items.length, 1);
  assert.equal(g.pending.total, -28.4);
  assert.equal(g.days.length, 0);
  assert.equal(g.derived.items.length, 2);
});

test("a bill payment and its not-itemised row are one line", () => {
  const rows = [
    bill({ date: "2026-11-10", amount: 2090.4 }),
    gap({ date: "2026-11-10", amount: -2090.4 }),
    bill({ date: "2026-11-05", amount: 80 }),
    gap({ date: "2026-11-01", amount: -15 }),
  ];
  const d = groupActivity(rows, NOW).derived;
  assert.equal(d.entries.length, 3);
  assert.equal(d.entries[0].text, "Card bill of 10 Nov 2026, 2'090.40, purchases not itemised");
  assert.equal(d.entries[0].items.length, 2);
  assert.equal(d.entries[1].text, "Card bill of 5 Nov 2026, 80.00");
  assert.equal(d.summary, "2 card bill payments waiting for their bank debit, 1 balancing row");
  assert.equal(d.hint, null);
});

test("an unmatched bill older than 45 days gets one hint", () => {
  const rows = [bill({ date: "2024-12-03", amount: 50 }), bill({ date: "2025-01-03", amount: 60 })];
  const d = groupActivity(rows, NOW).derived;
  assert.match(d.hint, /Upload the bank statement/);
  assert.equal(d.summary, "2 card bill payments waiting for their bank debit");
  assert.equal(groupActivity([bill({ date: "2026-11-01", amount: 5 })], NOW).derived.hint, null);
});

test("the transfers view lists derived rows by day instead", () => {
  const g = groupActivity([bill({ date: "2026-11-10", amount: 120 })], NOW, false);
  assert.equal(g.derived, null);
  assert.equal(g.pending, null);
  assert.equal(g.days[0].items.length, 1);
});
