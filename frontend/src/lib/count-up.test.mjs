import assert from "node:assert/strict";
import test from "node:test";

import { COUNT_UP_SECONDS, easeOutCubic, shouldTween, tweenValue } from "./count-up.ts";
import { pickLayoutRaw } from "./layout-cache.ts";

test("a count-up lasts under a second and starts and ends exactly on its numbers", () => {
  assert.ok(COUNT_UP_SECONDS > 0.2 && COUNT_UP_SECONDS < 1);
  assert.equal(tweenValue(100, 250, 0), 100);
  assert.equal(tweenValue(100, 250, 1), 250);
  assert.equal(tweenValue(100, 250, 1.4), 250);
});

test("the tween eases out and moves one way, up or down", () => {
  assert.ok(easeOutCubic(0.5) > 0.5);
  let last = 100;
  for (let i = 1; i <= 10; i++) {
    const v = tweenValue(100, 250, i / 10);
    assert.ok(v >= last);
    last = v;
  }
  assert.ok(tweenValue(250, 100, 0.5) < 175);
  assert.equal(easeOutCubic(-3), 0);
});

test("reduced motion, a disabled count, no change or a non-number jump straight there", () => {
  const base = { enabled: true, from: 1, to: 2, reducedMotion: false };
  assert.equal(shouldTween(base), true);
  assert.equal(shouldTween({ ...base, reducedMotion: true }), false);
  assert.equal(shouldTween({ ...base, enabled: false }), false);
  assert.equal(shouldTween({ ...base, to: 1 }), false);
  assert.equal(shouldTween({ ...base, from: Number.NaN }), false);
  assert.equal(shouldTween({ ...base, to: Number.POSITIVE_INFINITY }), false);
});

test("the Overview layout: the server wins once it has answered, the cached copy before", () => {
  assert.equal(pickLayoutRaw(undefined, false, "[cached]"), "[cached]");
  assert.equal(pickLayoutRaw(undefined, false, null), undefined);
  assert.equal(pickLayoutRaw("[server]", true, "[cached]"), "[server]");
  // The server answered with no saved layout: the default shows, not a stale cached copy.
  assert.equal(pickLayoutRaw(undefined, true, "[cached]"), undefined);
});
