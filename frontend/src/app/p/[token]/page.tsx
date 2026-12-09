"use client";

import { useCallback, useMemo, useState } from "react";
import { useParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { Eye, Link2Off } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { BrandMark } from "@/components/fp/brand-mark";
import { ThemeSwitch } from "@/components/fp/theme-switch";
import { LivePill } from "@/components/live-pill";
import { CardSkeleton } from "@/components/fp/page-skeletons";
import { LoadingBlock } from "@/components/fp/states";
import { PortfolioValueCard } from "@/components/portfolio/value-card";
import { HoldingsList } from "@/components/portfolio/holdings-list";
import { PublicPriceCard } from "@/components/portfolio/public-price-card";
import { TradeList } from "@/components/portfolio/trade-list";
import { api } from "@/lib/api";
import { time, zurichDay } from "@/lib/format";
import { dayTotals, liveTotal, selectHolding, totalReturn, type LivePrices } from "@/lib/portfolio";
import type { ColoredPosition } from "@/lib/finance-types";
import { useVisibleInterval } from "@/hooks/use-visible-interval";

/** The read-only portfolio someone shared through a public link: the same cards as the owner's
 *  Portfolio page (value, grouped holdings, a price card, trades), without any action. */
export default function PublicPortfolioPage() {
  const { token } = useParams<{ token: string }>();
  const portfolio = useQuery({ queryKey: ["public-portfolio", token], queryFn: () => api.publicPortfolio(token), enabled: !!token, retry: false });
  const trades = useQuery({ queryKey: ["public-trades", token], queryFn: () => api.publicTrades(token), enabled: !!token });
  const timeline = useQuery({ queryKey: ["public-timeline", token], queryFn: () => api.publicValueTimeline(token), enabled: !!token });

  const [live, setLive] = useState<LivePrices>({});
  const [flashes, setFlashes] = useState<Record<string, "up" | "down">>({});
  const [updated, setUpdated] = useState<Date | null>(null);
  const [picked, setPicked] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    if (!token) return;
    try {
      const lp = await api.publicLivePrices(token);
      setLive((old) => {
        const next: Record<string, "up" | "down"> = {};
        for (const [sym, q] of Object.entries(lp)) {
          const before = old[sym]?.price;
          if (before !== undefined && q.price !== before) next[sym] = q.price > before ? "up" : "down";
        }
        if (Object.keys(next).length) {
          setFlashes(next);
          setTimeout(() => setFlashes({}), 1300);
        }
        return lp;
      });
      setUpdated(new Date());
    } catch {
      // keep the last good prices; the pill goes grey
    }
  }, [token]);
  const fresh = useVisibleInterval(refresh, 30000);

  const p = portfolio.data;
  // The public payload may carry no colour per holding; then the holdings take the six hues in
  // weight order, so the allocation bar and the dots still tell them apart.
  const positions = useMemo(() => {
    const list = (p?.positions ?? []) as ColoredPosition[];
    const order = [...list].sort((x, y) => y.weight_pct - x.weight_pct).map((x) => x.symbol);
    return list.map((x) => (x.color_index == null ? { ...x, color_index: order.indexOf(x.symbol) % 6 } : x));
  }, [p]);
  const selected = selectHolding(positions, picked);
  const value = p ? liveTotal(positions, live, p.cash_balance ?? 0) : 0;
  const day = useMemo(() => dayTotals(positions, live), [positions, live]);
  const total = p ? totalReturn(value, 0, p.total_cost ?? 0, p.cash_balance ?? 0) : { amount: 0, fraction: 0, basis: "cost" as const };

  return (
    <div className="mx-auto flex min-h-screen w-full max-w-[1320px] flex-col gap-5 px-[18px] pt-[calc(20px+env(safe-area-inset-top))] pb-12 md:px-8 md:pt-8">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3" translate="no">
          <BrandMark size={40} />
          <div className="flex min-w-0 flex-col">
            <span className="flex items-center gap-2">
              <span className="text-[15px] font-[650] tracking-[-0.01em]">FinPilot</span>
              <Badge variant="neutral"><Eye aria-hidden="true" />Read-only</Badge>
            </span>
            {p && <span className="truncate type-meta text-muted-foreground">Shared by {p.display_name}</span>}
          </div>
        </div>
        <div className="flex items-center gap-2">
          {p && <LivePill live={fresh} since={updated ? time(updated) : undefined} />}
          <ThemeSwitch className="max-md:[&_[data-icon]]:mr-0" />
        </div>
      </header>

      {portfolio.isLoading ? (
        <LoadingBlock className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          <CardSkeleton className="h-[380px] lg:col-span-7" figure chart />
          <CardSkeleton className="h-[640px] max-lg:hidden lg:col-span-5 lg:row-span-2" figure chart />
          <CardSkeleton className="h-[300px] lg:col-span-7" rows={3} />
        </LoadingBlock>
      ) : portfolio.isError || !p ? (
        <div className="surface mx-auto mt-16 flex max-w-md flex-col items-center gap-3 rounded-xl p-8 text-center">
          <span className="tone-chip size-11 rounded-[12px]" data-kind="bank" aria-hidden="true"><Link2Off className="size-5" /></span>
          <h1 className="type-title">This link does not work any more</h1>
          <p className="type-meta text-muted-foreground">The owner may have turned sharing off or made a new link. Ask them for the current one.</p>
        </div>
      ) : (
        <>
          <h1 className="sr-only">Portfolio shared by {p.display_name}</h1>
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
            <div className="enter lg:col-span-7" style={{ ["--i" as string]: 0 }}>
              <PortfolioValueCard
                value={value}
                currency={p.base_currency ?? "CHF"}
                timeline={timeline.data ?? []}
                timelineLoading={timeline.isLoading}
                day={day}
                total={total}
                today={zurichDay(new Date())}
              />
            </div>
            <div className="enter lg:col-span-7 lg:row-start-2" style={{ ["--i" as string]: 1 }}>
              <HoldingsList positions={positions} live={live} flashes={flashes} selected={selected} onSelect={setPicked} />
            </div>
            <div className="enter lg:col-span-5 lg:col-start-8 lg:row-span-2 lg:row-start-1" style={{ ["--i" as string]: 2 }}>
              <PublicPriceCard
                position={positions.find((x) => x.symbol === selected)}
                livePrice={selected ? live[selected]?.price : undefined}
                fetchChart={(ticker, range) => api.publicChart(token, ticker, range).then((r) => r.data)}
              />
            </div>
          </div>
          <TradeList trades={trades.data ?? []} symbol={selected} currency={p.base_currency ?? "CHF"} readOnly />
          <p className="pt-2 text-center type-caption text-muted-foreground">Shared through FinPilot. Prices refresh every 30 seconds while this page is open.</p>
        </>
      )}
    </div>
  );
}
