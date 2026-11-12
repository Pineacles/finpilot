"use client";

/**
 * Number of items waiting in Review, for the nav badges. The review API ships with the Review
 * screen package; until then this reports none, so no badge is drawn. The screen package replaces
 * the body with its query and keeps the signature.
 */
export function useReviewCount(): number {
  return 0;
}
