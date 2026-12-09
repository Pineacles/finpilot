import assert from "node:assert/strict";
import test from "node:test";

import { dailyRows, insights, paceInsight } from "./stats-insights.ts";

const cat = (id, name, total) => ({ category_id: id, name, color_index: 1, total });
const month = (m, running, cats) => ({ month: m, running, total: cats.reduce((s, c) => s + c.total, 0), categories: cats });

const months = [
  month("2026-10", false, [cat("g", "Groceries", 300), cat("t", "Travel", 100)]),
  month("2026-11", false, [cat("g", "Groceries", 442), cat("t", "Travel", 90)]),
  month("2026-12", true, [cat("g", "Groceries", 200), cat("p", "Pets", 40)]),
];

test("the biggest mover compares the last two full months", () => {
  const list = insights(months);
  const mover = list.find((i) => i.kind === "mover");
  assert.equal(mover.categoryKey, "g");
  assert.match(mover.text, /Groceries \+CHF 142/);
  assert.equal(mover.tone, "loss");
});

test("the mover chip names both months", () => {
  assert.match(insights(months).find((i) => i.kind === "mover").text, /Groceries \+CHF 142, Nov vs Oct/);
});

test("the pace compares with the usual by the same day, never extrapolates", () => {
  const p = paceInsight({ day: 9, spent: 2452, usual: 2142, vs_usual: 310, vs_previous: 150 });
  assert.match(p.text, /^CHF 2.452 by the 9th, CHF 310 more than usual by this day$/);
  assert.equal(p.tone, "loss");
  assert.match(paceInsight({ day: 22, spent: 900, usual: 1000, vs_usual: -100, vs_previous: null }).text, /by the 22nd, CHF 100 less than usual/);
  assert.match(paceInsight({ day: 3, spent: 500, usual: null, vs_usual: null, vs_previous: 80 }).text, /CHF 80 more than last month by this day/);
  assert.match(paceInsight({ day: 11, spent: 500, usual: 495, vs_usual: 5, vs_previous: null }).text, /by the 11th, about as usual/);
  assert.equal(paceInsight({ day: 1, spent: 500, usual: null, vs_usual: null, vs_previous: null }).text, "CHF 500 by the 1st");
  assert.equal(paceInsight({ day: 1, spent: 0, usual: null, vs_usual: null, vs_previous: null }), null);
});

test("a category first seen this month is called out", () => {
  const fresh = insights(months).find((i) => i.kind === "new");
  assert.equal(fresh.text, "New this month: Pets");
  assert.equal(fresh.categoryKey, "p");
});

test("nothing to say with fewer than two months", () => {
  assert.deepEqual(insights([months[0]]), []);
});

test("daily rows put both months on one day axis and leave the future empty", () => {
  const rows = dailyRows(
    { month: "2026-12", points: [{ day: 1, total: 5 }, { day: 2, total: 9 }] },
    { month: "2026-11", points: [{ day: 1, total: 2 }, { day: 2, total: 2 }, { day: 3, total: 40 }] },
  );
  assert.deepEqual(rows, [
    { day: 1, current: 5, previous: 2 },
    { day: 2, current: 9, previous: 2 },
    { day: 3, current: null, previous: 40 },
  ]);
});
