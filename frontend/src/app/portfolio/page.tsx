"use client";

import { Suspense, useCallback, useMemo, useRef, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { TrendingUp } from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { EmptyState } from "@/components/fp/empty-state";
import { ErrorState } from "@/components/fp/states";
import { PortfolioSkeleton } from "@/components/fp/page-skeletons";
import { Button } from "@/components/ui/button";
import { PortfolioValueCard } from "@/components/portfolio/value-card";
import { HoldingsList } from "@/components/portfolio/holdings-list";
import { HoldingCard } from "@/components/portfolio/holding-card";
import { TradeList } from "@/components/portfolio/trade-list";
import { TradeDialog, type TradeInitial } from "@/components/portfolio/trade-dialog";
import { PortfolioToolbar } from "@/components/portfolio/portfolio-toolbar";
import { PageActions } from "@/components/shell/page-actions";
import { WatchlistCard } from "@/components/portfolio/watchlist-card";
import { api, screensApi } from "@/lib/api";
import type { HoldingRange } from "@/lib/finance-types";
import { time, zurichDay } from "@/lib/format";
import { dayTotals, liveTotal, selectHolding, totalReturn, type LivePrices } from "@/lib/portfolio";
import { useVisibleInterval } from "@/hooks/use-visible-interval";

function PortfolioScreen() {
  const qc = useQueryClient();
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();

  // The first holding's card is requested as soon as the positions arrive (inside this query), not after
  // the page has rendered and chosen a holding: the chart is already on its way when the list appears.
  const portfolio = useQuery({
    queryKey: ["portfolio"],
    queryFn: async () => {
      const view = await screensApi.portfolioView();
      const first = selectHolding(view.positions ?? [], new URLSearchParams(window.location.search).get("h"));
      if (first) void qc.prefetchQuery({ queryKey: ["holding", first, "1Y"], queryFn: () => screensApi.holding(first, "1Y"), staleTime: 30_000 });
      return view;
    },
  });
  const trades = useQuery({ queryKey: ["trades"], queryFn: () => api.trades() });
  const timeline = useQuery({ queryKey: ["value-timeline"], queryFn: api.portfolioValueTimeline });

  const [livePrices, setLivePrices] = useState<LivePrices>({});
  const [flashes, setFlashes] = useState<Record<string, "up" | "down">>({});
  const [updated, setUpdated] = useState<Date | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [range, setRange] = useState<HoldingRange>("1Y");
  const [dialog, setDialog] = useState<{ open: boolean; initial?: TradeInitial }>({ open: false });
  const prev = useRef<Record<string, number>>({});
  const firstTick = useRef(true);

  // Every 30 s while the tab is visible: fresh quotes, then the portfolio and the open holding.
  const refresh = useCallback(async () => {
    setRefreshing(true);
    try {
      const lp = await api.livePrices();
      const next: Record<string, "up" | "down"> = {};
      for (const [sym, q] of Object.entries(lp)) {
        const old = prev.current[sym];
        if (old !== undefined && q.price !== old) next[sym] = q.price > old ? "up" : "down";
        prev.current[sym] = q.price;
      }
      setLivePrices(lp);
      setUpdated(new Date());
      if (Object.keys(next).length) {
        setFlashes(next);
        setTimeout(() => setFlashes({}), 1300);
      }
      if (firstTick.current) firstTick.current = false;
      else await Promise.all([qc.invalidateQueries({ queryKey: ["portfolio"] }), qc.invalidateQueries({ queryKey: ["holding"] })]);
    } catch {
      // keep the last good prices; the pill turns grey through `live` and the time stays
    } finally {
      setRefreshing(false);
    }
  }, [qc]);
  const live = useVisibleInterval(refresh, 30000);

  const data = portfolio.data;
  const positions = useMemo(() => data?.positions ?? [], [data]);
  const selected = selectHolding(positions, params.get("h"));

  const holding = useQuery({
    queryKey: ["holding", selected, range],
    queryFn: () => screensApi.holding(selected as string, range),
    enabled: !!selected,
    placeholderData: keepPreviousData,
  });

  function select(symbol: string) {
    const next = new URLSearchParams(params.toString());
    next.set("h", symbol);
    router.replace(`${pathname}?${next.toString()}`, { scroll: false });
  }

  const afterTrade = () =>
    Promise.all(["portfolio", "trades", "value-timeline", "holding", "overview"].map((k) => qc.invalidateQueries({ queryKey: [k] })));

  const totals = useMemo(() => {
    if (!data) return null;
    const value = liveTotal(positions, livePrices, data.cash_balance ?? 0);
    return {
      value,
      day: dayTotals(positions, livePrices),
      total: totalReturn(value, data.invested ?? data.net_deposits ?? 0, data.total_cost ?? 0, data.cash_balance ?? 0),
    };
  }, [data, positions, livePrices]);

  if (portfolio.isLoading) {
    return (
      <PortfolioSkeleton />
    );
  }
  if (portfolio.isError || !data || !totals) {
    return <ErrorState title="The portfolio could not be loaded" message="Nothing is shown until it loads." onRetry={() => portfolio.refetch()} />;
  }

  const currency = data.base_currency ?? "CHF";
  const sel = positions.find((p) => p.symbol === selected);
  const warnings = data.warnings ?? [];

  return (
    <div className="content-in flex flex-col gap-4">
      <PageActions primary>
        <PortfolioToolbar
        updatedAt={updated ? time(updated) : null}
        live={live}
        refreshing={refreshing}
        onRefresh={() => void refresh()}
        onAdd={() => setDialog({ open: true })}
      />
      </PageActions>
      {warnings.length > 0 && (
        <Alert>
          <AlertTitle>Some prices could not be refreshed</AlertTitle>
          <AlertDescription>
            {warnings.join(" ")} The last known prices are shown.
          </AlertDescription>
        </Alert>
      )}
      {positions.length === 0 && (trades.data?.length ?? 0) === 0 ? (
        <EmptyState
          icon={TrendingUp}
          title="Add your first trade to see your portfolio"
          description="Your value, holdings and trades appear here."
          action={<Button onClick={() => setDialog({ open: true })}>Add trade</Button>}
        />
      ) : (
        <div className="stagger grid grid-cols-1 gap-4 lg:grid-cols-12">
          <div className="min-w-0 lg:col-span-7">
            <PortfolioValueCard value={totals.value} currency={currency} timeline={timeline.data ?? []} timelineLoading={timeline.isLoading} day={totals.day} total={totals.total} today={zurichDay(new Date())} />
          </div>
          <div className="min-w-0 lg:col-span-7 lg:row-start-2">
            <HoldingsList positions={positions} live={livePrices} flashes={flashes} selected={selected} onSelect={select} />
          </div>
          <div className="min-w-0 lg:col-span-5 lg:col-start-8 lg:row-span-2 lg:row-start-1">
            <HoldingCard
              detail={holding.data}
              loading={holding.isLoading}
              failed={holding.isError}
              onRetry={() => holding.refetch()}
              range={range}
              onRangeChange={setRange}
              livePrice={selected ? livePrices[selected]?.price : undefined}
              onTrade={(symbol, side) => setDialog({ open: true, initial: { symbol, type: side, currency: sel?.currency } })}
            />
          </div>
        </div>
      )}
      <TradeList trades={trades.data ?? []} symbol={selected} currency={currency} />
      <WatchlistCard />
      <TradeDialog
        open={dialog.open}
        onOpenChange={(open) => setDialog((d) => ({ ...d, open }))}
        onSuccess={() => void afterTrade()}
        initial={dialog.initial}
      />
    </div>
  );
}

export default function PortfolioPage() {
  return (
    <Suspense fallback={<PortfolioSkeleton />}>
      <PortfolioScreen />
    </Suspense>
  );
}
