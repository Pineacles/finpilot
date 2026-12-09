"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { qrBillsApi } from "@/lib/qr-bills-api";

export function useQrBills() {
  return useQuery({ queryKey: ["qr-bills"], queryFn: qrBillsApi.list, placeholderData: keepPreviousData });
}

/** Saving, paying or deleting a bill changes the list and the cash-flow projection. */
export function useQrBillMutation<V, R>(fn: (v: V) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["qr-bills"] });
      qc.invalidateQueries({ queryKey: ["cashflow-forecast"] });
    },
  });
}
