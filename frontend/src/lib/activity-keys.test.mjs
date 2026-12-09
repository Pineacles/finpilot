import assert from "node:assert/strict";
import test from "node:test";

import { pickRow, firstVisible, activityShortcut, moveFocus } from "./activity-keys.ts";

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

// 300 rows of 64 px with a 12 px gap, the page scrolled so that row 127 is just under a 56 px header.
const ROW = 76;
const scrolled = (top127) => Array.from({ length: 300 }, (_, i) => ({ top: top127 + (i - 127) * ROW, bottom: top127 + (i - 127) * ROW + 64 }));

test("J after scrolling deep starts at the first row below the header, not at row 0", () => {
  const rects = scrolled(60);
  assert.equal(pickRow(rects, -1, "next", 56, 900), 127);
  assert.equal(pickRow(rects, -1, "prev", 56, 900), 127);
});

test("a focused row that was scrolled away from does not drag the page back to the top", () => {
  const rects = scrolled(60);
  assert.equal(pickRow(rects, 0, "next", 56, 900), 127); // row 0 is thousands of pixels up
  assert.equal(pickRow(rects, 0, "prev", 56, 900), 127);
});

test("a focused row on screen moves one step and stops at the ends", () => {
  const rects = scrolled(60);
  assert.equal(pickRow(rects, 130, "next", 56, 900), 131);
  assert.equal(pickRow(rects, 130, "prev", 56, 900), 129);
  const top = scrolled(127 * ROW + 60); // the page is at the very top: row 0 at y = 60
  assert.equal(pickRow(top, 0, "prev", 56, 900), 0);
});

test("a row half hidden under the header is skipped for the next fully visible one", () => {
  const rects = scrolled(20); // row 127 spans 20..84, under a 56 px header
  assert.equal(pickRow(rects, -1, "next", 56, 900), 128);
  assert.equal(pickRow([], -1, "next", 56, 900), -1);
});
