// Trips and the names check: types and calls (the endpoints live under /api/dashboard).

import { apiRequest } from "@/lib/api";

export interface TripCandidate {
  currency: string; country: string; start_date: string; end_date: string; count: number; total: number;
  suggested_name: string; transaction_ids: string[];
}
export interface TripPreviewRow {
  id: string; date: string; merchant: string; amount: number; currency: string;
  original_amount: number | null; original_currency: string | null; core: boolean;
}
export interface TripSummary {
  id: string; name: string; start_date: string; end_date: string; count_in_averages: boolean;
  count: number; total: number; days: number; per_day: number; top_categories: { name: string; total: number }[];
}
export interface TripDetail extends TripSummary {
  transactions: { id: string; date: string; merchant: string; amount: number; currency: string; original_amount: number | null; original_currency: string | null }[];
}

export type NameHow = "exact" | "loose" | "ai" | "rule" | "you" | "none";
export interface NameRow {
  key: string; examples: string[]; more_examples: number; merchant: string; category_id: string | null; category_name: string | null;
  how: NameHow; loose: boolean; set_by_you: number; count: number; total: number; money: number;
  first_date: string; last_date: string; checked: boolean;
}
export interface NamesResponse {
  progress: { rows: number; checked: number; loose: number; money_share_checked: number };
  total: number;
  rows: NameRow[];
}
export interface NameTransaction { id: string; date: string; raw: string; merchant: string; amount: number; currency: string; category_source: string | null }
export interface NameResult { updated: number; category_changed: number; skipped_user_set: number; merchant_id: string | null; pattern: string | null }
export type NamesShow = "unchecked" | "loose" | "uncategorised" | "all";

const post = <T>(path: string, body: unknown) => apiRequest<T>(path, { method: "POST", body: JSON.stringify(body) });
const base = "/api/dashboard";

export const tripsApi = {
  candidates: () => apiRequest<TripCandidate[]>(`${base}/trips/candidates`),
  preview: (start: string, end: string, currency: string) =>
    apiRequest<TripPreviewRow[]>(`${base}/trips/preview?start=${start}&end=${end}&currency=${encodeURIComponent(currency)}`),
  list: () => apiRequest<TripSummary[]>(`${base}/trips`),
  get: (id: string) => apiRequest<TripDetail>(`${base}/trips/${encodeURIComponent(id)}`),
  create: (b: { name: string; start_date: string; end_date: string; transaction_ids: string[]; count_in_averages?: boolean }) =>
    post<TripDetail>(`${base}/trips`, b),
  update: (id: string, b: { name?: string; start_date?: string; end_date?: string; count_in_averages?: boolean }) =>
    apiRequest<TripDetail>(`${base}/trips/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(b) }),
  change: (id: string, b: { add?: string[]; remove?: string[] }) =>
    post<TripDetail>(`${base}/trips/${encodeURIComponent(id)}/transactions`, { add: b.add ?? [], remove: b.remove ?? [] }),
  remove: (id: string) => apiRequest<{ released: number }>(`${base}/trips/${encodeURIComponent(id)}`, { method: "DELETE" }),
};

export const namesApi = {
  list: (p: { show: NamesShow; category_id?: string; search?: string; limit?: number; offset?: number }) => {
    const q = new URLSearchParams({ show: p.show, limit: String(p.limit ?? 100), offset: String(p.offset ?? 0) });
    if (p.category_id) q.set("category_id", p.category_id);
    if (p.search) q.set("search", p.search);
    return apiRequest<NamesResponse>(`${base}/names?${q}`);
  },
  transactions: (key: string) => apiRequest<NameTransaction[]>(`${base}/names/transactions?key=${encodeURIComponent(key)}`),
  rename: (b: { key?: string; transaction_ids?: string[]; merchant_name: string; overwrite_user_set?: boolean }) =>
    post<NameResult>(`${base}/names/rename`, b),
  category: (b: { key?: string; transaction_ids?: string[]; category_id: string; overwrite_user_set?: boolean }) =>
    post<NameResult>(`${base}/names/category`, b),
  merge: (b: { from_key: string; into_key: string; overwrite_user_set?: boolean }) => post<NameResult>(`${base}/names/merge`, b),
  check: (keys: string[], checked = true) => post<{ updated: number }>(`${base}/names/check`, { keys, checked }),
};
