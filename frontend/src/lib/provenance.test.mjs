import assert from "node:assert/strict";
import test from "node:test";

import { categoryRuleNote, provenanceSteps, sourceName } from "./provenance.ts";

const detail = (o = {}, p = {}) => ({
  id: "t1", date: "2026-11-12", status: "pending", amount: -64.35, amount_estimated: false, category_id: "c1",
  original_amount: null, original_currency: null,
  provenance: { source: "viseca_push", source_refs: {}, external_ref: null, category_source: "rule", notes_source: null, amount_estimated: false, import_batch: null, notifications: [], merge_history: [], card_statement_id: null, transfer_peer_id: null, review_reason: null, ...p },
  ...o,
});

test("source names are readable", () => {
  assert.equal(sourceName("viseca_push"), "Viseca push");
  assert.equal(sourceName(""), "unknown");
  assert.equal(sourceName(null), "unknown");
});

test("a pending notification row lists the mail, the pending state and the category", () => {
  const steps = provenanceSteps(detail({}, { notifications: [{ id: "n1", source: "viseca_push", received_at: "2026-11-12T11:43:00Z", status: "pending_created" }] }));
  assert.deepEqual(steps.map((s) => s.title), ["Notification from Viseca push", "Pending", "Category"]);
  assert.match(steps[0].text, /12\.11\. 12:43/);
  assert.match(steps[1].text, /November/);
});

test("a manual row says so, a statement row names the file", () => {
  assert.equal(provenanceSteps(detail({ status: "booked", category_id: null }, { source: "manual", category_source: null }))[0].title, "Added by hand");
  const s = provenanceSteps(detail({ status: "booked" }, { import_batch: { id: "b", file_name: "nov.csv", connector: "valiant_csv", period_start: "2026-11-01", period_end: "2026-11-30", reconciliation: "balanced" } }));
  assert.equal(s[0].title, "Statement nov.csv");
});

test("estimates and transfers are called out", () => {
  const titles = provenanceSteps(detail({ amount_estimated: true }, { transfer_peer_id: "x" })).map((s) => s.title);
  assert.ok(titles.includes("Estimated amount"));
  assert.ok(titles.includes("Transfer"));
});

test("rule note", () => {
  assert.equal(categoryRuleNote("rule", "Migros", "Groceries"), "Rule: Migros is always Groceries.");
  assert.equal(categoryRuleNote("user", "Migros", "Groceries"), "You chose this category.");
  assert.equal(categoryRuleNote("rule", "Migros", null), null);
});
