import assert from "node:assert/strict";
import test from "node:test";

import { budgetBarPct, unusualReason, weekLabel, weekVerdict } from "./weekly-recap.ts";

test("verdict says more, less, same or nothing", () => {
  assert.equal(weekVerdict({ spent: 100, previous_spent: 50, change: 50, change_pct: 100 }), "More than the week before (100.0%).");
  assert.equal(weekVerdict({ spent: 40, previous_spent: 50, change: -10, change_pct: -20 }), "Less than the week before (20.0%).");
  assert.equal(weekVerdict({ spent: 50, previous_spent: 50, change: 0, change_pct: 0 }), "The same as the week before.");
  assert.equal(weekVerdict({ spent: 0, previous_spent: 0, change: 0, change_pct: null }), "Nothing spent in either week.");
  assert.equal(weekVerdict({ spent: 30, previous_spent: 0, change: 30, change_pct: null }), "Nothing was spent the week before.");
});

test("the budget bar stops at full and never goes below zero", () => {
  assert.equal(budgetBarPct({ weekly_share: 100, used_pct: 83.3, over: false }), 83.3);
  assert.equal(budgetBarPct({ weekly_share: 100, used_pct: 250, over: true }), 100);
  assert.equal(budgetBarPct({ weekly_share: 100, used_pct: -5, over: false }), 0);
});

test("labels", () => {
  assert.equal(unusualReason("large_for_category"), "Large for its category");
  assert.equal(weekLabel("2026-11-30", "2026-12-06", (d) => d.slice(5)), "11-30 to 12-06");
});
