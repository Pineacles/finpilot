import assert from "node:assert/strict";
import test from "node:test";

import {
  amount,
  amountInt,
  dayDiff,
  dayHeader,
  dayMonth,
  formatCurrency,
  formatPct,
  fullDate,
  listDate,
  longDay,
  moneyParts,
  pct,
  pctPoints,
  prose,
  signed,
  time,
  zurichDay,
} from "./format.ts";

const NOW = new Date("2026-11-12T10:00:00Z"); // Thursday 12 November, 11:00 in Zurich
const MINUS = "−";

test("amount groups with the de-CH separator and uses U+2212 for negatives", () => {
  assert.match(amount(1234.5), /^1.234\.50$/);
  assert.notEqual(amount(1234.5)[1], ",");
  assert.equal(amount(-64.35), `${MINUS}64.35`);
  assert.equal(amount(0), "0.00");
  assert.ok(!amount(-5).includes("-"));
});

test("a value that rounds to zero never shows a minus", () => {
  assert.equal(amount(-0.001), "0.00");
  assert.equal(signed(-0.001), "0.00");
  assert.equal(amountInt(-0.4), "0");
});

test("signed shows a plus only for money in", () => {
  assert.equal(signed(45), "+45.00");
  assert.equal(signed(-45), `${MINUS}45.00`);
  assert.equal(signed(0), "0.00");
});

test("amountInt has no decimals", () => {
  assert.match(amountInt(75000), /^75.000$/);
  assert.equal(amountInt(-1200), `${MINUS}1${amountInt(1200)[1]}200`);
});

test("pct takes a fraction and signs it", () => {
  assert.equal(pct(0.0147), "+1.47%");
  assert.equal(pct(-0.02), `${MINUS}2.00%`);
  assert.equal(pct(0), "0.00%");
  assert.equal(pctPoints(1.47), "+1.47%");
  assert.equal(formatPct(-3), `${MINUS}3.00%`);
});

test("prose joins CHF and the number with a non-breaking space", () => {
  assert.equal(prose(12.5), "CHF 12.50");
  assert.equal(prose(-12.5), `CHF ${MINUS}12.50`);
  assert.equal(prose(1, "EUR"), "EUR 1.00");
});

test("formatCurrency keeps the typographic minus", () => {
  assert.ok(formatCurrency(-3).includes(MINUS));
  assert.ok(formatCurrency(3).startsWith("CHF"));
});

test("moneyParts separates sign, digits and currency", () => {
  assert.deepEqual(moneyParts(-64.35), { sign: MINUS, digits: "64.35", currency: "CHF" });
  assert.deepEqual(moneyParts(45, { showPlus: true, currency: false }), { sign: "+", digits: "45.00", currency: null });
  assert.deepEqual(moneyParts(45), { sign: "", digits: "45.00", currency: "CHF" });
  assert.equal(moneyParts(-0.001).sign, "");
  assert.equal(moneyParts(1, { currency: "EUR" }).currency, "EUR");
});

test("dates use Europe/Zurich", () => {
  assert.equal(dayMonth("2026-11-12"), "12.11.");
  assert.equal(fullDate("2026-11-12"), "12.11.2026");
  assert.equal(longDay("2026-11-12"), "Thursday, 12 November");
  // 23:30 UTC on 11 November is already 12 November in Zurich (UTC+1).
  assert.equal(zurichDay("2026-11-11T23:30:00Z"), "2026-11-12");
  assert.equal(dayMonth(new Date("2026-11-11T23:30:00Z")), "12.11.");
});

test("time is 24 hour in Zurich", () => {
  assert.equal(time("2026-11-12T11:41:00Z"), "12:41");
  assert.equal(time("2026-07-01T13:05:00Z"), "15:05"); // summer time, UTC+2
  assert.equal(time("2026-11-12T23:05:00Z"), "00:05");
});

test("a bare date is a calendar day, not an instant", () => {
  assert.equal(zurichDay("2026-03-29"), "2026-03-29");
  assert.equal(dayDiff("2026-11-10", "2026-11-12"), 2);
});

test("dayDiff counts calendar days across a DST change", () => {
  assert.equal(dayDiff("2026-03-28", "2026-03-30"), 2);
  assert.equal(dayDiff("2026-10-24", "2026-10-26"), 2);
  assert.equal(dayDiff("2026-11-12", "2026-11-10"), -2);
});

test("listDate: Today, Yesterday, then day.month, then the year when it is not this one", () => {
  assert.equal(listDate("2026-11-12", NOW), "Today");
  assert.equal(listDate("2026-11-11", NOW), "Yesterday");
  assert.equal(listDate("2026-11-10", NOW), "10.11.");
  assert.equal(listDate("2025-11-10", NOW), "10.11.2025");
  assert.equal(listDate("2026-01-02T08:00:00Z", NOW), "02.01.");
});

test("dayHeader: relative first, then the long day", () => {
  assert.equal(dayHeader("2026-11-12", NOW), "Today");
  assert.equal(dayHeader("2026-11-11T08:00:00Z", NOW), "Yesterday");
  assert.equal(dayHeader("2026-11-10", NOW), "Tuesday, 10 November");
  assert.equal(dayHeader("2025-11-10", NOW), "Monday, 10 November 2025");
});

test("Today and Yesterday follow the Zurich day, not UTC", () => {
  const justAfterMidnightZurich = new Date("2026-11-11T23:10:00Z"); // 00:10 on 12 November in Zurich
  assert.equal(listDate("2026-11-12", justAfterMidnightZurich), "Today");
  assert.equal(listDate("2026-11-11", justAfterMidnightZurich), "Yesterday");
});
