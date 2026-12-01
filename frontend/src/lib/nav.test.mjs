import assert from "node:assert/strict";
import test from "node:test";

import { DESKTOP_NAV, SETTINGS_NAV, TAB_NAV, isActive, phoneTitleFor, titleFor } from "./nav.ts";

const find = (list, label) => list.find((i) => i.label === label);

test("the overview item is active only on the root", () => {
  const overview = find(DESKTOP_NAV, "Overview");
  assert.equal(isActive("/", overview), true);
  assert.equal(isActive("/transactions", overview), false);
});

test("budgets and goals share one nav item", () => {
  const item = find(DESKTOP_NAV, "Budgets and goals");
  assert.equal(isActive("/budgets", item), true);
  assert.equal(isActive("/goals", item), true);
  assert.equal(isActive("/stats", item), false);
});

test("the phone Plan tab holds budgets, goals and statistics", () => {
  const plan = find(TAB_NAV, "Plan");
  for (const p of ["/budgets", "/goals", "/stats"]) assert.equal(isActive(p, plan), true);
  assert.equal(isActive("/portfolio", plan), false);
});

test("Categories and Rules sit under Settings but keep their routes", () => {
  assert.deepEqual(SETTINGS_NAV.map((i) => i.href), ["/settings", "/categories", "/merchants", "/names", "/trips"]);
  assert.equal(find(DESKTOP_NAV, "Categories"), undefined);
  assert.equal(find(DESKTOP_NAV, "Rules"), undefined);
  assert.equal(titleFor("/categories"), "Settings");
});

test("prefix matching needs a path boundary", () => {
  const item = find(DESKTOP_NAV, "Statistics");
  assert.equal(isActive("/stats/2026", item), true);
  assert.equal(isActive("/statsfoo", item), false);
});

test("titles", () => {
  assert.equal(titleFor("/"), "Overview");
  assert.equal(phoneTitleFor("/"), "Home");
  assert.equal(phoneTitleFor("/stats"), "Plan");
  assert.equal(titleFor("/nope"), null);
});
