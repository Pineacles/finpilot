import assert from "node:assert/strict";
import test from "node:test";

import { insights } from "./stats-insights.ts";

const cat = (id, name, total) => ({ category_id: id, name, color_index: 1, total });
const month = (m, running, cats) => ({ month: m, running, total: cats.reduce((s, c) => s + c.total, 0), categories: cats });

const months = [
  month("2026-10", false, [cat("g", "Groceries", 300), cat("t", "Travel", 100)]),
  month("2026-11", false, [cat("g", "Groceries", 442), cat("t", "Travel", 90)]),
  month("2026-12", true, [cat("g", "Groceries", 200), cat("p", "Pets", 40)]),
];

test("the biggest mover compares the last two full months", () => {
  const list = insights(months, 10, 31);
  const mover = list.find((i) => i.kind === "mover");
  assert.equal(mover.categoryKey, "g");
  assert.match(mover.text, /Groceries \+CHF 142/);
  assert.equal(mover.tone, "loss");
});

test("pace projects the running month and names last month", () => {
  const pace = insights(months, 10, 31).find((i) => i.kind === "pace");
  assert.match(pace.text, /On pace for CHF 744 this month, last month CHF 532/);
  assert.equal(pace.tone, "loss");
  assert.equal(insights(months, 3, 31).some((i) => i.kind === "pace"), false); // too early
});

test("a category first seen this month is called out", () => {
  const fresh = insights(months, 10, 31).find((i) => i.kind === "new");
  assert.equal(fresh.text, "New this month: Pets");
  assert.equal(fresh.categoryKey, "p");
});

test("nothing to say with fewer than two months", () => {
  assert.deepEqual(insights([months[0]], 10, 31), []);
});
