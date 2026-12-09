import assert from "node:assert/strict";
import test from "node:test";

import { categoryInfo, categoryTrend, monthsFor, parseSelection, trendAverage } from "./stats-select.ts";

const month = (m, running, cats) => ({ month: m, running, total: cats.reduce((s, c) => s + c.total, 0), categories: cats });
const cat = (id, name, total) => ({ category_id: id, name, color_index: 2, total });
const months = [
  month("2026-04", false, [cat("g", "Groceries", 300), cat(null, "Uncategorized", 20)]),
  month("2026-05", false, [cat("g", "Groceries", 400), cat("t", "Travel", 90)]),
  month("2026-06", true, [cat("t", "Travel", 50)]),
];

test("the selection is read from the URL and bad values fall back", () => {
  const url = (o) => (k) => o[k] ?? null;
  assert.deepEqual(parseSelection(url({ period: "12", month: "2026-05", cat: "g" })), { period: "12", month: "2026-05", category: "g" });
  assert.deepEqual(parseSelection(url({ period: "7", month: "May", cat: "" })), { period: "6", month: null, category: null });
  assert.equal(parseSelection(url({ month: "2026-13" })).month, null);
});

test("a selected month narrows the breakdown to that month, an unknown month leaves all", () => {
  assert.deepEqual(monthsFor(months, "2026-05").map((m) => m.month), ["2026-05"]);
  assert.equal(monthsFor(months, "2019-01").length, 3);
  assert.equal(monthsFor(months, null).length, 3);
});

test("a category trend has one point per month, zero where it was not used", () => {
  assert.deepEqual(categoryTrend(months, "g").map((p) => p.value), [300, 400, 0]);
  assert.deepEqual(categoryTrend(months, "uncategorized").map((p) => p.value), [20, 0, 0]);
});

test("the average leaves the running month out", () => {
  assert.equal(trendAverage(categoryTrend(months, "g")), 350);
  assert.equal(trendAverage(categoryTrend([months[2]], "t")), 50);
  assert.equal(trendAverage([]), null);
});

test("category info finds the name and colour in any month", () => {
  assert.deepEqual(categoryInfo(months, "t"), { name: "Travel", tone: 2, categoryId: "t" });
  assert.equal(categoryInfo(months, "zz"), null);
});
