import assert from "node:assert/strict";
import test from "node:test";

import { canSave, dueState, formatIban, formatReference, openTotals, referenceLabel, scanFileProblem, sortBills } from "./qr-bills.ts";

const bill = (over = {}) => ({ id: "x", creditor_name: "A", creditor_address: null, iban: "CH00", amount: 10, currency: "CHF", reference_type: "NON", reference: null, message: null, due_date: null, status: "open", paid_on: null, ...over });

test("IBAN and references are grouped the way they are printed", () => {
  assert.equal(formatIban("CH5800000000000000000"), "CH58 0000 0000 0000 0000 0");
  assert.equal(formatReference("QRR", "210000000003139471430009017"), "21 00000 00003 13947 14300 09017");
  assert.equal(formatReference("SCOR", "RF18539007547034"), "RF18 5390 0754 7034");
  assert.equal(formatReference("QRR", "123"), "123");
  assert.equal(referenceLabel("QRR"), "QR reference");
  assert.equal(referenceLabel("NON"), "No reference");
});

test("only a valid bill that is not saved yet can be saved", () => {
  assert.equal(canSave({ valid: true, already_saved_as: null }), true);
  assert.equal(canSave({ valid: true, already_saved_as: "id" }), false);
  assert.equal(canSave({ valid: false, already_saved_as: null }), false);
});

test("due states", () => {
  assert.equal(dueState(null, "2026-12-09"), "none");
  assert.equal(dueState("2026-12-08", "2026-12-09"), "overdue");
  assert.equal(dueState("2026-12-09", "2026-12-09"), "soon");
  assert.equal(dueState("2026-12-16", "2026-12-09"), "soon");
  assert.equal(dueState("2026-12-17", "2026-12-09"), "later");
});

test("open bills come first, soonest due first, undated last", () => {
  const list = sortBills([
    bill({ id: "paid", status: "paid", paid_on: "2026-12-01" }), bill({ id: "none" }),
    bill({ id: "late", due_date: "2026-12-20" }), bill({ id: "soon", due_date: "2026-12-10" }),
  ]);
  assert.deepEqual(list.map((b) => b.id), ["soon", "late", "none", "paid"]);
});

test("totals add open bills with an amount per currency", () => {
  const t = openTotals([bill({ amount: 10.1 }), bill({ amount: 20.2 }), bill({ currency: "EUR", amount: 5 }), bill({ amount: null }), bill({ status: "paid", amount: 99 })]);
  assert.deepEqual(t, [{ currency: "CHF", total: 30.3 }, { currency: "EUR", total: 5 }]);
});

test("file checks", () => {
  assert.equal(scanFileProblem({ size: 100, type: "image/png", name: "a.png" }), null);
  assert.equal(scanFileProblem({ size: 100, type: "", name: "bill.PDF" }), null);
  assert.match(scanFileProblem({ size: 9 * 1024 * 1024, type: "image/png", name: "a.png" }), /8 MB/);
  assert.match(scanFileProblem({ size: 10, type: "text/plain", name: "a.txt" }), /image/);
});
