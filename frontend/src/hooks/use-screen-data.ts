"use client";

// Queries and mutations of the Overview, Activity and Review screens. Query keys start with the
// same prefixes the older hooks invalidate (["transactions"], ["categories"], ["overview"]), so a
// change made anywhere refreshes these screens too.

import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { api, screensApi } from "@/lib/api";
import { screenApi } from "@/lib/screen-api";
import { queryKeys } from "@/hooks/queries";

export const screenKeys = {
  activity: () => ["transactions", "activity"] as const,
  detail: (id: string) => ["transactions", "detail", id] as const,
  toneCategories: () => ["categories", "tone"] as const,
  monthSummary: () => ["month-summary"] as const,
  netWorth: (days: number) => ["net-worth", days] as const,
  review: () => ["review"] as const,
};

export function useActivityQuery() {
  return useQuery({ queryKey: screenKeys.activity(), queryFn: () => screenApi.activity({ limit: 2000 }) });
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
  return useQuery({ queryKey: screenKeys.netWorth(days), queryFn: () => screenApi.netWorth(days) });
}

export function useReviewQuery() {
  return useQuery({ queryKey: screenKeys.review(), queryFn: () => screenApi.reviewQueue(), refetchOnWindowFocus: true });
}

/** Everything a money change can move. */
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

/** Category and notes of one transaction (PATCH). Merchant is never renamed here. */
export function useSaveTransaction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...data }: SaveTransactionInput) =>
      api.updateTransaction(id, { apply_merchant_to_all: false, apply_category_to_all: false, ...data }),
    onSuccess: () => invalidateMoney(qc),
  });
}

export function useDeleteTransaction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.deleteTransaction(id),
    onSuccess: () => invalidateMoney(qc),
  });
}

export function useRestoreTransaction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, confirmDuplicate }: { id: string; confirmDuplicate?: boolean }) => screenApi.restore(id, confirmDuplicate),
    onSuccess: () => invalidateMoney(qc),
  });
}

export function useBudgetsQuery() {
  return useQuery({ queryKey: ["budgets"] as const, queryFn: () => api.budgets() });
}

/** Split a transaction into parts (PUT), or undo the split (`parts` null). */
export function useSaveSplit() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ id, parts }: { id: string; parts: { category_id: string; amount: number }[] | null }) => {
      if (parts) await screensApi.putSplits(id, parts);
      else await screensApi.deleteSplits(id);
    },
    onSuccess: () => {
      invalidateMoney(qc);
      qc.invalidateQueries({ queryKey: ["budgets"] });
      qc.invalidateQueries({ queryKey: ["spending-by-month"] });
    },
  });
}
