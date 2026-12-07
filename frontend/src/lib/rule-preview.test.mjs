import assert from "node:assert/strict";
import test from "node:test";

import { broadWarning, describePattern } from "./rule-preview.ts";

const base = {
  pattern: "swisslos", allowed: true, problems: [], matched: 6, uncategorized: 2, auto_categorized: 1,
  hand_set: 2, receiver_count: 1, receivers: ["Swisslos"],
};

test("a pattern line says who set the categories and that hand-set ones stay", () => {
  assert.equal(describePattern(base), "6 transactions, 2 uncategorized, 1 automatic, 2 set by you (never changed)");
  assert.equal(describePattern({ ...base, matched: 1 }).startsWith("1 transaction,"), true);
});

test("a refused pattern shows the reason; a pattern with no matches says it is for new imports", () => {
  assert.equal(describePattern({ ...base, allowed: false, problems: ["'twint' is a payment channel"] }), "'twint' is a payment channel");
  assert.match(describePattern({ ...base, matched: 0 }), /new imports/);
});

test("several receivers raise a warning that names them", () => {
  assert.equal(broadWarning(base), null);
  const w = broadWarning({ ...base, receiver_count: 5, receivers: ["A", "B", "C"] });
  assert.match(w, /5 different receivers \(A, B, C, \.\.\.\)/);
  assert.equal(broadWarning({ ...base, allowed: false, receiver_count: 5 }), null);
});
