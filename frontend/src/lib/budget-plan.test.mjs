import assert from "node:assert/strict";
import test from "node:test";

import { chosen, initialTicks, parseAmount, planRows, planTotal } from "./budget-plan.ts";

const figures = (avg, med) => ({ monthly_average: avg, median_month: med, min_month: 0, max_month: 0, last_month: 0, current_month: 0, period_total: 0, payments: 1, series: [] });
const cat = (id, name, own, suggested, extra = {}) => ({ category_id: id, name, type: "expense", parent_id: null, color: null, color_index: 2, icon: null, own: figures(...own), total: figures(...own), share: 0, budget: null, suggested_budget: suggested, own_suggested_budget: suggested, children: [], ...extra });

const list = [
  cat("food", "Food", [0, 0], null, { children: [cat("groc", "Groceries", [430, 410], 450), cat("cafe", "Cafes", [38, 35], 35, { budget: { amount: 40 } })] }),
  cat("fun", "Fun", [120, 90], 90),
  cat(null, "Uncategorized", [50, 50], 50),
];

test("rows are the categories with a suggestion, parents before children, no uncategorized", () => {
  const rows = planRows(list);
  assert.deepEqual(rows.map((r) => [r.id, r.depth]), [["groc", 1], ["cafe", 1], ["fun", 0]]);
  assert.equal(rows[0].median, 410);
  assert.equal(rows[1].hasBudget, true);
});

test("categories that already have a budget start unticked", () => {
  assert.deepEqual([...initialTicks(planRows(list))], ["groc", "fun"]);
});

test("amounts parse with a comma, reject junk and zero", () => {
  assert.equal(parseAmount("12,5"), 12.5);
  assert.equal(parseAmount(" 1'200 "), 1200);
  assert.ok(Number.isNaN(parseAmount("")));
  assert.ok(Number.isNaN(parseAmount("0")));
  assert.ok(Number.isNaN(parseAmount("12.345")));
  assert.ok(Number.isNaN(parseAmount("abc")));
});

test("the choice uses edited text over the suggestion and drops invalid rows", () => {
  const rows = planRows(list);
  const picked = chosen(rows, new Set(["groc", "cafe", "fun"]), { groc: "500", fun: "x" });
  assert.deepEqual(picked, [{ id: "groc", amount: 500 }, { id: "cafe", amount: 35 }]);
  assert.deepEqual(chosen(rows, new Set(), {}), []);
});

test("the total is compared with the average monthly income", () => {
  assert.deepEqual(planTotal([{ id: "a", amount: 450 }, { id: "b", amount: 90.5 }], 4000), { total: 540.5, income: 4000, share: 13.5, over: false });
  assert.equal(planTotal([{ id: "a", amount: 5000 }], 4000).over, true);
  assert.deepEqual(planTotal([{ id: "a", amount: 10 }], null), { total: 10, income: null, share: null, over: false });
  assert.deepEqual(planTotal([{ id: "a", amount: 10 }], 0).income, null);
});
