// What the Activity page asks the server for. Pure, so node --test can run activity-query.test.mjs.
// The page used to filter the latest 2000 rows in the browser; every control is now a request
// parameter, so a merchant, a search or an old month is complete.

import type { ActivityChip } from "./activity.ts";

export interface ListFilter {
  chip: ActivityChip;
  search: string;
  accountId: string | null;
  /** YYYY-MM. Wins over the period below. */
  month: string | null;
  categoryId: string | null;
  includeChildren: boolean;
  merchant: string | null;
  fromMonth: string | null;
  toMonth: string | null;
  spendingOnly: boolean;
}

export interface ListQuery {
  category_id?: string;
  include_children?: boolean;
  merchant?: string;
  spending_only?: boolean;
  account_id?: string;
  uncategorized?: boolean;
  transfers?: boolean;
  from_date?: string;
  to_date?: string;
  search?: string;
  status?: "pending";
  needs_review?: boolean;
}

/** First and last day of a YYYY-MM month. */
export function monthBounds(month: string): { from: string; to: string } {
  const [y, m] = month.split("-").map(Number);
  const last = new Date(Date.UTC(y, m, 0)).getUTCDate();
  return { from: `${month}-01`, to: `${month}-${String(last).padStart(2, "0")}` };
}

/** The request parameters for one filter state. Transfers are left out of a category's list and of
 *  "uncategorized", as the overview's figures do. */
export function listQuery(f: ListFilter): ListQuery {
  const q: ListQuery = {};
  if (f.accountId) q.account_id = f.accountId;
  if (f.merchant) q.merchant = f.merchant;
  if (f.spendingOnly) q.spending_only = true;
  if (f.categoryId) {
    q.category_id = f.categoryId;
    if (f.includeChildren) q.include_children = true;
    q.transfers = false;
  }
  if (f.month) {
    const b = monthBounds(f.month);
    q.from_date = b.from;
    q.to_date = b.to;
  } else {
    if (f.fromMonth) q.from_date = monthBounds(f.fromMonth).from;
    if (f.toMonth) q.to_date = monthBounds(f.toMonth).to;
  }
  if (f.chip === "pending") q.status = "pending";
  else if (f.chip === "review") q.needs_review = true;
  else if (f.chip === "transfers") q.transfers = true;
  else if (f.chip === "uncategorized") { q.uncategorized = true; q.transfers = false; }
  const search = f.search.trim();
  if (search) q.search = search;
  return q;
}

/** True when any control narrows the list (the page then says "nothing matches" instead of "nothing yet"). */
export function isFiltered(f: ListFilter): boolean {
  return f.chip !== "all" || f.search.trim() !== "" || !!f.accountId || !!f.month || !!f.categoryId || !!f.merchant;
}
