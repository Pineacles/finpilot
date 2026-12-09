import assert from "node:assert/strict";
import test from "node:test";
import { QueryClient } from "@tanstack/react-query";

import {
  ACTIVITY_KEY, TONE_KEY, categoryPatch, deleteHandlers, deletedStash, insertRow, patchRow, removeRows, restoreHandlers, saveHandlers, splitHandlers,
} from "./optimistic.ts";

const row = (id, date, o = {}) => ({
  id, date, merchant: "Migros", amount: -10, category_id: "c1", category_name: "Groceries", parent_category_name: null,
  notes: null, status: "booked", kind: "regular", needs_review: true, ...o,
});
const cats = [
  { id: "c1", name: "Groceries", parent_id: null },
  { id: "c2", name: "Cafe", parent_id: "c3" },
  { id: "c3", name: "Eating out", parent_id: null },
];

function setup(items = [row("a", "2026-12-03"), row("b", "2026-12-02"), row("c", "2026-12-01")]) {
  const qc = new QueryClient();
  qc.setQueryData(ACTIVITY_KEY, items);
  qc.setQueryData(TONE_KEY, cats);
  const calls = [];
  const notify = (title, description) => calls.push({ title, description });
  return { qc, calls, notify, list: () => qc.getQueryData(ACTIVITY_KEY) };
}

test("patchRow, removeRows and insertRow keep the list intact", () => {
  const items = [row("a", "2026-12-03"), row("b", "2026-12-01")];
  assert.equal(patchRow(items, "zzz", { notes: "x" }), items);
  assert.equal(patchRow(items, "a", { notes: "x" })[0].notes, "x");
  assert.equal(items[0].notes, null);
  assert.deepEqual(removeRows(items, new Set(["a"])).map((t) => t.id), ["b"]);
  assert.equal(removeRows(items, new Set(["q"])), items);
  const back = insertRow([row("b", "2026-12-01")], row("a", "2026-12-03"));
  assert.deepEqual(back.map((t) => t.id), ["a", "b"]);
  assert.deepEqual(insertRow(back, row("m", "2026-12-02")).map((t) => t.id), ["a", "m", "b"]);
  assert.equal(insertRow(back, row("a", "2026-12-03")), back);
});

test("categoryPatch names the category and its parent", () => {
  assert.deepEqual(categoryPatch(cats, "c2"), { category_id: "c2", category_name: "Cafe", parent_category_name: "Eating out" });
  assert.equal(categoryPatch(cats, "nope"), null);
  assert.equal(categoryPatch(undefined, "c1"), null);
});

test("save: the row changes before the server answers, then rolls back on failure", async () => {
  const { qc, calls, notify, list } = setup();
  const h = saveHandlers(qc, notify);
  const input = { id: "b", category_id: "c2", notes: "lunch" };
  const ctx = await h.onMutate(input);
  const b = list().find((t) => t.id === "b");
  assert.equal(b.category_name, "Cafe");
  assert.equal(b.parent_category_name, "Eating out");
  assert.equal(b.notes, "lunch");
  assert.equal(b.needs_review, false);
  assert.equal(list().find((t) => t.id === "a").category_name, "Groceries");

  h.onError(new Error("Server said no"), input, ctx);
  const rolled = list().find((t) => t.id === "b");
  assert.equal(rolled.category_id, "c1");
  assert.equal(rolled.notes, null);
  assert.equal(rolled.needs_review, true);
  assert.deepEqual(calls, [{ title: "The change was not saved", description: "Server said no" }]);
});

test("save: success settles without refetching the activity list", async () => {
  const { qc, notify } = setup();
  const h = saveHandlers(qc, notify);
  const input = { id: "a", category_id: "c2" };
  await h.onMutate(input);
  h.onSettled(undefined, null, input);
  assert.equal(qc.getQueryState(ACTIVITY_KEY).isInvalidated, false);
  // Apply-to-all touches rows we cannot name, so that one reconciles in the background.
  const all = { id: "a", category_id: "c2", apply_category_to_all: true };
  h.onSettled(undefined, null, all);
  assert.equal(qc.getQueryState(ACTIVITY_KEY).isInvalidated, true);
});

test("save: rolling back one write leaves a later write to another row alone", async () => {
  const { qc, notify, list } = setup();
  const h = saveHandlers(qc, notify);
  const first = { id: "a", notes: "one" };
  const ctx = await h.onMutate(first);
  await h.onMutate({ id: "b", notes: "two" });
  h.onError(new Error("x"), first, ctx);
  assert.equal(list().find((t) => t.id === "a").notes, null);
  assert.equal(list().find((t) => t.id === "b").notes, "two");
});

test("delete: the row leaves at once and comes back in place on failure", async () => {
  const { qc, calls, notify, list } = setup();
  const h = deleteHandlers(qc, notify);
  const ctx = await h.onMutate("b");
  assert.deepEqual(list().map((t) => t.id), ["a", "c"]);
  assert.ok(deletedStash.has("b"));
  h.onError(new Error("offline"), "b", ctx);
  assert.deepEqual(list().map((t) => t.id), ["a", "b", "c"]);
  assert.equal(deletedStash.has("b"), false);
  assert.equal(calls[0].title, "The transaction was not deleted");
});

test("bulk delete removes every id and restores them all on failure", async () => {
  const { qc, calls, notify, list } = setup();
  const h = deleteHandlers(qc, notify);
  const ctx = await h.onMutate(["a", "c"]);
  assert.deepEqual(list().map((t) => t.id), ["b"]);
  h.onError(new Error("x"), ["a", "c"], ctx);
  assert.deepEqual(list().map((t) => t.id), ["a", "b", "c"]);
  assert.equal(calls[0].title, "The transactions were not deleted");
});

test("restore: Undo puts the deleted row back from the stash, and a failure removes it again", async () => {
  const { qc, calls, notify, list } = setup();
  const del = deleteHandlers(qc, notify);
  await del.onMutate("b");
  const h = restoreHandlers(qc, notify);
  const ctx = await h.onMutate({ id: "b" });
  assert.deepEqual(list().map((t) => t.id), ["a", "b", "c"]);
  h.onError(new Error("duplicate"), { id: "b" }, ctx);
  assert.deepEqual(list().map((t) => t.id), ["a", "c"]);
  assert.equal(calls[0].title, "The transaction was not restored");
  deletedStash.clear();
});

test("restore of a row we no longer hold asks for the list instead", async () => {
  const { qc, notify } = setup();
  const h = restoreHandlers(qc, notify);
  const ctx = await h.onMutate({ id: "gone" });
  assert.equal(ctx.reinserted, false);
  h.onSettled(undefined, null, { id: "gone" }, ctx);
  assert.equal(qc.getQueryState(ACTIVITY_KEY).isInvalidated, true);
});

test("split: split_count follows the parts and rolls back", async () => {
  const { qc, calls, notify, list } = setup();
  const h = splitHandlers(qc, notify);
  const input = { id: "a", parts: [{ category_id: "c1", amount: 4 }, { category_id: "c2", amount: 6 }] };
  const ctx = await h.onMutate(input);
  assert.equal(list().find((t) => t.id === "a").split_count, 2);
  h.onError(new Error("bad sum"), input, ctx);
  assert.equal(list().find((t) => t.id === "a").split_count, undefined);
  assert.equal(calls[0].title, "The split was not saved");
});

// ---- Paged lists (the Activity page and a category's payments) ---------------------------------

const LIST_KEY = ["transactions", "list", "rows", { chip: "all" }];
const withPaged = () => {
  const ctx = setup();
  ctx.qc.setQueryData(LIST_KEY, { pages: [[row("a", "2026-12-03"), row("b", "2026-12-02")], [row("c", "2026-12-01")]], pageParams: [0, 100] });
  const ids = () => ctx.qc.getQueryData(LIST_KEY).pages.map((p) => p.map((t) => t.id));
  return { ...ctx, ids };
};

test("save patches a row on a later page and rolls it back", async () => {
  const { qc, calls, notify, ids } = withPaged();
  const h = saveHandlers(qc, notify);
  const input = { id: "c", category_id: "c2", notes: "late" };
  const ctx = await h.onMutate(input);
  const page2 = () => qc.getQueryData(LIST_KEY).pages[1][0];
  assert.equal(page2().category_name, "Cafe");
  assert.equal(page2().notes, "late");
  h.onError(new Error("no"), input, ctx);
  assert.equal(page2().category_name, "Groceries");
  assert.equal(page2().notes, null);
  assert.deepEqual(ids(), [["a", "b"], ["c"]]);
  assert.equal(calls.length, 1);
});

test("delete removes the row from every page and from the full list", async () => {
  const { qc, notify, ids, list } = withPaged();
  const h = deleteHandlers(qc, notify);
  await h.onMutate("b");
  assert.deepEqual(ids(), [["a"], ["c"]]);
  assert.deepEqual(list().map((t) => t.id), ["a", "c"]);
  assert.equal(deletedStash.get("b").id, "b");
  deletedStash.delete("b");
});

test("a row only in a paged list is found, stashed and removed", async () => {
  const { qc, notify, ids } = withPaged();
  qc.setQueryData(ACTIVITY_KEY, []);
  await deleteHandlers(qc, notify).onMutate("c");
  assert.deepEqual(ids(), [["a", "b"], []]);
  assert.equal(deletedStash.get("c").merchant, "Migros");
  deletedStash.delete("c");
});
