import test from "node:test";
import assert from "node:assert/strict";
import { cardGapNote } from "./card-gap.ts";

const fmt = (v) => v.toFixed(2);

test("a month with a gap gets the note, others get nothing", () => {
  const gaps = [{ month: "2026-11", amount: 62 }];
  assert.equal(cardGapNote(gaps, "2026-11", fmt), "CHF 62.00 of card spending not itemised yet");
  assert.equal(cardGapNote(gaps, "2026-10", fmt), null);
  assert.equal(cardGapNote([], "2026-11", fmt), null);
  assert.equal(cardGapNote(undefined, "2026-11", fmt), null);
  assert.equal(cardGapNote(gaps, null, fmt), null);
});
