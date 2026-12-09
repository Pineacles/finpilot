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
