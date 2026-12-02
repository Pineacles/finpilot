import test from "node:test";
import assert from "node:assert/strict";
import { EMPTY_LOAN_FORM, creditCheckSentence, formToInputs, parseNumber } from "./loan.ts";

test("parseNumber reads Swiss and plain numbers", () => {
  assert.equal(parseNumber("1'250,50"), 1250.5);
  assert.equal(parseNumber("1250.5"), 1250.5);
  assert.equal(parseNumber(""), null);
  assert.equal(parseNumber("abc"), null);
});

test("formToInputs needs a price and a term and a sane down payment", () => {
  assert.equal(formToInputs(EMPTY_LOAN_FORM), null);
  const ok = formToInputs({ ...EMPTY_LOAN_FORM, price: "60000", down: "10000", rate: "5" });
  assert.equal(ok.price, 60000);
  assert.equal(ok.current_car_monthly, null);
  assert.equal(formToInputs({ ...EMPTY_LOAN_FORM, price: "1000", down: "2000" }), null);
  assert.equal(formToInputs({ ...EMPTY_LOAN_FORM, price: "1000", term: "0" }), null);
  assert.equal(formToInputs({ ...EMPTY_LOAN_FORM, price: "1000", fuel: "-5" }), null);
});

test("creditCheckSentence says plainly whether it passes", () => {
  const fmt = (v) => String(v);
  assert.match(creditCheckSentence({ credit_check_passes: true, needed_capacity: 100, capacity_gap: 0, free_before: 300 }, fmt), /^Passes/);
  assert.match(creditCheckSentence({ credit_check_passes: false, needed_capacity: 100, capacity_gap: 40, free_before: 60 }, fmt), /^Does not pass.*40 short/);
});
