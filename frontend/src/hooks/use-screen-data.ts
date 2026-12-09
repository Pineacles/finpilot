"use client";

// Queries and mutations of the Overview, Activity and Review screens. Query keys start with the
// same prefixes the older hooks invalidate (["transactions"], ["categories"], ["overview"]), so a
// change made anywhere refreshes these screens too.

import { keepPreviousData, queryOptions, useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { api, screensApi } from "@/lib/api";
import { screenApi } from "@/lib/screen-api";
import { queryKeys } from "@/hooks/queries";
import { toast } from "@/components/ui/toast";
import { deleteHandlers, restoreHandlers, saveHandlers, splitHandlers, type Notify } from "@/lib/optimistic";

export const screenKeys = {
  activity: () => ["transactions", "activity"] as const,
  detail: (id: string) => ["transactions", "detail", id] as const,
  toneCategories: () => ["categories", "tone"] as const,
  monthSummary: () => ["month-summary"] as const,
  netWorth: (days: number) => ["net-worth", days] as const,
  review: () => ["review"] as const,
};

export const activityQueryOptions = () => queryOptions({ queryKey: screenKeys.activity(), queryFn: () => screenApi.activity({ limit: 2000 }) });

export function useActivityQuery() {
  return useQuery(activityQueryOptions());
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
