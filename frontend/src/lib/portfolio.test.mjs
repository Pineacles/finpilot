import assert from "node:assert/strict";
import test from "node:test";

import {
  byWeight, dayTotals, inRange, latestTrades, liveTotal, niceDomain, niceScale, placeMarkers, rangeStart, selectHolding,
  tickerShort, totalReturn, closeLine, groupHoldings, instrumentGroup, rangeTrend, fxLine,
} from "./portfolio.ts";

const pos = [
  { symbol: "B", quantity: 10, avg_cost_price: 10, last_price: 12, market_value: 120, weight_pct: 30 },
  { symbol: "A", quantity: 20, avg_cost_price: 10, last_price: 14, market_value: 280, weight_pct: 70 },
];

test("holdings sort by weight and the selection falls back to the heaviest", () => {
  assert.deepEqual(byWeight(pos).map((p) => p.symbol), ["A", "B"]);
  assert.equal(selectHolding(pos, null), "A");
  assert.equal(selectHolding(pos, "B"), "B");
  assert.equal(selectHolding(pos, "GONE"), "A");
  assert.equal(selectHolding([], "B"), null);
});

test("day totals and live total use the implied exchange rate", () => {
  const live = { A: { price: 15, change: 1, change_pct: 7 }, B: { price: 12, change: 0, change_pct: 0 } };
  const d = dayTotals(pos, live);
  assert.equal(d.amount, 20);
  assert.ok(Math.abs(d.fraction - 20 / 400) < 1e-9);
  assert.equal(liveTotal(pos, live, 5), 20 * 15 + 10 * 12 + 5);
  assert.equal(dayTotals([], {}).fraction, 0);
});

test("total return prefers the money put in and falls back to the cost basis", () => {
  assert.deepEqual(totalReturn(110, 100, 90), { amount: 10, fraction: 0.1, basis: "deposits" });
  assert.deepEqual(totalReturn(110, 0, 100), { amount: 10, fraction: 0.1, basis: "cost" });
  assert.equal(totalReturn(10, 0, 0).fraction, 0);
});

test("buys funded from outside are invested money, not profit", () => {
  // 1000 deposited and 500 of shares bought without a cash effect: invested is 1500, value 1600
  const r = totalReturn(1600, 1500, 500, 1000);
  assert.equal(r.amount, 100);
  assert.equal(r.basis, "deposits");
});

test("return on cost leaves the cash out of the value", () => {
  // 1580 of holdings bought for 1400, plus 8545.50 cash from a sale and no deposits: the gain is 180
  const r = totalReturn(10125.5, 0, 1400, 8545.5);
  assert.equal(r.basis, "cost");
  assert.equal(r.amount, 180);
  assert.ok(Math.abs(r.fraction - 180 / 1400) < 1e-12);
  // against deposits the cash is part of the value
  assert.deepEqual(totalReturn(10125.5, 10000, 1400, 8545.5), { amount: 125.5, fraction: 0.012550000000000001, basis: "deposits" });
});

test("the value line ends on the live total", () => {
  const pts = [{ date: "2026-11-10", value: 100, cost: 1 }, { date: "2026-11-12", value: 101 }];
  assert.deepEqual(closeLine(pts, 105, "2026-11-12").at(-1), { date: "2026-11-12", value: 105 });
  assert.equal(closeLine(pts, 105, "2026-11-12").length, 2);
  assert.deepEqual(closeLine(pts.slice(0, 1), 105, "2026-11-12").map((p) => p.value), [100, 105]);
  assert.deepEqual(closeLine(pts, 0, "2026-11-12").at(-1), { date: "2026-11-12", value: 101 });
});

test("range starts, clamping the day to the shorter month", () => {
  assert.equal(rangeStart("ALL", "2026-11-12"), null);
  assert.equal(rangeStart("1M", "2026-11-12"), "2026-10-12");
  assert.equal(rangeStart("6M", "2026-11-12"), "2026-05-12");
  assert.equal(rangeStart("1Y", "2026-11-12"), "2025-11-12");
  assert.equal(rangeStart("1M", "2026-03-31"), "2026-02-28");
  const pts = [{ date: "2025-01-01" }, { date: "2026-10-20" }, { date: "2026-11-11" }];
  assert.equal(inRange(pts, "1M", "2026-11-12").length, 2);
  assert.equal(inRange(pts, "ALL", "2026-11-12").length, 3);
});

test("nice domain pads and rounds, and survives a flat series", () => {
  const [lo, hi] = niceDomain([40100, 50272]);
  assert.ok(lo <= 40100 && hi >= 50272 && lo > 0);
  const { ticks } = niceScale([40100, 50272]);
  assert.ok(ticks.length >= 3 && ticks.length <= 5);
  assert.equal(ticks[0], lo);
  assert.equal(ticks[ticks.length - 1], hi);
  const step = ticks[1] - ticks[0];
  assert.ok(ticks.every((t, i) => i === 0 || Math.abs(t - ticks[i - 1] - step) < 1e-6));
  assert.deepEqual(niceScale([100.2, 121.4]).ticks.every((t) => t === Math.round(t * 100) / 100), true);
  const [a, b] = niceDomain([100, 100]);
  assert.ok(a < 100 && b > 100);
  assert.deepEqual(niceDomain([]), [0, 1]);
});

test("markers sit on the chart day, intraday on the closest time, outside the window none", () => {
  const trades = [
    { id: "1", type: "buy", executed_at: "2026-10-14T00:00:00Z", date: "2026-10-14" },
    { id: "2", type: "deposit", executed_at: "2026-10-14T00:00:00Z", date: "2026-10-14" },
    { id: "3", type: "dividend", executed_at: "2025-01-01T00:00:00Z", date: "2025-01-01" },
  ];
  const daily = [{ date: "2026-10-10" }, { date: "2026-10-13" }, { date: "2026-10-15" }];
  const m = placeMarkers(daily, trades);
  assert.equal(m.length, 1);
  assert.equal(m[0].at, "2026-10-13");
  const intraday = [{ date: "2026-10-14 08:00" }, { date: "2026-10-14 09:00" }];
  const t2 = [{ id: "9", type: "sell", executed_at: "2026-10-14T08:50:00Z", date: "2026-10-14" }];
  assert.equal(placeMarkers(intraday, t2)[0].at, "2026-10-14 09:00");
  assert.deepEqual(placeMarkers([], trades), []);
});

test("latest trades are newest first and leave cash movements out", () => {
  const t = [
    { type: "buy", executed_at: "2026-01-01T00:00:00Z" },
    { type: "deposit", executed_at: "2026-03-01T00:00:00Z" },
    { type: "dividend", executed_at: "2026-02-01T00:00:00Z" },
  ];
  assert.deepEqual(latestTrades(t, 5).map((x) => x.type), ["dividend", "buy"]);
  assert.equal(latestTrades(t, 1).length, 1);
});

test("ticker chip text", () => {
  assert.equal(tickerShort("VWRL.SW"), "VWRL");
  assert.equal(tickerShort("brk-b"), "BRK-B");
  assert.equal(tickerShort("ABCDEFGH"), "ABCDE");
});

import { allocation } from "./portfolio.ts";

test("allocation keeps the heaviest holdings with their colour and folds the rest into Other", () => {
  const ps = Array.from({ length: 8 }, (_, i) => ({ symbol: `S${i}`, name: `N${i}`, weight_pct: 30 - i * 3, color_index: i % 6 }));
  const seg = allocation(ps, 6);
  assert.equal(seg.length, 7);
  assert.equal(seg[0].key, "S0");
  assert.equal(seg[6].key, "other");
  assert.equal(seg[6].tone, null);
  assert.equal(seg[6].weight, 30 - 18 + (30 - 21));
  assert.equal(allocation(ps.slice(0, 3), 6).some((s) => s.key === "other"), false);
  assert.deepEqual(allocation([{ symbol: "Z", name: "Z", weight_pct: 0, color_index: 1 }]), []);
});

test("instrument group: ETFs and stocks from the classification, hand-priced ones from the name", () => {
  assert.equal(instrumentGroup({ asset_type: "etf", name: "Anything" }), "etf");
  assert.equal(instrumentGroup({ asset_type: "index", name: "SMI" }), "etf");
  assert.equal(instrumentGroup({ asset_type: "equity", name: "Apple Inc." }), "stock");
  assert.equal(instrumentGroup({ asset_type: "private", name: "iShares Core MSCI World UCITS ETF" }), "etf");
  assert.equal(instrumentGroup({ asset_type: "private", name: "Vanguard FTSE All-World" }), "etf");
  assert.equal(instrumentGroup({ asset_type: "private", name: "Nestle SA" }), "stock");
  assert.equal(instrumentGroup({ asset_type: "equity", name: "Xtrackers MSCI USA UCITS ETF 1C" }), "etf");
  assert.equal(instrumentGroup({ asset_type: "crypto", name: "Bitcoin" }), "other");
  assert.equal(instrumentGroup({ asset_type: "bond", name: "Swiss Confederation 2030" }), "other");
  assert.equal(instrumentGroup({ name: "Netflix" }), "stock");
});

test("holdings group into ETFs, then stocks, then other, each by weight with a subtotal", () => {
  const p = (symbol, asset_type, name, market_value, weight_pct, unrealized_pnl, extra = {}) =>
    ({ symbol, asset_type, name, market_value, weight_pct, unrealized_pnl, ...extra });
  const groups = groupHoldings([
    p("AAPL", "equity", "Apple", 200, 20, 50),
    p("VT", "etf", "Vanguard Total World", 500, 50, 100),
    p("NESN", "private", "Nestle", 100, 10, -20),
    p("SPI", "private", "iShares SPI ETF", 150, 15, 10),
    p("BTC", "crypto", "Bitcoin", 50, 5, 5),
  ]);
  assert.deepEqual(groups.map((g) => g.key), ["etf", "stock", "other"]);
  assert.deepEqual(groups.map((g) => g.label), ["ETFs", "Stocks", "Other"]);
  assert.deepEqual(groups[0].positions.map((x) => x.symbol), ["VT", "SPI"]);
  assert.deepEqual(groups[1].positions.map((x) => x.symbol), ["AAPL", "NESN"]);
  assert.equal(groups[0].value, 650);
  assert.equal(groups[0].weight, 65);
  assert.equal(groups[0].pnl, 110);
  assert.ok(Math.abs(groups[0].pnlFraction - 110 / 540) < 1e-9);
  assert.equal(groups[1].pnl, 30);
  assert.equal(groups[0].partial, false);
});

test("holding groups: no empty groups, a holding without a rate stays out of the sums and marks it partial", () => {
  const groups = groupHoldings([
    { symbol: "A", asset_type: "equity", name: "A", market_value: 100, weight_pct: 100, unrealized_pnl: 10 },
    { symbol: "B", asset_type: "equity", name: "B", market_value: 0, weight_pct: 0, unrealized_pnl: 0, fx_unavailable: true },
  ]);
  assert.equal(groups.length, 1);
  assert.equal(groups[0].value, 100);
  assert.equal(groups[0].partial, true);
  assert.deepEqual(groupHoldings([]), []);
});

test("range trend: up is gain, down is loss, flat or too short is flat", () => {
  assert.equal(rangeTrend([10, 8, 12]), "gain");
  assert.equal(rangeTrend([10, 14, 9]), "loss");
  assert.equal(rangeTrend([10, 12, 10]), "flat");
  assert.equal(rangeTrend([10]), "flat");
  assert.equal(rangeTrend([]), "flat");
});

test("instrument group: the broker's stored type wins, the name is only a fallback", () => {
  assert.equal(instrumentGroup({ instrument_type: "etf", asset_type: "private", name: "Some Fund" }), "etf");
  assert.equal(instrumentGroup({ instrument_type: "stock", asset_type: "private", name: "Leveraged ETF Holdings Inc." }), "stock");
  assert.equal(instrumentGroup({ instrument_type: "bond", asset_type: "private", name: "Confederation 2030" }), "other");
  assert.equal(instrumentGroup({ instrument_type: null, asset_type: "private", name: "iShares Core SPI ETF" }), "etf");
  assert.equal(instrumentGroup({ instrument_type: "cash", asset_type: "equity", name: "Apple" }), "stock");
});

test("niceScale never starts below zero when every value is positive", () => {
  const s = niceScale([1000, 60000, 58000]);
  assert.equal(s.domain[0], 0);
  assert.equal(s.ticks.every((t) => t >= 0), true);
  assert.equal(niceScale([-50, 20]).domain[0] < 0, true);
});

test("fxLine names the rate and its day, and marks a last known rate", () => {
  const usd = { currency: "USD", base_currency: "CHF" };
  assert.deepEqual(fxLine({ ...usd, fx_rate: 0.81236, fx_rate_date: "2026-12-09", fx_rate_last_known: false }, "2026-12-09"), { text: "1 USD = 0.8124 CHF, today", lastKnown: false });
  assert.deepEqual(fxLine({ ...usd, fx_rate: 0.79, fx_rate_date: "2026-12-03", fx_rate_last_known: true }, "2026-12-09"), { text: "1 USD = 0.79 CHF, last known rate from 3 Dec", lastKnown: true });
  assert.equal(fxLine({ ...usd, fx_rate: 0.8, fx_rate_date: "2026-12-07", fx_rate_last_known: false }, "2026-12-09").text, "1 USD = 0.8 CHF, 7 Dec");
  assert.equal(fxLine({ currency: "CHF", base_currency: "CHF", fx_rate: 1 }, "2026-12-09"), null);
  assert.equal(fxLine({ ...usd, fx_rate: null }, "2026-12-09"), null);
  assert.equal(fxLine({ ...usd }, "2026-12-09"), null);
});
