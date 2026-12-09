import assert from "node:assert/strict";
import test from "node:test";

import { CONFIRM_ABOVE, applyAllRule, futureLine } from "./apply-all.ts";

test("no others: nothing to apply; up to 20: on by default; above 20: confirm", () => {
  assert.equal(applyAllRule(0), "none");
  assert.equal(applyAllRule(1), "default-on");
  assert.equal(applyAllRule(CONFIRM_ABOVE), "default-on");
  assert.equal(applyAllRule(CONFIRM_ABOVE + 1), "confirm");
  assert.equal(applyAllRule(601), "confirm");
});

test("the confirm line names the merchant", () => {
  assert.equal(futureLine("Corner Shop"), "Future payments from Corner Shop will also get this category.");
});
