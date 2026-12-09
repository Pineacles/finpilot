"use client";

import { useCallback, useMemo, useState } from "react";
import Link from "next/link";
import { ChevronRight, LineChart } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { api, type PortfolioSummary } from "@/lib/api";
import { CardHeading } from "@/components/fp/card-heading";
import { ChangePill, ChangeText } from "@/components/fp/change-pill";
import { EmptyState } from "@/components/fp/empty-state";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { Money } from "@/components/fp/money";
import { Skeleton } from "@/components/ui/skeleton";
import { LivePill } from "@/components/live-pill";
import { useVisibleInterval } from "@/hooks/use-visible-interval";
import { amount, pct, time } from "@/lib/format";
import { splitShares } from "@/lib/dashboard";
import { toneSlot, toneVar } from "@/lib/tone";

type Live = Record<string, { price: number; change: number; change_pct: number }>;
interface Colored { color_index?: number | null }

/** Portfolio value with today's live change, the allocation bar in holding colours and the two
 *  largest holdings. Polls like the Portfolio page, while the tab is visible. */
export function PortfolioSnapshotWidget() {
  const [portfolio, setPortfolio] = useState<PortfolioSummary | null>(null);
  const [livePrices, setLivePrices] = useState<Live>({});
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [asOf, setAsOf] = useState<Date | null>(null);

  const poll = useCallback(async () => {
    try {
      const [port, lp] = await Promise.all([api.portfolio(), api.livePrices()]);
      setPortfolio(port);
      setLivePrices(lp);
      setAsOf(new Date());
      setFailed(false);
    } catch {
      setFailed(true); // keep the last known values on screen
    } finally {
      setLoading(false);
    }
  }, []);
  const live = useVisibleInterval(poll, 15000);

  const totals = useMemo(() => {
    if (!portfolio) return { value: 0, dayPnl: 0, dayPnlPct: 0 };
    let stockValue = 0;
    let dayChangeChf = 0;
    let stockValueAtOpen = 0;
    for (const pos of portfolio.positions) {
      const lp = livePrices[pos.symbol];
      const refPrice = pos.last_price || pos.avg_cost_price || 0;
      const fx = refPrice && pos.quantity ? pos.market_value / (refPrice * pos.quantity) : 1;
      const livePrice = lp?.price ?? pos.last_price ?? pos.avg_cost_price ?? 0;
      const changePerShare = lp?.change ?? 0;
      stockValue += livePrice * pos.quantity * fx;
      dayChangeChf += changePerShare * pos.quantity * fx;
      stockValueAtOpen += (livePrice - changePerShare) * pos.quantity * fx;
    }
    return { value: stockValue + (portfolio.cash_balance ?? 0), dayPnl: dayChangeChf, dayPnlPct: stockValueAtOpen > 0 ? dayChangeChf / stockValueAtOpen : 0 };
  }, [portfolio, livePrices]);

  const holdings = useMemo(() => [...(portfolio?.positions ?? [])].sort((a, b) => b.market_value - a.market_value), [portfolio]);
  const shares = splitShares(holdings.map((p) => ({ key: p.symbol, value: p.market_value })));
  const toneOf = (symbol: string) => {
    const p = holdings.find((h) => h.symbol === symbol) as (Colored & { symbol: string }) | undefined;
    return toneSlot(p?.color_index ?? -1);
  };

  return (
    <Card className="h-full">
      <CardHeading
        icon={LineChart}
        kind="invest"
        title="Portfolio"
        action={
          <span className="flex items-center gap-2">
            <LivePill live={live && !failed} since={asOf ? time(asOf) : undefined} />
            <Button variant="ghost" size="icon" nativeButton={false} render={<Link href="/portfolio" />} aria-label="Open portfolio"><ChevronRight aria-hidden="true" /></Button>
          </span>
        }
      />
      <CardContent className="flex flex-col gap-4">
        {failed && portfolio && <ErrorState title="Prices could not be refreshed" message={asOf ? `Showing prices from ${time(asOf)}.` : undefined} onRetry={() => void poll()} />}
        {loading ? (
          <LoadingBlock>
            <Skeleton className="h-8 w-48" />
            <Skeleton className="mt-3 h-2.5 w-full" />
          </LoadingBlock>
        ) : failed && !portfolio ? (
          <ErrorState title="The portfolio could not be loaded" message="Check your connection and try again." onRetry={() => void poll()} />
        ) : !portfolio || holdings.length === 0 ? (
          <EmptyState icon={LineChart} title="No holdings yet. Add a trade to see your portfolio." action={<Button variant="outline" nativeButton={false} render={<Link href="/portfolio" />}>Open portfolio</Button>} className="border-0 p-2" />
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
              <Money value={totals.value} size="md" />
              <ChangePill amount={totals.dayPnl} suffix={`(${pct(totals.dayPnlPct)}) today`} />
            </div>
            <div className="flex h-2.5 gap-0.5 overflow-hidden rounded-full" role="img" aria-label={`Allocation: ${holdings.slice(0, 4).map((h) => `${h.symbol} ${Math.round(h.weight_pct)}%`).join(", ")}`}>
              {shares.map((s) => <span key={s.key} style={{ flexGrow: s.fraction, background: toneVar(toneOf(s.key)) }} />)}
            </div>
            <ul className="flex flex-col [&>li+li]:border-t [&>li+li]:border-border">
              {holdings.slice(0, 2).map((h) => (
                <li key={h.id}>
                  <Link href={`/portfolio?holding=${encodeURIComponent(h.symbol)}`} className="flex min-h-[52px] items-center gap-3 rounded-lg py-2 outline-none focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-2 focus-visible:outline-ring">
                    <span className="tone-chip holding-chip size-9 shrink-0 text-[9.5px] font-bold" aria-hidden="true">
                      {h.symbol.slice(0, 4)}
                      <span className="tone-dot" data-tone={toneOf(h.symbol)} />
                    </span>
                    <span className="flex min-w-0 flex-1 flex-col">
                      <span className="truncate text-[14px] font-semibold leading-tight" translate="no">{h.name || h.symbol}</span>
                      <span className="mono type-meta text-muted-foreground">{h.symbol}</span>
                    </span>
                    <span className="flex flex-col items-end">
                      <span className="text-[14.5px] font-[640] tabular-nums">{amount(h.market_value)}</span>
                      <ChangeText fraction={(livePrices[h.symbol]?.change_pct ?? h.change_pct) / 100} className="text-[12.5px]" />
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          </>
        )}
      </CardContent>
    </Card>
  );
}
