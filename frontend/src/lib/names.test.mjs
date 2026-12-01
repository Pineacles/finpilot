import assert from "node:assert/strict";
import test from "node:test";

import { howLabel, nameKeyAction, progressLine, spanLabel } from "./names.ts";

test("progress line", () => {
  assert.equal(progressLine({ rows: 340, checked: 180, money_share_checked: 0.924 }), "180 of 340 names checked, covering 92 % of the money");
});

test("how labels", () => {
  assert.equal(howLabel("loose"), "Loose guess");
  assert.equal(howLabel("you"), "You chose");
});

test("keyboard actions ignore typing and modifiers", () => {
  assert.equal(nameKeyAction({ key: "j" }), "next");
  assert.equal(nameKeyAction({ key: "k" }), "prev");
  assert.equal(nameKeyAction({ key: "e" }), "rename");
  assert.equal(nameKeyAction({ key: "c" }), "category");
  assert.equal(nameKeyAction({ key: "m" }), "merge");
  assert.equal(nameKeyAction({ key: "Enter" }), "check");
  assert.equal(nameKeyAction({ key: "e", target: { tagName: "INPUT" } }), null);
  assert.equal(nameKeyAction({ key: "c", metaKey: true }), null);
  assert.equal(nameKeyAction({ key: "x" }), null);
});

test("span label", () => {
  assert.equal(spanLabel("2026-10-03", "2026-10-03"), "2026-10-03");
  assert.equal(spanLabel("2026-10-03", "2026-10-17"), "2026-10-03 to 2026-10-17");
});

import { addDays } from "./trips.ts";

test("addDays moves whole days across months", () => {
  assert.equal(addDays("2026-05-01", -3), "2026-04-28");
  assert.equal(addDays("2026-12-30", 3), "2027-01-02");
});
