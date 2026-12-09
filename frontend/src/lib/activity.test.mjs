import assert from "node:assert/strict";
import test from "node:test";

import {
  chipCounts, filterActivity, groupByMonth, rangeBetween, matchesSearch, groupActivity, initial, isTransfer, monthTotals, monthsIn, parseAmount, rowState, splitIsValid, EMPTY_FILTER,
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

test("filters", () => {
  assert.equal(filterActivity(items, { ...EMPTY_FILTER, chip: "pending" }).length, 2);
  assert.equal(filterActivity(items, { ...EMPTY_FILTER, chip: "review" }).length, 1);
  assert.equal(filterActivity(items, { ...EMPTY_FILTER, chip: "transfers" }).length, 1);
  assert.deepEqual(filterActivity(items, { ...EMPTY_FILTER, chip: "uncategorized" }).map((t) => t.merchant), ["SBB"]);
  assert.equal(filterActivity(items, { ...EMPTY_FILTER, month: "2026-10" }).length, 1);
  assert.equal(filterActivity(items, { ...EMPTY_FILTER, accountId: "zzz" }).length, 0);
  assert.equal(filterActivity(items, { ...EMPTY_FILTER, search: "swiss" }).length, 1);
  assert.equal(filterActivity(items, { ...EMPTY_FILTER, search: "64,35" }).length, 1);
  assert.equal(filterActivity(items, { ...EMPTY_FILTER, search: "grocer" }).length, 6);
});

test("chip counts skip void rows and count transfers apart", () => {
  assert.deepEqual(chipCounts(items), { pending: 2, review: 1, transfers: 1, uncategorized: 1 });
});

test("month totals: pending counts, transfers do not", () => {
  assert.deepEqual(monthTotals(items, "2026-11"), { spent: 171.55, pending: 92.75, income: 45, transfers: 500 });
  assert.deepEqual(monthsIn(items), ["2026-11", "2026-10"]);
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

test("search also matches what the bank sent", () => {
  const t = { merchant: "Swisscom", amount: -10, notes: null, category_name: null, parent_category_name: null, status: "booked", merchant_raw: "SWISSCHARGE AG", description: "Kartenzahlung\nZUERICH", counterparty_name: "SwissCharge AG", date: "2026-11-05", account_id: "a" };
  assert.equal(matchesSearch(t, "swisscharge"), true);
  assert.equal(matchesSearch(t, "zuerich"), true);
  assert.equal(matchesSearch(t, "nothing"), false);
});

test("category filter keeps that category's spending and leaves transfers out", () => {
  const withTransfer = [...items, tx({ merchant: "Card bill", date: "2026-11-08", amount: -300, kind: "settlement", category_id: "c1" })];
  const got = filterActivity(withTransfer, { ...EMPTY_FILTER, categoryId: "c1" }).map((t) => t.merchant);
  assert.deepEqual(got, ["Migros", "Coop", "Lena", "Swisscom", "Old"]);
  assert.equal(filterActivity(items, { ...EMPTY_FILTER, categoryId: "c1", month: "2026-10" }).length, 1);
  assert.equal(filterActivity(items, { ...EMPTY_FILTER, categoryId: "nope" }).length, 0);
});

test("groupByMonth: newest month first, order kept inside a month", () => {
  const rows = [tx({ date: "2026-11-12" }), tx({ date: "2026-11-02" }), tx({ date: "2026-10-30" }), tx({ date: "2026-09-01" })];
  const groups = groupByMonth(rows);
  assert.deepEqual(groups.map((g) => [g.month, g.items.length]), [["2026-11", 2], ["2026-10", 1], ["2026-09", 1]]);
  assert.deepEqual(groups[0].items.map((t) => t.date), ["2026-11-12", "2026-11-02"]);
  assert.deepEqual(groupByMonth([]), []);
});

test("a category filter with ids keeps the children", () => {
  const rows = [tx({ category_id: "p" }), tx({ category_id: "k" }), tx({ category_id: "z" })];
  assert.equal(filterActivity(rows, { ...EMPTY_FILTER, categoryId: "p" }).length, 1);
  assert.equal(filterActivity(rows, { ...EMPTY_FILTER, categoryId: "p", categoryIds: new Set(["p", "k"]) }).length, 2);
});

test("rangeBetween: both ends included, either direction, unknown end gives the target", () => {
  const order = ["a", "b", "c", "d", "e"];
  assert.deepEqual(rangeBetween(order, "b", "d"), ["b", "c", "d"]);
  assert.deepEqual(rangeBetween(order, "d", "b"), ["b", "c", "d"]);
  assert.deepEqual(rangeBetween(order, "c", "c"), ["c"]);
  assert.deepEqual(rangeBetween(order, "zz", "c"), ["c"]);
});

test("the merchants view filter: exact name, months, spending only", () => {
  const rows = [
    tx({ merchant: "Corner Shop", date: "2026-10-03", amount: -10 }),
    tx({ merchant: "Corner Shop", date: "2026-10-04", amount: 50 }), // money in
    tx({ merchant: "Corner Shop", date: "2026-10-05", amount: -30, kind: "transfer" }),
    tx({ merchant: "Corner Shop", date: "2026-10-06", amount: -40, category_id: "pay" }), // income category
    tx({ merchant: "Corner Shop", date: "2026-07-01", amount: -7 }), // before the period
    tx({ merchant: "Corner Shop Annex", date: "2026-10-03", amount: -5 }), // another merchant
  ];
  const f = { ...EMPTY_FILTER, merchant: "Corner Shop", fromMonth: "2026-09", toMonth: "2026-11", spendingOnly: true, incomeIds: new Set(["pay"]) };
  assert.deepEqual(filterActivity(rows, f).map((t) => t.amount), [-10]);
  assert.equal(filterActivity(rows, { ...EMPTY_FILTER, merchant: "Corner Shop" }).length, 5);
});
