import assert from "node:assert/strict";
import test from "node:test";

import { stackMonths } from "./plan.ts";
import { breakdown, foldedCategories, budgetMarker, categoryHref, categoryTransactionsHref, categoryTree, merchantHref, suggestBudgetHref, UNCATEGORIZED_HREF, resolveActive, sparkHeights, categorySeries } from "./category-averages.ts";

const cat = (id, name, total, tone = 0) => ({ category_id: id, name, color_index: tone, total });
const month = (month, categories) => ({ month, running: false, total: 0, categories });

test("category links skip the folded and uncategorized rows", () => {
  assert.equal(categoryHref("abc"), "/categories/abc");
  assert.equal(categoryHref("a b"), "/categories/a%20b");
  assert.equal(categoryHref(null), null);
  assert.equal(categoryHref("other"), null);
  assert.equal(categoryHref("uncategorized"), null);
  assert.equal(categoryTransactionsHref("x y"), "/transactions?category=x%20y");
});

test("breakdown sums the months, folds the small ones and keeps them reachable", () => {
  const months = [
    month("2026-09", [cat("a", "Rent", 100), cat("b", "Food", 40), cat("c", "Fun", 5), cat("d", "Gym", 3)]),
    month("2026-10", [cat("a", "Rent", 100), cat("b", "Food", 60), cat("c", "Fun", 5), cat("e", "Pets", 2)]),
  ];
  const b = breakdown(months, 2);
  assert.deepEqual(b.head.map((r) => [r.name, r.total]), [["Rent", 200], ["Food", 100]]);
  assert.deepEqual(b.rest.map((r) => r.name), ["Fun", "Gym", "Pets"]);
  assert.equal(b.other.total, 15);
  assert.equal(b.other.key, "other");
  assert.equal(b.total, 315);
  assert.equal(b.head[0].share, 63.5);
});

test("breakdown does not hide a single category behind Other", () => {
  const b = breakdown([month("2026-10", [cat("a", "A", 50), cat("b", "B", 40), cat("c", "C", 10)])], 2);
  assert.equal(b.other, null);
  assert.equal(b.head.length, 3);
});

test("breakdown leaves out zero and refund-only categories and handles no data", () => {
  const b = breakdown([month("2026-10", [cat("a", "A", 50), cat("r", "Refunds", -5), cat(null, "Uncategorized", 0)])], 5);
  assert.deepEqual(b.head.map((r) => r.name), ["A"]);
  assert.deepEqual(breakdown([], 5), { head: [], rest: [], other: null, total: 0 });
});

test("an active small category lights Other when only Other is shown", () => {
  assert.equal(resolveActive("c", new Set(["a", "other"])), "other");
  assert.equal(resolveActive("a", new Set(["a", "other"])), "a");
  assert.equal(resolveActive("c", new Set(["a"])), null);
  assert.equal(resolveActive(null, new Set(["a"])), null);
});

test("budget marker words", () => {
  assert.deepEqual(budgetMarker("over"), { word: "Over", tone: "loss" });
  assert.equal(budgetMarker("under").tone, "gain");
  assert.equal(budgetMarker("on").word, "On budget");
});

test("spark heights are relative to the largest month, gaps stay gaps", () => {
  assert.deepEqual(sparkHeights([null, 50, 100, -10]), [null, 0.5, 1, 0]);
  assert.deepEqual(sparkHeights([0, 0]), [0, 0]);
  assert.deepEqual(sparkHeights([]), []);
});

test("folded categories are the ones stackMonths puts into Other", () => {
  const months = [month("2026-10", [cat("a", "A", 50), cat("b", "B", 40), cat("c", "C", 10), cat("d", "D", 5)])];
  assert.deepEqual(foldedCategories(months, 2).map((r) => r.name), ["C", "D"]);
  assert.deepEqual(foldedCategories(months, 5), []);
});

test("links: children filter, uncategorized and the prefilled budget", () => {
  assert.equal(categoryTransactionsHref("x", true), "/transactions?category=x&children=1");
  assert.equal(UNCATEGORIZED_HREF, "/transactions?chip=uncategorized");
  assert.equal(suggestBudgetHref("c 1", "Eating out", 1050), "/budgets?new=1&category=c%201&name=Eating%20out&amount=1050");
});

test("categoryTree walks every level below", () => {
  const cats = [{ id: "a", parent_id: null }, { id: "b", parent_id: "a" }, { id: "c", parent_id: "b" }, { id: "d", parent_id: null }];
  assert.deepEqual([...categoryTree("a", cats)].sort(), ["a", "b", "c"]);
  assert.deepEqual([...categoryTree("d", cats)], ["d"]);
});

test("a kept list makes the chart and the breakdown fold the same categories", () => {
  const months = [month("2026-09", [cat("a", "Rent", 100), cat("b", "Food", 40), cat("c", "Fun", 5), cat("e", "Pets", 3), cat("d", "Gym", 0)])];
  const b = breakdown(months, 2);
  const { series } = stackMonths(months, 2, b.head.map((r) => r.key));
  assert.deepEqual(series.map((s) => s.key), ["a", "b", "other"]);
  assert.equal(b.rest.length, 2);
  // a single leftover is shown as itself by the breakdown, so the chart does not fold it either
  const one = stackMonths(months, 3, breakdown(months, 3).head.map((r) => r.key));
  assert.deepEqual(one.series.map((s) => s.key), ["a", "b", "c", "e"]);
});

test("a merchant opens its exact payments for the period, spending only", () => {
  assert.equal(
    merchantHref("Corner Shop & Co", "2026-06", "2026-11"),
    "/transactions?merchant=Corner%20Shop%20%26%20Co&from=2026-06&to=2026-11&spending=1",
  );
});

test("a row's strip has one total per month, and Other sums the folded categories", () => {
  const months = [month("2026-10", [cat("a", "A", 10), cat("b", "B", 5)]), month("2026-11", [cat("a", "A", 20)]), month("2026-12", [cat("b", "B", 2.5), cat(null, "Loose", 1)])];
  assert.deepEqual(categorySeries(months, new Set(["a"])), [10, 20, 0]);
  assert.deepEqual(categorySeries(months, new Set(["b", "uncategorized"])), [5, 0, 3.5]);
});
