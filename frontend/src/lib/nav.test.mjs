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
  assert.equal(titleFor("/categories"), "Categories");
  assert.equal(titleFor("/merchants"), "Merchant rules");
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

test("averages sit beside statistics, and a category page belongs to neither Settings nor Categories", () => {
  assert.equal(isActive("/averages", find(DESKTOP_NAV, "Averages")), true);
  assert.equal(isActive("/averages", find(TAB_NAV, "Plan")), true);
  assert.equal(titleFor("/averages"), "Averages");
  assert.equal(phoneTitleFor("/averages"), "Plan");
  const cats = find(SETTINGS_NAV, "Categories");
  assert.equal(isActive("/categories", cats), true);
  assert.equal(isActive("/categories/abc", cats), false);
  assert.equal(SETTINGS_NAV.some((i) => isActive("/categories/abc", i)), false);
  assert.equal(isActive("/categories/abc", find(DESKTOP_NAV, "Statistics")), true);
  assert.equal(isActive("/categories", find(DESKTOP_NAV, "Statistics")), false);
  assert.equal(titleFor("/categories/abc"), "Category");
  assert.equal(titleFor("/categories"), "Categories");
});

test("Subscriptions is a nav item, a phone Plan page and has a title", () => {
  const item = find(DESKTOP_NAV, "Subscriptions");
  assert.equal(isActive("/subscriptions", item), true);
  assert.equal(isActive("/subscriptions", find(TAB_NAV, "Plan")), true);
  assert.equal(titleFor("/subscriptions"), "Subscriptions");
  assert.equal(phoneTitleFor("/subscriptions"), "Plan");
});

test("Cash flow is a nav item and a phone Plan page", () => {
  assert.equal(isActive("/cashflow", find(DESKTOP_NAV, "Cash flow")), true);
  assert.equal(isActive("/cashflow", find(TAB_NAV, "Plan")), true);
  assert.equal(titleFor("/cashflow"), "Cash flow");
  assert.equal(phoneTitleFor("/cashflow"), "Plan");
});

test("Bills is a nav item and a phone Plan page", () => {
  assert.equal(isActive("/bills", find(DESKTOP_NAV, "Bills")), true);
  assert.equal(isActive("/bills", find(TAB_NAV, "Plan")), true);
  assert.equal(titleFor("/bills"), "Bills");
  assert.equal(phoneTitleFor("/bills"), "Plan");
});
