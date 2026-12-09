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
  return useReviewCountState().count;
}

/** The count plus whether the first answer is still on its way (the banner holds its height then). */
export function useReviewCountState(): { count: number; loading: boolean } {
  const { data, isPending } = useQuery({
    queryKey: ["review"],
    queryFn: () => screenApi.reviewQueue(),
    staleTime: 30_000,
    refetchOnWindowFocus: true,
  });
  return { count: reviewCount(data?.counts), loading: isPending };
}
