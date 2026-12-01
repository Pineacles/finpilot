import assert from "node:assert/strict";
import test from "node:test";

import { bankRows, groupIban, patternFromRaw, rawLine } from "./bank.ts";

const base = {
  id: "t1", date: "2026-11-05", merchant: "Swisscom", external_ref: null, original_amount: null, original_currency: null,
  provenance: { source: "valiant_camt053", external_ref: null, import_batch: { connector: "valiant_camt053" } },
  bank: { description: "Kartenzahlung\nSWISSCHARGE AG ZUERICH", merchant_raw: "SWISSCHARGE AG", counterparty_name: null, counterparty_iban: null, booking_date: "2026-11-07", value_date: null, imported_at: "2026-12-01T10:00:00Z" },
};

test("iban in groups of four", () => {
  assert.equal(groupIban("CH9300762011623852957"), "CH93 0076 2011 6238 5295 7");
  assert.equal(groupIban("CH93 0076 2011 6238 5295 7"), "CH93 0076 2011 6238 5295 7");
});

test("only fields with a value show", () => {
  const labels = bankRows(base).map((r) => r.label);
  assert.deepEqual(labels, ["Merchant text", "Purchase date", "Booked", "Source"]);
  const src = bankRows(base).find((r) => r.label === "Source").value;
  assert.match(src, /^Valiant camt053 import of /);
});

test("foreign currency shows original amount, rate and reference", () => {
  const d = { ...base, original_amount: 12000, original_currency: "KRW", provenance: { ...base.provenance, fx_rate: 0.00061 }, external_ref: "ABC123", bank: { ...base.bank, counterparty_iban: "CH9300762011623852957", value_date: "2026-11-06" } };
  const rows = Object.fromEntries(bankRows(d).map((r) => [r.label, r.value]));
  assert.match(rows["Original amount"], /^KRW 12.000/);
  assert.equal(rows["Rate"], "0.00061");
  assert.equal(rows["Bank reference"], "ABC123");
  assert.equal(rows["Counterparty IBAN"], "CH93 0076 2011 6238 5295 7");
  assert.ok(rows["Value date"]);
});

test("no bank block gives no rows", () => {
  assert.deepEqual(bankRows({ ...base, bank: null }), []);
});

test("pattern from the raw text", () => {
  assert.equal(patternFromRaw(base.bank), "swisscharge ag");
  assert.equal(patternFromRaw({ merchant_raw: null, description: "Kartenzahlung 4567*12\nSUMUP *BAKERY 12345" }), "kartenzahlung");
  assert.equal(patternFromRaw(null), "");
});

test("raw line is shown only when it differs from the merchant", () => {
  assert.equal(rawLine({ merchant: "Swisscom", merchant_raw: "SWISSCOM (SCHWEIZ) AG" }), "SWISSCOM (SCHWEIZ) AG");
  assert.equal(rawLine({ merchant: "Migros", merchant_raw: "migros" }), "");
  assert.equal(rawLine({ merchant: "Coop", merchant_raw: null, description: "COOP-1234 BERN\nmore" }), "COOP-1234 BERN");
});
