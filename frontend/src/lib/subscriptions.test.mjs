import assert from "node:assert/strict";
import test from "node:test";

import { groupSubscriptions, leadTotal, needsAttention, periodWord, priceChangeLabel } from "./subscriptions.ts";

const sub = (over = {}) => ({
  key: "streamly", merchant: "Streamly", currency: "CHF", frequency: "monthly", amount: 13.9, monthly_cost: 13.9,
  yearly_cost: 166.8, first_date: "2026-09-03", last_date: "2026-12-03", next_expected: "2027-01-03", occurrences: 4,
  late: false, stopped: false, price_change: null, status: "suggested", cancelled_on: null, charged_after_cancel: false, ...over,
});

test("a plain subscription is active, a price change or a late charge needs a look", () => {
  const change = { previous: 12.9, current: 15.9, pct: 23.3, since: "2026-09-03" };
  const g = groupSubscriptions([sub(), sub({ key: "a", price_change: change }), sub({ key: "b", late: true })]);
  assert.deepEqual(g.active.map((s) => s.key), ["streamly"]);
  assert.deepEqual(g.attention.map((s) => s.key), ["a", "b"]);
});

test("decisions move a subscription out of the main list", () => {
  const g = groupSubscriptions([
    sub({ key: "i", status: "ignored" }), sub({ key: "c", status: "cancelled", cancelled_on: "2026-11-20" }),
    sub({ key: "s", stopped: true }), sub({ key: "k", status: "confirmed" }),
  ]);
  assert.deepEqual([g.ignored, g.cancelled, g.stopped, g.active].map((l) => l.map((s) => s.key)), [["i"], ["c"], ["s"], ["k"]]);
});

test("a charge after cancelling is the loudest case", () => {
  const s = sub({ status: "cancelled", cancelled_on: "2026-11-20", charged_after_cancel: true });
  assert.equal(needsAttention(s), true);
  assert.deepEqual(groupSubscriptions([s]).attention, [s]);
  assert.equal(needsAttention(sub({ status: "ignored", late: true })), false);
});

test("labels", () => {
  assert.equal(periodWord("quarterly"), "a quarter");
  assert.equal(priceChangeLabel({ previous: 10, current: 12, pct: 20, since: "2026-01-01" }), "Price up 20.0%");
  assert.equal(priceChangeLabel({ previous: 10, current: 9.5, pct: -5, since: "2026-01-01" }), "Price down 5.0%");
});

test("the lead total is the base currency when there is one", () => {
  const t = [{ currency: "USD", monthly: 30, yearly: 360, count: 2 }, { currency: "CHF", monthly: 10, yearly: 120, count: 1 }];
  assert.equal(leadTotal(t).currency, "CHF");
  assert.equal(leadTotal([t[0]]).currency, "USD");
  assert.equal(leadTotal([]), null);
});
