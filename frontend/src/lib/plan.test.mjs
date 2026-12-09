import assert from "node:assert/strict";
import test from "node:test";

import {
  budgetBar, budgetState, categoryBars, goalMonthly, goalPercent, monthLong, monthShort, recentMonths, stackMonths, suggest,
} from "./plan.ts";

test("budget state: on track, close from 85 percent, over above 100", () => {
  assert.equal(budgetState(412.6, 600), "on-track");
  assert.equal(budgetState(255, 300), "close");
  assert.equal(budgetState(300, 300), "close");
  assert.equal(budgetState(371.15, 300), "over");
  assert.equal(budgetState(0, 0), "on-track");
  assert.equal(budgetState(5, 0), "over");
});

test("budget bar: over fills the track and hatches the part above the amount", () => {
  assert.deepEqual(budgetBar(150, 300), { fill: 0.5, overFrom: null });
  const over = budgetBar(400, 300);
  assert.equal(over.fill, 1);
  assert.equal(over.overFrom, 0.75);
});

const budgets = [
  { id: "g", name: "Groceries", amount: 600, spent: 412.6, remaining: 187.4, period: "monthly", category_id: "c1" },
  { id: "e", name: "Eating out", amount: 300, spent: 286, remaining: 14, period: "monthly", category_id: "c2" },
  { id: "t", name: "Transport", amount: 150, spent: 128.4, remaining: 21.6, period: "monthly", category_id: "c3" },
];

test("suggestion: the hottest budget, a donor with room, a move in tens within its room", () => {
  const s = suggest(budgets, 12, 30);
  assert.equal(s.name, "Eating out");
  assert.equal(s.daysLeft, 18);
  assert.equal(s.donor.name, "Groceries");
  assert.ok(s.move >= 10 && s.move % 10 === 0 && s.move <= 180);
});

test("suggestion: none when everything is on track, no donor when nobody has room", () => {
  assert.equal(suggest([budgets[0]], 12, 30), null);
  const s = suggest([budgets[1]], 12, 30);
  assert.equal(s.donor, null);
  assert.equal(s.move, 0);
});

test("suggestion ignores non monthly budgets", () => {
  assert.equal(suggest([{ ...budgets[1], period: "yearly" }], 12, 30), null);
});

test("suggestion uses category budgets only: the overall budget is neither hot nor a donor", () => {
  const overall = { id: "all", name: "Everything", amount: 3000, spent: 3400, remaining: 0, period: "monthly", category_id: null };
  assert.equal(suggest([overall], 12, 30), null);
  const s = suggest([overall, ...budgets], 12, 30);
  assert.equal(s.name, "Eating out");
  assert.equal(s.donor.name, "Groceries");
  const roomy = { ...overall, amount: 9000, spent: 100, remaining: 8900 };
  assert.equal(suggest([budgets[1], roomy], 12, 30).donor, null);
});

test("goal progress and monthly pace", () => {
  const g = { target_amount: 6000, current_amount: 3150, target_date: "2027-03-31" };
  assert.equal(goalPercent(g), 53);
  // 2850 over four months (Nov to Mar)
  assert.equal(goalMonthly(g, "2026-11-12"), 712.5);
  assert.equal(goalMonthly({ ...g, target_date: null }, "2026-11-12"), null);
  assert.equal(goalMonthly({ ...g, current_amount: 6000 }, "2026-11-12"), null);
  assert.equal(goalMonthly({ ...g, target_date: "2026-11-30" }, "2026-11-12"), null);
});

const cat = (id, name, tone, total) => ({ category_id: id, name, color_index: tone, total });
const months = [
  { month: "2026-09", running: false, total: 30, categories: [cat("a", "Groceries", 2, 20), cat("b", "Shopping", 5, 10)] },
  { month: "2026-10", running: false, total: 45, categories: [cat("a", "Groceries", 2, 25), cat("c", "Fun", null, 15), cat("b", "Shopping", 5, 5)] },
  { month: "2026-11", running: true, total: 8, categories: [cat("a", "Groceries", 2, 8)] },
];

test("stacking keeps the top categories with their own colour and folds the rest into Other", () => {
  const { series, rows } = stackMonths(months, 2);
  assert.deepEqual(series.map((s) => s.key), ["a", "b", "other"]);
  assert.equal(series[0].tone, 2);
  assert.equal(series[2].tone, null);
  assert.equal(rows[1].a, 25);
  assert.equal(rows[1].other, 15);
  assert.equal(rows[2].running, true);
  assert.equal(rows[2].b, 0);
});

test("stacking without overflow has no Other series", () => {
  assert.equal(stackMonths(months, 5).series.some((s) => s.key === "other"), false);
});

test("category bars sort by amount and compare with the previous month", () => {
  const cur = { month: "2026-11", running: true, total: 0, categories: [cat("b", "Shopping", 5, 40), cat("a", "Groceries", 2, 90), cat("z", "New", 1, 0)] };
  const prev = { month: "2026-10", running: false, total: 0, categories: [cat("a", "Groceries", 2, 100)] };
  const bars = categoryBars(cur, prev);
  assert.deepEqual(bars.map((b) => b.key), ["a", "b"]);
  assert.equal(bars[0].change, -10);
  assert.equal(bars[1].previous, 0);
  assert.deepEqual(categoryBars(undefined, prev), []);
});

test("month names", () => {
  assert.equal(monthShort("2026-11"), "Nov");
  assert.equal(monthLong("2026-03"), "March");
});

test("the months to toggle between end on the current one", () => {
  assert.deepEqual(recentMonths("2026-11-12", 3), ["2026-09", "2026-10", "2026-11"]);
  assert.deepEqual(recentMonths("2026-01-31", 2), ["2025-12", "2026-01"]);
});

test("the suggestion names the budgets it would change", () => {
  const s = suggest(budgets, 12, 30);
  assert.ok(s.id && s.donor.id && s.id !== s.donor.id);
});

test("budget pace: the share of the period gone and what the spending adds up to", async () => {
  const { budgetPace } = await import("./plan.ts");
  const mid = budgetPace(150, 300, "monthly", "2026-11-15"); // 15 of 30 days
  assert.equal(mid.elapsed, 0.5);
  assert.equal(mid.projected, 300);
  assert.equal(mid.within, true);
  assert.equal(budgetPace(200, 300, "monthly", "2026-11-15").within, false);
  assert.equal(budgetPace(10, 300, "monthly", "2026-11-02"), null); // too early to say
  assert.equal(budgetPace(10, 0, "monthly", "2026-11-15"), null);
  assert.equal(budgetPace(70, 100, "weekly", "2026-12-09").elapsed, 3 / 7); // a Wednesday
  assert.equal(budgetPace(0, 100, "yearly", "2026-07-02").elapsed.toFixed(2), "0.50");
});

test("budgetStatus: a steady category projects, and the chip agrees with the sentence", async () => {
  const { budgetStatus } = await import("./plan.ts");
  // 500 of 600 by day 10 of 30, 12 payments on 9 days: on pace for 1500, so not On track.
  const steady = budgetStatus({ spent: 500, amount: 600, period: "monthly", payment_count: 12, payment_days: 9 }, "2026-11-10", { running: true });
  assert.equal(steady.pace.within, false);
  assert.equal(steady.state, "close");
  // Within pace stays On track.
  const fine = budgetStatus({ spent: 100, amount: 600, period: "monthly", payment_count: 8, payment_days: 6 }, "2026-11-15", { running: true });
  assert.equal(fine.pace.within, true);
  assert.equal(fine.state, "on-track");
  // Already over is Over whatever the pace.
  assert.equal(budgetStatus({ spent: 700, amount: 600, period: "monthly", payment_count: 9, payment_days: 7 }, "2026-11-20", { running: true }).state, "over");
});

test("budgetStatus: one big early payment gets no projection and no pace warning", async () => {
  const { budgetStatus } = await import("./plan.ts");
  const lump = budgetStatus({ spent: 500, amount: 600, period: "monthly", payment_count: 1, payment_days: 1 }, "2026-11-10", { running: true });
  assert.equal(lump.pace, null);
  assert.equal(lump.state, "on-track"); // spent and left only
  // Few payments on few days is still lumpy, even above the payment count.
  assert.equal(budgetStatus({ spent: 500, amount: 600, period: "monthly", payment_count: 6, payment_days: 3 }, "2026-11-10", { running: true }).pace, null);
  assert.equal(budgetStatus({ spent: 500, amount: 600, period: "monthly", payment_count: 5, payment_days: 5 }, "2026-11-10", { running: true }).pace, null);
});

test("budgetStatus: a recurring category and a past month get no projection", async () => {
  const { budgetStatus } = await import("./plan.ts");
  const spread = { spent: 500, amount: 600, period: "monthly", payment_count: 12, payment_days: 9 };
  assert.equal(budgetStatus(spread, "2026-11-10", { running: true, lumpy: true }).pace, null);
  assert.equal(budgetStatus(spread, "2026-11-10", { running: false }).pace, null);
  assert.equal(budgetStatus(spread, "2026-11-10", { running: true, lumpy: true }).state, "on-track");
});
