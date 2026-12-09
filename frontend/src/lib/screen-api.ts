// API calls of the Overview, Activity and Review screens (P6-03). They use the same request helper
// as api.ts, so errors, the login redirect and cookies behave the same.

import { apiRequest } from "@/lib/api";
import type {
  ActivityItem, MonthSummary, NetWorthSeries, ReviewQueue, ToneCategory, TransactionDetail,
} from "@/lib/types";

export interface ActivityParams {
  category_id?: string;
  /** With `category_id`: the category and everything below it. */
  include_children?: boolean;
  from_date?: string;
  to_date?: string;
  search?: string;
  status?: "pending" | "booked";
  kind?: "regular" | "transfer";
  needs_review?: boolean;
  merchant?: string;
  spending_only?: boolean;
  account_id?: string;
  uncategorized?: boolean;
  transfers?: boolean;
  limit?: number;
  offset?: number;
}

function qs(params: object): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== "") q.set(k, String(v));
  const s = q.toString();
  return s ? `?${s}` : "";
}

/** Chip counts, months with rows and one month's card figures, over every transaction. */
export interface ListFacets {
  pending: number;
  review: number;
  transfers: number;
  uncategorized: number;
  months: string[];
  month: string | null;
  spent: number;
  pending_spent: number;
  income: number;
  transfers_volume: number;
}

export const screenApi = {
  facets: (month: string | null) => apiRequest<ListFacets>(`/api/dashboard/transactions/facets${qs({ month: month ?? undefined })}`),
  /** `signal` cancels the request when a newer one replaces it (typing in the search box). */
  activity: (params: ActivityParams = {}, signal?: AbortSignal) => apiRequest<ActivityItem[]>(`/api/dashboard/transactions${qs(params)}`, { signal }),
  transaction: (id: string) => apiRequest<TransactionDetail>(`/api/dashboard/transactions/${encodeURIComponent(id)}`),
  similarCount: (id: string) => apiRequest<{ count: number }>(`/api/dashboard/transactions/${encodeURIComponent(id)}/similar-count`),
  toneCategories: () => apiRequest<ToneCategory[]>("/api/dashboard/categories"),
  monthSummary: () => apiRequest<MonthSummary>("/api/dashboard/month-summary"),
  netWorth: (days: number) => apiRequest<NetWorthSeries>(`/api/dashboard/stats/net-worth?days=${days}`),

  reviewQueue: () => apiRequest<ReviewQueue>("/api/review"),
  deleteTx: (id: string) =>
    apiRequest<{ status: string; id: string }>(`/api/dashboard/transactions/${encodeURIComponent(id)}`, { method: "DELETE" }),
  restore: (id: string, confirmDuplicate = false) =>
    apiRequest<{ id: string; status: string }>(`/api/review/transactions/${encodeURIComponent(id)}/restore`, {
      method: "POST", body: JSON.stringify({ confirm_duplicate: confirmDuplicate }),
    }),
  dismissFlag: (id: string) =>
    apiRequest<{ id: string }>(`/api/review/transactions/${encodeURIComponent(id)}/dismiss`, { method: "POST" }),
  moveToBooked: (id: string) =>
    apiRequest<{ id: string; booked_id: string }>(`/api/review/transactions/${encodeURIComponent(id)}/move-to-booked`, { method: "POST" }),
  swapMatch: (id: string) =>
    apiRequest<{ first: string; second: string }>(`/api/review/transactions/${encodeURIComponent(id)}/swap-match`, { method: "POST", body: JSON.stringify({}) }),
  acceptDifference: (batchId: string, reason: string, amount: number | null) =>
    apiRequest<{ id: string }>(`/api/review/batches/${encodeURIComponent(batchId)}/accept-difference`, {
      method: "POST", body: JSON.stringify({ reason, amount }),
    }),
  resolveCardStatement: (id: string) =>
    apiRequest<unknown>(`/api/cards/statements/${encodeURIComponent(id)}/resolve`, { method: "POST", body: JSON.stringify({}) }),
  reparseNotification: (id: string) =>
    apiRequest<{ id: string; status: string }>(`/api/review/notifications/${encodeURIComponent(id)}/reparse`, { method: "POST" }),
  dismissNotification: (id: string) =>
    apiRequest<{ id: string; status: string }>(`/api/review/notifications/${encodeURIComponent(id)}/dismiss`, { method: "POST" }),
  assignNotification: (id: string, accountId: string) =>
    apiRequest<{ id: string; status: string }>(`/api/review/notifications/${encodeURIComponent(id)}/assign`, {
      method: "POST", body: JSON.stringify({ account_id: accountId }),
    }),
};
