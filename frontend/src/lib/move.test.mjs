import assert from "node:assert/strict";
import test from "node:test";

import { destinations, movableAccounts, moveProblems, newIdempotencyKey, parseAmount } from "./move.ts";

const a = (id, type, currency = "CHF") => ({ id, name: id, type, currency, balance: 0 });
const list = [a("main", "bank"), a("save", "bank"), a("wallet", "cash"), a("visa", "credit_card"), a("depot", "brokerage"), a("euro", "bank", "EUR")];

test("only bank and cash accounts can move money", () => {
  assert.deepEqual(movableAccounts(list).map((x) => x.id), ["main", "save", "wallet", "euro"]);
});

test("destinations share the currency and exclude the source", () => {
  assert.deepEqual(destinations(list, "main").map((x) => x.id), ["save", "wallet"]);
  assert.deepEqual(destinations(list, "euro"), []);
  assert.deepEqual(destinations(list, "nope"), []);
});

test("amounts are parsed like people type them", () => {
  assert.equal(parseAmount("150"), 150);
  assert.equal(parseAmount("150.5"), 150.5);
  assert.equal(parseAmount("1'250,50"), 1250.5);
  assert.equal(parseAmount(" 12 "), 12);
  for (const bad of ["", "0", "0.00", "-5", "1.234", "abc", "1e5", "5.", ".5"]) assert.equal(parseAmount(bad), null, bad);
});

test("the form is checked field by field", () => {
  const ok = { from: "main", to: "save", amount: "10", date: "2026-11-12", notes: "" };
  assert.deepEqual(moveProblems(ok, list), {});
  assert.ok(moveProblems({ ...ok, from: "" }, list).from);
  assert.ok(moveProblems({ ...ok, to: "" }, list).to);
  assert.match(moveProblems({ ...ok, to: "main" }, list).to, /different/);
  assert.match(moveProblems({ ...ok, to: "euro" }, list).to, /currency/);
  assert.ok(moveProblems({ ...ok, amount: "0" }, list).amount);
  assert.ok(moveProblems({ ...ok, date: "" }, list).date);
  assert.ok(moveProblems({ ...ok, notes: "x".repeat(1001) }, list).notes);
});

test("idempotency keys are printable, short and distinct", () => {
  const k1 = newIdempotencyKey();
  const k2 = newIdempotencyKey();
  assert.notEqual(k1, k2);
  assert.match(k1, /^[\x21-\x7e]{1,128}$/);
});
