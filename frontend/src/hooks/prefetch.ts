"use client";

// Warming the cache: the queries a screen needs the moment it opens, started early. Keys and
// functions here match the screens' own useQuery calls, so a screen finds its data already there
// (fresh within STALE, otherwise shown from cache and refreshed in the background).

import { useCallback } from "react";
import { queryOptions, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { api, screensApi } from "@/lib/api";
import { screenApi } from "@/lib/screen-api";
import { LIST_PAGE, budgetsQueryOptions, screenKeys } from "@/hooks/use-screen-data";
import { queryKeys } from "@/hooks/queries";

/** A prefetch that is younger than this is not repeated, so hovering a link twice costs nothing. */
const STALE = 30_000;

/** Positions plus the opening holding in one request; the holding card goes straight into its own cache. */
export const portfolioQueryOptions = () =>
  queryOptions({
    queryKey: ["portfolio"],
    queryFn: async ({ client }) => {
      const { holding, ...view } = await screensApi.portfolioView(new URLSearchParams(window.location.search).get("h"));
      if (holding) client.setQueryData(["holding", holding.symbol, "1Y"], holding);
      return view;
    },
  });

const q = {
  overview: () => queryOptions({ queryKey: queryKeys.overview(), queryFn: () => api.overview() }),
  settings: () => queryOptions({ queryKey: queryKeys.settings(), queryFn: () => api.getSettings() }),
  monthSummary: () => queryOptions({ queryKey: screenKeys.monthSummary(), queryFn: () => screenApi.monthSummary() }),
  spending: (n: number) => queryOptions({ queryKey: ["spending-by-month", n], queryFn: () => screensApi.spendingByMonth(n, "category") }),
  netWorthDays: (days: number) => queryOptions({ queryKey: screenKeys.netWorth(days), queryFn: () => screenApi.netWorth(days) }),
  review: () => queryOptions({ queryKey: screenKeys.review(), queryFn: () => screenApi.reviewQueue() }),
  tone: () => queryOptions({ queryKey: screenKeys.toneCategories(), queryFn: () => screenApi.toneCategories() }),
  accounts: () => queryOptions({ queryKey: ["accounts"], queryFn: screensApi.accounts }),
  reconcile: () => queryOptions({ queryKey: ["reconcile-status"], queryFn: () => screensApi.reconcileStatus(6) }),
  portfolio: portfolioQueryOptions,
  trades: () => queryOptions({ queryKey: ["trades"], queryFn: () => api.trades() }),
  valueTimeline: () => queryOptions({ queryKey: ["value-timeline"], queryFn: api.portfolioValueTimeline }),
  colored: () => queryOptions({ queryKey: ["categories", "colored"], queryFn: screensApi.coloredCategories }),
  recurring: () => queryOptions({ queryKey: ["recurring"], queryFn: api.recurring }),
  categoryDetail: (id: string) => queryOptions({ queryKey: ["category-detail", id, 12], queryFn: () => screensApi.categoryDetail(id, 12) }),
  averages: (months: number, kind: "expense" | "income") =>
    queryOptions({ queryKey: ["category-averages", months, kind], queryFn: () => screensApi.categoryAverages(months, kind) }),
  merchants: (months: number) => queryOptions({ queryKey: ["merchant-spending", months, 50], queryFn: () => screensApi.merchantSpending(months, 50) }),
  goals: () => queryOptions({ queryKey: ["goals"], queryFn: api.goals }),
  milestones: () => queryOptions({ queryKey: ["milestones"], queryFn: api.milestones }),
};

/** The queries each route needs first. Unknown routes warm nothing. */
export function routeQueries(href: string) {
  const path = href.split("?")[0];
  if (path.startsWith("/categories/")) return [q.categoryDetail(decodeURIComponent(path.slice("/categories/".length))), q.tone()];
  switch (path) {
    case "/":
      return [q.overview(), q.settings(), q.monthSummary(), q.spending(2), q.netWorthDays(183), q.review()];
    case "/transactions":
      return [q.tone(), q.overview()]; // the list itself is warmed by prefetchRoute (an infinite query)
    case "/review":
      return [q.review()];
    case "/accounts":
      return [q.accounts(), q.monthSummary(), q.reconcile()];
    case "/portfolio":
      return [q.portfolio(), q.trades(), q.valueTimeline()];
    case "/budgets":
      return [q.monthSummary(), budgetsQueryOptions(), q.colored(), q.recurring()];
    case "/goals":
      return [q.goals(), q.milestones()];
    case "/averages":
      return [q.averages(6, "expense")];
    case "/stats/merchants":
      return [q.merchants(6)];
    case "/stats":
      return [q.spending(6)];
    default:
      return [];
  }
}

export function prefetchRoute(qc: QueryClient, href: string) {
  if (href.split("?")[0] === "/transactions") {
    // The first page of the unfiltered list, its pending group and its chip counts: the same keys the page reads.
    const first = (extra: object) => ({ initialPageParam: 0, staleTime: STALE, queryFn: () => screenApi.activity({ ...extra, limit: LIST_PAGE, offset: 0 }) });
    void qc.prefetchInfiniteQuery({ queryKey: ["transactions", "list", "rows", {}], ...first({}) });
    void qc.prefetchInfiniteQuery({ queryKey: ["transactions", "list", "pending", {}], ...first({ status: "pending" }) });
    void qc.prefetchQuery({ queryKey: ["transactions", "facets", null], queryFn: () => screenApi.facets(null), staleTime: STALE });
  }
  for (const opts of routeQueries(href)) void qc.prefetchQuery({ ...opts, staleTime: STALE } as Parameters<QueryClient["prefetchQuery"]>[0]);
}

/** Pointer, focus and touch handlers that warm a link's screen before the click lands. */
export function usePrefetchOnIntent() {
  const qc = useQueryClient();
  return useCallback(
    (href: string) => {
      const go = () => prefetchRoute(qc, href);
      return { onPointerEnter: go, onFocus: go, onTouchStart: go };
    },
    [qc],
  );
}
