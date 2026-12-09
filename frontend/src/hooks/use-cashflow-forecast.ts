"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { forecastApi } from "@/lib/cashflow-forecast-api";

export function useCashflowForecast() {
  // Subscription decisions change the projection (see use-subscriptions.ts).
  return useQuery({ queryKey: ["cashflow-forecast"], queryFn: forecastApi.get, placeholderData: keepPreviousData, staleTime: 60_000 });
}
