import assert from "node:assert/strict";
import test from "node:test";

import { balanceDomain, balanceLineType, NET_WORTH_DAYS, budgetStatus, monthChange, moveEntry, nextSpan, paceBar, monthTicks, parseLayout, splitShares } from "./dashboard.ts";

test("month change is measured from the last value before the 1st", () => {
  const pts = [{ date: "2026-10-30", net_worth: 80000 }, { date: "2026-10-31", net_worth: 82000 }, { date: "2026-11-05", net_worth: 83000 }];
  const c = monthChange(pts, 83314.25, "2026-11-12");
  assert.equal(c.change, 1314.25);
  assert.ok(Math.abs(c.fraction - 1314.25 / 82000) < 1e-9);
  assert.equal(monthChange([], 1, "2026-11-12"), null);
  assert.equal(monthChange([{ date: "2026-11-02", net_worth: 100 }], 90, "2026-11-12").change, -10);
  assert.equal(monthChange([{ date: "2026-10-02", net_worth: -5 }], 90, "2026-11-12").fraction, null);
});

test("split bar shares", () => {
  const s = splitShares([{ key: "bank", value: 35000 }, { key: "depot", value: 50000 }, { key: "card", value: -15000 }, { key: "cash", value: 0 }]);
  assert.deepEqual(s.map((x) => x.key), ["bank", "depot", "card"]);
  assert.equal(Math.round(s.reduce((a, b) => a + b.fraction, 0) * 1000) / 1000, 1);
  assert.deepEqual(splitShares([{ key: "a", value: 0 }]), []);
});

test("budget status", () => {
  assert.equal(budgetStatus(128.4, 150), "on-track");
  assert.equal(budgetStatus(286, 300), "close");
  assert.equal(budgetStatus(371.15, 300), "over");
  assert.equal(budgetStatus(0, 0), "on-track");
  assert.equal(budgetStatus(5, 0), "over");
});

test("pace bar never overflows", () => {
  assert.deepEqual(paceBar(1198.15, 271, 2200), { spent: 1198.15 / 2200, due: 271 / 2200 });
  const over = paceBar(2000, 1000, 2200);
  assert.ok(Math.abs(over.spent + over.due - 1) < 1e-9);
  assert.deepEqual(paceBar(10, 10, null), { spent: 0, due: 0 });
});

const defaults = [{ id: "nw", visible: true }, { id: "month", visible: true }, { id: "acc", visible: true }, { id: "bud", visible: true }];

test("layout: defaults, unknown ids dropped, new widgets placed after their predecessor", () => {
  assert.deepEqual(parseLayout(undefined, defaults), defaults);
  assert.deepEqual(parseLayout("not json", defaults), defaults);
  const saved = JSON.stringify([{ id: "bud", visible: false }, { id: "gone", visible: true }, { id: "nw", visible: true, span: 12 }, { id: "acc", visible: true, span: 5 }]);
  const out = parseLayout(saved, defaults);
  assert.deepEqual(out.map((x) => x.id), ["bud", "nw", "month", "acc"]);
  assert.equal(out[0].visible, false);
  assert.equal(out[1].span, 12);
  assert.equal(out[3].span, undefined);
});

test("layout: a duplicate id is kept once", () => {
  const out = parseLayout(JSON.stringify([{ id: "nw", visible: true }, { id: "nw", visible: false }]), defaults);
  assert.equal(out.filter((x) => x.id === "nw").length, 1);
});

test("spans cycle and entries move", () => {
  assert.equal(nextSpan(4), 6);
  assert.equal(nextSpan(12), 4);
  assert.deepEqual(moveEntry([1, 2, 3], 1, -1), [2, 1, 3]);
  assert.deepEqual(moveEntry([1, 2, 3], 0, -1), [1, 2, 3]);
  assert.deepEqual(moveEntry([1, 2, 3], 2, 1), [1, 2, 3]);
});

test("balance line steps for daily data, straight for downsampled, never monotone", () => {
  assert.equal(balanceLineType("daily"), "stepAfter");
  assert.equal(balanceLineType(undefined), "stepAfter");
  assert.equal(balanceLineType("weekly"), "linear");
});

test("balance y domain starts at 0 unless the balance goes negative", () => {
  assert.deepEqual(balanceDomain([120, 7000, 340]), [0, 7000]);
  assert.deepEqual(balanceDomain([-300, 100]), [-300, 100]);
  assert.deepEqual(balanceDomain([]), [0, 1]);
  assert.deepEqual(balanceDomain([0, 0]), [0, 1]);
});

test("net worth ranges map to API days within the limit", () => {
  assert.deepEqual(Object.keys(NET_WORTH_DAYS), ["1M", "3M", "6M", "1Y", "all"]);
  assert.ok(Object.values(NET_WORTH_DAYS).every((d) => d >= 1 && d <= 3650));
});

test("month change on a daily series uses the closing balance of the last day before the 1st", () => {
  const pts = [{ date: "2026-10-30", net_worth: 5000 }, { date: "2026-10-31", net_worth: 100 }, { date: "2026-11-01", net_worth: 100 }, { date: "2026-11-05", net_worth: 5100 }];
  assert.equal(monthChange(pts, 5100, "2026-11-12").change, 5000);
});

test("month ticks: the first date of each month, thinned to at most `max`", () => {
  const dates = ["2026-07-01", "2026-07-15", "2026-08-02", "2026-08-20", "2026-09-01", "2026-10-03", "2026-11-01", "2026-12-01"];
  assert.deepEqual(monthTicks(dates), ["2026-07-01", "2026-08-02", "2026-09-01", "2026-10-03", "2026-11-01", "2026-12-01"]);
  assert.deepEqual(monthTicks(dates, 3), ["2026-07-01", "2026-09-01", "2026-11-01"]);
  assert.deepEqual(monthTicks([]), []);
  assert.deepEqual(monthTicks(["2026-12-01T10:00:00", "2026-12-01T11:00:00"]), ["2026-12-01T10:00:00"]);
});
