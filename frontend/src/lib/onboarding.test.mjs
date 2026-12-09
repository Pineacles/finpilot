import assert from "node:assert/strict";
import test from "node:test";

import { monthStart, nextStep, parseAmount, showGuide } from "./onboarding.ts";

test("the guide shows only without accounts, until skipped, and stays once started", () => {
  assert.equal(showGuide({ loaded: false, accountCount: 0, dismissed: false, started: false }), false);
  assert.equal(showGuide({ loaded: true, accountCount: 0, dismissed: false, started: false }), true);
  assert.equal(showGuide({ loaded: true, accountCount: 2, dismissed: false, started: false }), false);
  assert.equal(showGuide({ loaded: true, accountCount: 1, dismissed: false, started: true }), true);
  assert.equal(showGuide({ loaded: true, accountCount: 0, dismissed: true, started: true }), false);
});

test("steps run account, data, budget, then end", () => {
  assert.equal(nextStep("account"), "data");
  assert.equal(nextStep("data"), "budget");
  assert.equal(nextStep("budget"), null);
});

test("amounts", () => {
  assert.deepEqual(parseAmount("1'250,50"), { ok: true, value: 1250.5 });
  assert.deepEqual(parseAmount(" 80 "), { ok: true, value: 80 });
  assert.equal(parseAmount("").ok, false);
  assert.deepEqual(parseAmount("", { allowEmpty: true }), { ok: true, value: null });
  assert.equal(parseAmount("0").ok, false);
  assert.equal(parseAmount("-5").ok, false);
  assert.deepEqual(parseAmount("-5", { allowNegative: true }), { ok: true, value: -5 });
  assert.equal(parseAmount("1.234").ok, false);
  assert.equal(parseAmount("abc").ok, false);
});

test("month start", () => {
  assert.equal(monthStart("2026-12-10"), "2026-12-01");
});
