"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { namesApi, tripsApi, type NamesShow } from "@/lib/names-api";
import { invalidateMoney } from "@/hooks/use-screen-data";

export function useNamesQuery(p: { show: NamesShow; category_id?: string; search?: string }) {
  return useQuery({ queryKey: ["names", p], queryFn: () => namesApi.list({ ...p, limit: 300 }), placeholderData: keepPreviousData });
}

export function useNameTransactions(key: string | null) {
  return useQuery({ queryKey: ["names", "transactions", key], queryFn: () => namesApi.transactions(key as string), enabled: !!key });
}

/** A names mutation changes transactions and merchants: refresh the names, the activity and the money figures. */
export function useNamesMutation<V, R>(fn: (v: V) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["names"] });
      qc.invalidateQueries({ queryKey: ["merchants"] });
      invalidateMoney(qc);
    },
  });
}

export function useTripCandidates() {
  return useQuery({ queryKey: ["trips", "candidates"], queryFn: () => tripsApi.candidates() });
}
export function useTrips() {
  return useQuery({ queryKey: ["trips", "list"], queryFn: () => tripsApi.list() });
}
export function useTrip(id: string | null) {
  return useQuery({ queryKey: ["trips", "detail", id], queryFn: () => tripsApi.get(id as string), enabled: !!id });
}
export function useTripPreview(start: string, end: string, currency: string, enabled: boolean) {
  return useQuery({ queryKey: ["trips", "preview", start, end, currency], queryFn: () => tripsApi.preview(start, end, currency), enabled });
}
export function useTripMutation<V, R>(fn: (v: V) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["trips"] });
      qc.invalidateQueries({ queryKey: ["names"] });
      invalidateMoney(qc);
    },
  });
}
