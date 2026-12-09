"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { subscriptionsApi } from "@/lib/subscriptions-api";
import type { SubscriptionDecision } from "@/lib/subscriptions";

export const subscriptionKeys = { all: ["subscriptions"] as const };

export function useSubscriptions() {
  return useQuery({ queryKey: subscriptionKeys.all, queryFn: subscriptionsApi.list, placeholderData: keepPreviousData });
}

export function useSubscriptionDecision() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { key: string; status: SubscriptionDecision; cancelled_on?: string }) => subscriptionsApi.decide(v),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: subscriptionKeys.all });
      qc.invalidateQueries({ queryKey: ["cashflow-forecast"] });
    },
  });
}
