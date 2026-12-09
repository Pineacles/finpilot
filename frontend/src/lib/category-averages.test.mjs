import assert from "node:assert/strict";
import test from "node:test";

import { breakdown, foldedCategories, budgetMarker, categoryHref, categoryTransactionsHref, resolveActive, sparkHeights } from "./category-averages.ts";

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
