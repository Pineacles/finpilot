"use client";

// Queries and mutations of the Overview, Activity and Review screens. Query keys start with the
// same prefixes the older hooks invalidate (["transactions"], ["categories"], ["overview"]), so a
// change made anywhere refreshes these screens too.

import { useMemo } from "react";
import { keepPreviousData, queryOptions, useInfiniteQuery, useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { api, screensApi } from "@/lib/api";
import { screenApi } from "@/lib/screen-api";
import type { ListQuery } from "@/lib/activity-query";
import { queryKeys } from "@/hooks/queries";
import { toast } from "@/components/ui/toast";
import { ACTIVITY_KEY, TONE_KEY, cancelLists, categoryPatch, deleteHandlers, mapRows, errorMessage, invalidateAggregates, restoreHandlers, saveHandlers, splitHandlers, type Notify } from "@/lib/optimistic";
import type { ActivityItem, ToneCategory } from "@/lib/types";

export const screenKeys = {
  /** The newest rows for the Overview widget; `limit` is part of the key (ACTIVITY_KEY is its prefix). */
  activity: (limit: number) => ["transactions", "activity", limit] as const,
  detail: (id: string) => ["transactions", "detail", id] as const,
  toneCategories: () => ["categories", "tone"] as const,
  monthSummary: () => ["month-summary"] as const,
  netWorth: (days: number) => ["net-worth", days] as const,
  review: () => ["review"] as const,
};

/** The newest `limit` rows for the Overview's Recent widget (the optimistic handlers patch every size).
 *  Every other list is requested with its own server-side filters and paging. */
const activityQueryOptions = (limit: number) => queryOptions({ queryKey: screenKeys.activity(limit), queryFn: ({ signal }) => screenApi.activity({ limit }, signal) });

export function useActivityQuery(limit: number) {
  return useQuery(activityQueryOptions(limit));
}

export const LIST_PAGE = 100;

/** The Activity list, filtered and paged by the server. Pending rows come as their own short list so
 *  the group at the top is complete however far the main list has been scrolled. Both are infinite
 *  queries under ["transactions", "list"], which the optimistic handlers patch in place. */
export function useActivityList(query: ListQuery) {
  const page = (q: ListQuery) => ({
    initialPageParam: 0,
    placeholderData: keepPreviousData,
    queryFn: ({ pageParam, signal }: { pageParam: number; signal: AbortSignal }) => screenApi.activity({ ...q, limit: LIST_PAGE, offset: pageParam }, signal),
    getNextPageParam: (last: ActivityItem[], all: ActivityItem[][]) => (last.length === LIST_PAGE ? all.length * LIST_PAGE : undefined),
  });
  const main = useInfiniteQuery({ queryKey: ["transactions", "list", "rows", query], ...page(query) });
  const pending = useInfiniteQuery({
    queryKey: ["transactions", "list", "pending", query],
    ...page({ ...query, status: "pending" }),
    enabled: !query.status,
  });
  const rows = useMemo(() => {
    const pend = pending.data?.pages.flat() ?? [];
    const seen = new Set(pend.map((t) => t.id));
    return [...pend, ...(main.data?.pages.flat() ?? []).filter((t) => !seen.has(t.id))];
  }, [main.data, pending.data]);
  return { main, pending, rows };
}

export function useListFacets(month: string | null) {
  return useQuery({ queryKey: ["transactions", "facets", month], queryFn: () => screenApi.facets(month), placeholderData: keepPreviousData });
}

export function useToneCategoriesQuery() {
  return useQuery({ queryKey: screenKeys.toneCategories(), queryFn: () => screenApi.toneCategories() });
}

export function useTransactionDetail(id: string | null) {
  return useQuery({
    queryKey: screenKeys.detail(id ?? ""),
    queryFn: () => screenApi.transaction(id as string),
    enabled: !!id,
  });
}

/** How many other payments carry this one's merchant name (what "use this category for my other
 *  payments" would change). Only asked once the category is being changed. */
export function useSimilarCount(id: string, enabled: boolean) {
  return useQuery({
    queryKey: ["transactions", "similar", id],
    queryFn: () => screenApi.similarCount(id),
    enabled,
    staleTime: 60_000,
  });
}

export function useMonthSummaryQuery() {
  return useQuery({ queryKey: screenKeys.monthSummary(), queryFn: () => screenApi.monthSummary() });
}

export function useNetWorthQuery(days = 183) {
  // A new range keeps the old line on screen until the new one arrives.
  return useQuery({ queryKey: screenKeys.netWorth(days), queryFn: () => screenApi.netWorth(days), placeholderData: keepPreviousData });
}

export function useReviewQuery() {
  return useQuery({ queryKey: screenKeys.review(), queryFn: () => screenApi.reviewQueue(), refetchOnWindowFocus: true });
}

const notifyError: Notify = (title, description) => toast.add({ title, description, type: "error", timeout: 6000 });

/** Everything a money change can move, including the whole activity list. Writes that patch the
 *  list themselves use invalidateAggregates from lib/optimistic instead. */
export function invalidateMoney(qc: QueryClient) {
  qc.invalidateQueries({ queryKey: ["transactions"] });
  qc.invalidateQueries({ queryKey: queryKeys.overview() });
  qc.invalidateQueries({ queryKey: screenKeys.monthSummary() });
  qc.invalidateQueries({ queryKey: screenKeys.review() });
}

export interface SaveTransactionInput {
  id: string;
  category_id?: string;
  notes?: string;
  apply_category_to_all?: boolean;
}

/** Category and notes of one transaction (PATCH). Merchant is never renamed here. The cached row
 *  changes at once; a failure puts it back and says so. */
export function useSaveTransaction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...data }: SaveTransactionInput) =>
      api.updateTransaction(id, { apply_merchant_to_all: false, apply_category_to_all: false, ...data }),
    ...saveHandlers(qc, notifyError),
    // At hook level, not per call: the sheet that started the save is gone by the time it lands.
    onSuccess: (saved) => {
      const also = (saved as { bulk_changed?: number } | undefined)?.bulk_changed ?? 0;
      toast.add({
        title: "Changes saved",
        description: also > 0 ? `${also} other ${also === 1 ? "payment" : "payments"} from the same receiver got this category too.` : undefined,
        type: "success",
        timeout: also > 0 ? 8000 : 4000,
      });
    },
  });
}

export function useDeleteTransaction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.deleteTransaction(id),
    ...deleteHandlers(qc, notifyError),
  });
}

export function useRestoreTransaction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, confirmDuplicate }: { id: string; confirmDuplicate?: boolean }) => screenApi.restore(id, confirmDuplicate),
    ...restoreHandlers(qc, notifyError),
    onSuccess: () => toast.add({ title: "Transaction restored", type: "success", timeout: 4000 }),
  });
}

export const budgetsQueryOptions = () => queryOptions({ queryKey: ["budgets"] as const, queryFn: () => api.budgets() });

export function useBudgetsQuery() {
  return useQuery(budgetsQueryOptions());
}

/** Split a transaction into parts (PUT), or undo the split (`parts` null). */
type SplitVars = { id: string; parts: { category_id: string; amount: number }[] | null };

export function useSaveSplit() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ id, parts }: SplitVars) => {
      if (parts) await screensApi.putSplits(id, parts);
      else await screensApi.deleteSplits(id);
    },
    ...splitHandlers(qc, notifyError),
    onSuccess: (_d: void, v: SplitVars) =>
      toast.add({ title: v.parts ? "Split saved" : "Split removed", type: "success", timeout: 4000 }),
  });
}

/** Set one category on many rows (the selection bar). The rows change at once; a failure puts them
 *  back and says so. Resolves with how many the server changed. */
export function useBulkCategorize() {
  const qc = useQueryClient();
  return useMutation<{ status: string; updated: number }, Error, { ids: string[]; categoryId: string }, { before: Map<string, Partial<ActivityItem>> }>({
    mutationFn: ({ ids, categoryId }) => api.bulkManualCategorize(ids, categoryId),
    async onMutate({ ids, categoryId }) {
      await cancelLists(qc);
      const patch = categoryPatch(qc.getQueryData<ToneCategory[]>(TONE_KEY), categoryId) ?? { category_id: categoryId };
      const before = new Map<string, Partial<ActivityItem>>();
      const set = new Set(ids);
      mapRows(qc, (items) => {
        return items.map((t) => {
          if (!set.has(t.id)) return t;
          before.set(t.id, { category_id: t.category_id, category_name: t.category_name, parent_category_name: t.parent_category_name, category_source: t.category_source, category_confidence: t.category_confidence });
          return { ...t, ...patch, category_source: "user", category_confidence: null, needs_review: false };
        });
      });
      return { before };
    },
    onError(error, _v, ctx) {
      mapRows(qc, (items) => items.map((t) => (ctx?.before.has(t.id) ? { ...t, ...ctx.before.get(t.id) } : t)));
      notifyError("The category was not changed", errorMessage(error, "The payments are back as they were. Try again."));
    },
    onSettled: () => invalidateAggregates(qc),
  });
}

export interface CategoryRestoreRow { transaction_id: string; category_id: string | null; category_source: string | null; category_confidence: number | null }

/** Undo of a bulk category change: every row goes back to its previous category, who set it and the
 *  classifier's confidence. The rows change at once; a failure says so and the list is reloaded. */
export function useRestoreCategories() {
  const qc = useQueryClient();
  return useMutation<{ status: string; updated: number }, Error, CategoryRestoreRow[]>({
    mutationFn: (rows) => api.restoreCategories(rows),
    async onMutate(rows) {
      await cancelLists(qc);
      const byId = new Map(rows.map((r) => [r.transaction_id, r]));
      const cats = qc.getQueryData<ToneCategory[]>(TONE_KEY);
      mapRows(qc, (items) =>
        items.map((t) => {
          const r = byId.get(t.id);
          if (!r) return t;
          const patch = r.category_id ? (categoryPatch(cats, r.category_id) ?? { category_id: r.category_id }) : { category_id: null, category_name: null, parent_category_name: null };
          return { ...t, ...patch, category_source: r.category_source, category_confidence: r.category_confidence };
        }),
      );
    },
    onError(error) {
      notifyError("The categories were not put back", errorMessage(error, "Reload the list to see where they stand."));
      qc.invalidateQueries({ queryKey: ACTIVITY_KEY });
    },
    onSettled: () => invalidateAggregates(qc),
  });
}
