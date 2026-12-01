import assert from "node:assert/strict";
import test from "node:test";

import {
  deviceName, fileProblem, otherSessions, passwordProblem, payerAccounts, planningErrors, recoveryCodesText, previewTotals, reconciliationWord, reportFailure, reportTotals,
} from "./settings-logic.ts";

test("payday and plan are validated like the API", () => {
  assert.deepEqual(planningErrors("", ""), { payday: null, plan: null });
  assert.deepEqual(planningErrors("25", "3200.50"), { payday: null, plan: null });
  assert.deepEqual(planningErrors("25", "3200,5"), { payday: null, plan: null });
  assert.ok(planningErrors("0", "").payday);
  assert.ok(planningErrors("32", "").payday);
  assert.ok(planningErrors("2x", "").payday);
  assert.ok(planningErrors("", "-5").plan);
  assert.ok(planningErrors("", "abc").plan);
  assert.ok(planningErrors("", "0").plan);
});

test("only bank-like accounts can pay a card", () => {
  const a = (id, type) => ({ id, type, name: id, currency: "CHF", settlement_account_id: null });
  const list = [a("bank", "checking"), a("sav", "savings"), a("visa", "credit_card"), a("depot", "brokerage")];
  assert.deepEqual(payerAccounts(list).map((x) => x.id), ["bank", "sav"]);
});

test("files are checked before any upload", () => {
  assert.equal(fileProblem("statement.CSV", 100), null);
  assert.equal(fileProblem("a.xml", 100), null);
  assert.ok(fileProblem("photo.png", 100));
  assert.ok(fileProblem("a.csv", 0));
  assert.ok(fileProblem("a.pdf", 21 * 1024 * 1024));
});

const stmt = (o) => ({
  part_index: 0, status: "committed", rows_total: 10, rows_inserted: 6, rows_merged: 1, rows_duplicate: 3, rows_failed: 0,
  reconciliation: "balanced", needs_review: false, review_reasons: [], warnings: [], error: null, ...o,
});

test("report totals add up across statements", () => {
  const t = reportTotals({ statements: [stmt({}), stmt({ rows_inserted: 2, needs_review: true, review_reasons: ["a", "b"] }), stmt({ needs_review: true })] });
  assert.deepEqual(t, { added: 14, merged: 3, duplicates: 9, review: 3, failed: 0, read: 30 });
});

test("a report where every statement failed is a failure", () => {
  assert.equal(reportFailure({ statements: [stmt({ status: "failed", error: "bad file" })] }), "bad file");
  assert.equal(reportFailure({ statements: [stmt({ status: "failed" }), stmt({})] }), null);
  assert.equal(reportFailure({ statements: [] }), null);
});

test("preview totals skip refused statements", () => {
  const p = (o) => ({ ok: true, would_add: 5, would_merge_into_pending: 1, would_skip_duplicate: 2, would_flag_for_review: 1, rows_total: 9, ...o });
  const t = previewTotals({ statements: [p({}), p({ ok: false, error: "no" })] });
  assert.deepEqual([t.add, t.merge, t.skip, t.review, t.read, t.refused.length], [5, 1, 2, 1, 9, 1]);
});

test("balance check words", () => {
  assert.equal(reconciliationWord("balanced").label, "Balanced");
  assert.equal(reconciliationWord("mismatch").status, "over");
  assert.equal(reconciliationWord("gap").status, "close");
  assert.equal(reconciliationWord("not_applicable"), null);
});

test("devices get a readable name", () => {
  assert.equal(deviceName("Mozilla/5.0 (Linux; Android 14) AppleWebKit Chrome/120 Mobile Safari/537"), "Chrome on Android");
  assert.equal(deviceName("Mozilla/5.0 (X11; Linux x86_64; rv:120.0) Gecko/20100101 Firefox/120.0"), "Firefox on Linux");
  assert.equal(deviceName("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit Version/17 Safari/605"), "Safari on macOS");
  assert.equal(deviceName(null), "Unknown device");
});

test("other sessions leave the current one out", () => {
  assert.equal(otherSessions([{ current: true }, { current: false }, { current: false }]).length, 2);
});

test("the new password is checked like the API checks it", () => {
  const ok = { email: "me@example.com", current: "old-password-1", next: "a-new-passphrase-2", confirm: "a-new-passphrase-2" };
  assert.equal(passwordProblem(ok), null);
  assert.match(passwordProblem({ ...ok, next: "short", confirm: "short" }), /at least 12/);
  assert.match(passwordProblem({ ...ok, next: "a".repeat(1025), confirm: "a".repeat(1025) }), /at most 1024/);
  assert.match(passwordProblem({ ...ok, next: "aabbaabbaabb", confirm: "aabbaabbaabb" }), /different characters/);
  assert.match(passwordProblem({ ...ok, next: "ME@example.com", confirm: "ME@example.com" }), /e-mail/);
  assert.match(passwordProblem({ ...ok, next: ok.current, confirm: ok.current }), /differ/);
  assert.match(passwordProblem({ ...ok, confirm: "a-new-passphrase-3" }), /do not match/);
});

test("recovery codes file has a header and one code per line", () => {
  const text = recoveryCodesText(["AAAA-BBBB", "CCCC-DDDD"], new Date("2026-11-12T10:00:00Z"));
  const lines = text.split("\n");
  assert.equal(lines[0], "Finpilot recovery codes (2026-11-12)");
  assert.ok(lines.includes("AAAA-BBBB") && lines.includes("CCCC-DDDD"));
  assert.ok(text.endsWith("\n"));
});

import { batchTotals, failedOutcome, fileOutcome, importOrder } from "./settings-logic.ts";

test("files are imported oldest first by their dated names", () => {
  const names = ["vismyac_20260513_x.pdf", "vismyac_20250514_x.pdf", "vismyac_20260114_x.pdf"].map((name) => ({ name }));
  assert.deepEqual(importOrder(names).map((f) => f.name), ["vismyac_20250514_x.pdf", "vismyac_20260114_x.pdf", "vismyac_20260513_x.pdf"]);
});

test("a file outcome says imported, already imported or failed", () => {
  const report = (o, statements) => ({ duplicate_file: false, filename: "a.pdf", connector: "viseca_pdf", statements, ...o });
  const ok = fileOutcome("a.pdf", report({}, [stmt({ period_start: "2026-04-15", period_end: "2026-05-14" })]));
  assert.equal(ok.state, "imported");
  assert.deepEqual([ok.lines, ok.added, ok.skipped, ok.period, ok.reconciliation], [10, 7, 3, { start: "2026-04-15", end: "2026-05-14" }, "balanced"]);
  assert.equal(fileOutcome("a.pdf", report({ duplicate_file: true }, [stmt({})])).state, "already");
  const bad = fileOutcome("a.pdf", report({}, [stmt({ status: "failed", error: "The bill does not add up" })]));
  assert.deepEqual([bad.state, bad.error], ["failed", "The bill does not add up"]);
});

test("batch totals count each state once and add the new lines", () => {
  const ok = fileOutcome("a", { duplicate_file: false, filename: "a", connector: "x", statements: [stmt({ needs_review: true })] });
  const again = fileOutcome("b", { duplicate_file: true, filename: "b", connector: "x", statements: [stmt({})] });
  const t = batchTotals([ok, again, failedOutcome("c", "broken")]);
  assert.deepEqual(t, { files: 3, imported: 1, already: 1, failed: 1, added: 14, review: 1 });
});
