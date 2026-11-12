import assert from "node:assert/strict";
import test from "node:test";

import { actionsFor, describeReview, reviewCount, reviewSubtitle } from "./review.ts";

const item = (o) => ({ kind: "transaction", id: "1", reason: "x", account_id: null, occurred_at: null, difference: null, detail: {}, actions: [], ...o });

test("the suggested decision comes first and dismiss last", () => {
  const a = actionsFor(item({ actions: ["dismiss", "swap_match"] }));
  assert.deepEqual(a.map((x) => x.id), ["swap_match", "dismiss"]);
  assert.deepEqual(actionsFor(item({ actions: ["restore", "move_to_booked", "future_thing"] })).map((x) => x.id), ["restore", "move_to_booked"]);
});

test("tags and explanations per kind", () => {
  assert.equal(describeReview(item({ reason: "possible_duplicate", actions: ["dismiss"] })).tag, "Possible duplicate");
  assert.equal(describeReview(item({ reason: "ambiguous_match" })).tag, "Possible match");
  assert.equal(describeReview(item({ kind: "notification", actions: ["reparse", "dismiss"] })).tag, "Could not read");
  assert.equal(describeReview(item({ kind: "notification", actions: ["assign_account", "reparse", "dismiss"] })).tag, "Which account");
  const card = describeReview(item({ kind: "card_statement", difference: 4.16, detail: { amount_due: "491.12", items_total: "486.96" } }));
  assert.match(card.explanation, /4\.16/);
  assert.match(card.explanation, /491\.12/);
  assert.equal(describeReview(item({ kind: "something_new" })).tag, "Review");
});

test("deleted rows are listed but not counted", () => {
  assert.equal(reviewCount({ transaction: 2, notification: 1, deleted_transaction: 5 }), 3);
  assert.equal(reviewCount(undefined), 0);
  assert.equal(reviewSubtitle(0), "Nothing to review");
  assert.equal(reviewSubtitle(1), "1 item needs a decision");
  assert.equal(reviewSubtitle(4), "4 items need a decision");
});
