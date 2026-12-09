import assert from "node:assert/strict";
import test from "node:test";

import { balanceAt, chartRows, eventsWithin, evenTicks, kindWord, lowestWithin } from "./cashflow-forecast.ts";

const dates = Array.from({ length: 91 }, (_, i) => {
  const d = new Date(Date.UTC(2026, 11, 9 + i, 12));
  return d.toISOString().slice(0, 10);
});
const series = dates.map((_, i) => 1000 - i * 10 + (i === 40 ? 500 : 0));

test("chart rows cut the series to the horizon", () => {
  assert.equal(chartRows(dates, series, 30).length, 31);
  assert.equal(chartRows(dates, series, 90).length, 91);
  assert.equal(chartRows(dates, series, 500).length, 91);
  assert.deepEqual(chartRows(dates, series, 0), [{ date: "2026-12-09", balance: 1000 }]);
});

test("ticks are evenly spaced and start at day zero", () => {
  const t = evenTicks(chartRows(dates, series, 60), 4);
  assert.equal(t[0], "2026-12-09");
  assert.ok(t.length >= 4 && t.length <= 6);
  assert.deepEqual(evenTicks([], 4), []);
});

test("lowest point within the horizon", () => {
  assert.deepEqual(lowestWithin(dates, series, 30), { date: dates[30], balance: 700 });
  assert.deepEqual(lowestWithin(dates, series, 90), { date: dates[90], balance: 100 });
  assert.equal(lowestWithin([], [], 30), null);
});

test("milestone lookup and event filtering", () => {
  assert.equal(balanceAt({ start: 1, lowest: null, series: [], milestones: [{ days: 30, balance: 5 }] }, 30), 5);
  assert.equal(balanceAt({ start: 1, lowest: null, series: [], milestones: [] }, 60), null);
  const ev = [{ date: "2026-12-25" }, { date: "2027-01-08" }, { date: "2027-01-09" }, { date: "2027-02-01" }];
  assert.deepEqual(eventsWithin(ev, "2026-12-09", 30).map((e) => e.date), ["2026-12-25", "2027-01-08"]);
  assert.equal(kindWord("income"), "Income");
});
