"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { recapApi } from "@/lib/weekly-recap-api";

/** The recap changes once a week, so it is fetched once and kept for ten minutes. */
export function useWeeklyRecap() {
  return useQuery({ queryKey: ["weekly-recap"], queryFn: recapApi.get, placeholderData: keepPreviousData, staleTime: 10 * 60_000 });
}
