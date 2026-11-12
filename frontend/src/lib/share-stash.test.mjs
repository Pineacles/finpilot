import assert from "node:assert/strict";
import test from "node:test";

import { SHARE_MAX_AGE_MS, shareNotice, stashIsFresh } from "./share-stash.ts";

test("a shared file is described before anything reads it", () => {
  assert.equal(shareNotice("March.csv", 2048), "A file was shared to FinPilot: March.csv, 2 KB. Check it?");
  assert.equal(shareNotice("big.pdf", 3 * 1024 * 1024), "A file was shared to FinPilot: big.pdf, 3.0 MB. Check it?");
});

test("a parked file is fresh for an hour and not without a timestamp", () => {
  const now = 10_000_000_000;
  assert.equal(stashIsFresh(now - 1000, now), true);
  assert.equal(stashIsFresh(now - SHARE_MAX_AGE_MS, now), true);
  assert.equal(stashIsFresh(now - SHARE_MAX_AGE_MS - 1, now), false);
  assert.equal(stashIsFresh(0, now), false);
  assert.equal(stashIsFresh(Number.NaN, now), false);
});
