import assert from "node:assert/strict";
import test from "node:test";

import { accountKind, cycleSpent, listBalance, reconcileReason, reconcileWord } from "./accounts.ts";

const fmt = (v) => v.toFixed(2);

test("reconcile words carry the amount of a gap", () => {
  assert.deepEqual(reconcileWord("balanced", null, fmt), { tone: "ok", label: "Balanced" });
  assert.deepEqual(reconcileWord("gap", -12.4, fmt), { tone: "warn", label: "Gap 12.40" });
  assert.deepEqual(reconcileWord("mismatch", 4.16, fmt), { tone: "bad", label: "Mismatch 4.16" });
  assert.deepEqual(reconcileWord("unverified", null, fmt), { tone: "neutral", label: "Unverified" });
  assert.equal(reconcileWord("gap", null, fmt).label, "Gap");
});

test("reconcile reasons say why", () => {
  assert.match(reconcileReason("balanced", "statement", null, false, null), /matches/);
  assert.match(reconcileReason("unverified", "card_bill", null, false, null), /No bill total/);
  assert.match(reconcileReason("gap", "statement", 5, false, null), /missing/);
  assert.match(reconcileReason("mismatch", "card_bill", -5, false, null), /more than the bill/);
  assert.equal(reconcileReason("gap", "statement", 5, true, "fee"), "Accepted: fee");
});

test("account kinds and list balances", () => {
  assert.equal(accountKind("credit_card"), "Credit card");
  assert.equal(accountKind("something_new"), "Something new");
  assert.equal(listBalance({ id: "c", type: "credit_card", balance: 0, owed: 12.5 }), -12.5);
  assert.equal(listBalance({ id: "b", type: "bank", balance: 99, owed: null }), 99);
});

test("card cycle counts purchases after the last bill, with the pending part", () => {
  const tx = [
    { account_id: "c", date: "2026-10-20", amount: -50, status: "booked" },
    { account_id: "c", date: "2026-11-02", amount: -100, status: "booked" },
    { account_id: "c", date: "2026-11-10", amount: -20, status: "pending" },
    { account_id: "c", date: "2026-11-11", amount: 30, status: "booked" },
    { account_id: "c", date: "2026-11-11", amount: -500, status: "booked", kind: "settlement" },
    { account_id: "x", date: "2026-11-11", amount: -9, status: "booked" },
  ];
  assert.deepEqual(cycleSpent(tx, "c", "2026-10-31"), { total: 120, pending: 20 });
  assert.deepEqual(cycleSpent(tx, "c", null), { total: 170, pending: 20 });
});
