import assert from "node:assert/strict";
import test from "node:test";

import { firstVisible, activityShortcut, moveFocus } from "./activity-keys.ts";

const k = (key, o = {}) => activityShortcut({ key, typing: false, overlayOpen: false, ...o });

test("J, K, C and slash map to their actions, in either case", () => {
  assert.equal(k("j"), "next");
  assert.equal(k("K"), "prev");
  assert.equal(k("c"), "category");
  assert.equal(k("/"), "search");
  assert.equal(k("x"), "select");
  assert.equal(k("q"), null);
});

test("shortcuts stay out of the way of typing, modifiers and open sheets", () => {
  assert.equal(k("j", { typing: true }), null);
  assert.equal(k("c", { metaKey: true }), null);
  assert.equal(k("c", { ctrlKey: true }), null);
  assert.equal(k("/", { overlayOpen: true }), null);
});

test("focus moves one row, starts at an end and stops at the ends", () => {
  assert.equal(moveFocus(-1, 5, "next"), 0);
  assert.equal(moveFocus(-1, 5, "prev"), 4);
  assert.equal(moveFocus(2, 5, "next"), 3);
  assert.equal(moveFocus(4, 5, "next"), 4);
  assert.equal(moveFocus(0, 5, "prev"), 0);
  assert.equal(moveFocus(0, 0, "next"), -1);
});

test("firstVisible finds the first row on screen below the header", () => {
  const rows = [0, 1, 2, 3, 4].map((i) => ({ top: i * 60 - 200, bottom: i * 60 - 140 }));
  assert.equal(firstVisible(rows, 64, 800), 4); // rows 0..3 end above the header
  assert.equal(firstVisible([], 64, 800), -1);
  assert.equal(firstVisible([{ top: 900, bottom: 960 }], 64, 800), -1);
});
