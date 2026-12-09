import assert from "node:assert/strict";
import test from "node:test";

import { isFiltered, listQuery, monthBounds } from "./activity-query.ts";

const none = { chip: "all", search: "", accountId: null, month: null, categoryId: null, includeChildren: false, merchant: null, fromMonth: null, toMonth: null, spendingOnly: false };

test("monthBounds knows month lengths and leap years", () => {
  assert.deepEqual(monthBounds("2026-02"), { from: "2026-02-01", to: "2026-02-28" });
  assert.deepEqual(monthBounds("2028-02"), { from: "2028-02-01", to: "2028-02-29" });
  assert.deepEqual(monthBounds("2026-12"), { from: "2026-12-01", to: "2026-12-31" });
});

test("no filter asks for nothing extra", () => {
  assert.deepEqual(listQuery(none), {});
  assert.equal(isFiltered(none), false);
});

test("each chip maps to its own parameter", () => {
  assert.deepEqual(listQuery({ ...none, chip: "pending" }), { status: "pending" });
  assert.deepEqual(listQuery({ ...none, chip: "review" }), { needs_review: true });
  assert.deepEqual(listQuery({ ...none, chip: "transfers" }), { transfers: true });
  assert.deepEqual(listQuery({ ...none, chip: "uncategorized" }), { uncategorized: true, transfers: false });
});

test("a month wins over the period, a period gives both bounds", () => {
  assert.deepEqual(listQuery({ ...none, month: "2026-06", fromMonth: "2026-01", toMonth: "2026-12" }), { from_date: "2026-06-01", to_date: "2026-06-30" });
  assert.deepEqual(listQuery({ ...none, fromMonth: "2026-01", toMonth: "2026-03" }), { from_date: "2026-01-01", to_date: "2026-03-31" });
});

test("a category with children leaves transfers out; merchant, account, search and spending pass through", () => {
  assert.deepEqual(
    listQuery({ ...none, categoryId: "c1", includeChildren: true, merchant: "Corner shop", accountId: "a1", search: "  tea ", spendingOnly: true }),
    { account_id: "a1", merchant: "Corner shop", spending_only: true, category_id: "c1", include_children: true, transfers: false, search: "tea" },
  );
  assert.equal(isFiltered({ ...none, merchant: "x" }), true);
  assert.equal(isFiltered({ ...none, search: "  " }), false);
});
