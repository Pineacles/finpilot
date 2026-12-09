import assert from "node:assert/strict";
import test from "node:test";

import { bucketFor, heightKey, parseHeights } from "./widget-heights.ts";

test("buckets follow the shell breakpoints", () => {
  assert.equal(bucketFor(390), "phone");
  assert.equal(bucketFor(767), "phone");
  assert.equal(bucketFor(768), "tablet");
  assert.equal(bucketFor(1024), "desktop");
  assert.equal(heightKey("net-worth", 8, "phone"), "net-worth:8:phone");
});

test("saved heights that are not sane numbers are dropped", () => {
  assert.deepEqual(parseHeights(null), {});
  assert.deepEqual(parseHeights("not json"), {});
  assert.deepEqual(parseHeights(JSON.stringify({ a: 250.4, b: 5, c: "x", d: 99999 })), { a: 250 });
});

test("a first visit holds an estimate for the data-dependent cards, a measured height wins", async () => {
  const { heldHeight, firstVisitHeight } = await import("./widget-heights.ts");
  assert.equal(firstVisitHeight("month-summary", "phone"), 420);
  assert.equal(firstVisitHeight("month-summary", "desktop"), undefined);
  assert.equal(heldHeight({}, "upcoming-payments", 4, "tablet"), 420);
  assert.equal(heldHeight({ "upcoming-payments:4:tablet": 333 }, "upcoming-payments", 4, "tablet"), 333);
  assert.equal(heldHeight({}, "accounts", 6, "phone"), undefined);
});
