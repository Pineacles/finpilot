import assert from "node:assert/strict";
import test from "node:test";

import { TONE_COUNT, accountTone, parseToneSlot, toneSlot, toneVar } from "./tone.ts";

test("index maps to the six data slots, then to muted", () => {
  assert.equal(TONE_COUNT, 6);
  assert.equal(toneSlot(0), "c1");
  assert.equal(toneSlot(5), "c6");
  assert.equal(toneSlot(6), "cm");
  assert.equal(toneSlot(-1), "cm");
  assert.equal(toneSlot(1.5), "cm");
});

test("toneVar gives a CSS variable", () => {
  assert.equal(toneVar(0), "var(--chart-1)");
  assert.equal(toneVar("c3"), "var(--chart-3)");
  assert.equal(toneVar("cm"), "var(--chart-muted)");
  assert.equal(toneVar(9), "var(--chart-muted)");
});

test("parseToneSlot accepts stored spellings and rejects the rest", () => {
  assert.equal(parseToneSlot("c2"), "c2");
  assert.equal(parseToneSlot("chart-4"), "c4");
  assert.equal(parseToneSlot(5), "c5");
  assert.equal(parseToneSlot("7"), "cm");
  assert.equal(parseToneSlot(null), "cm");
  assert.equal(parseToneSlot("red"), "cm");
});

test("account types have fixed colours", () => {
  assert.equal(accountTone("bank"), "c1");
  assert.equal(accountTone("savings"), "c3");
  assert.equal(accountTone("credit_card"), "c2");
  assert.equal(accountTone("depot"), "c4");
  assert.equal(accountTone("mystery"), "cm");
});

test("account kind colours: banks cobalt, cards red, depots orange, savings green", async () => {
  const { accountChipKind } = await import("./tone.ts");
  assert.equal(accountChipKind("bank"), "bank");
  assert.equal(accountChipKind("credit_card"), "card");
  assert.equal(accountChipKind("depot"), "invest");
  assert.equal(accountChipKind("brokerage"), "invest");
  assert.equal(accountChipKind("savings"), "worth");
  assert.equal(accountChipKind("something_new"), "bank");
});
