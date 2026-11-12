"use client";

import { useQuery } from "@tanstack/react-query";
import { screenApi } from "@/lib/screen-api";
import { reviewCount } from "@/lib/review";

/**
 * Number of items waiting in Review, for the nav badges. Shares the ["review"] query with the
 * Review screen, so a decision there updates the badge at once. Zero while loading or on error,
 * so no badge is drawn then.
 */
export function useReviewCount(): number {
  const { data } = useQuery({
    queryKey: ["review"],
    queryFn: () => screenApi.reviewQueue(),
    staleTime: 30_000,
    refetchOnWindowFocus: true,
  });
  return reviewCount(data?.counts);
}
