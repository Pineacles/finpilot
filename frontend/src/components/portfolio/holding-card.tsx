"use client";

import { useMemo } from "react";
import dynamic from "next/dynamic";
import { AlertTriangle, ArrowDownToLine, ChevronDown, ChevronUp, Plus } from "lucide-react";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { ChangePill } from "@/components/fp/change-pill";
import { Money } from "@/components/fp/money";
import { SegmentedControl } from "@/components/fp/segmented-control";
import { ErrorState } from "@/components/fp/states";
import { ChartSkeleton } from "@/components/fp/lazy-chart";
import { HoldingChip } from "@/components/portfolio/holdings-list";
import { amount, amountInt, dayMonth, fullDate, pctPoints, signed, time, zurichDay } from "@/lib/format";
import { fxLine, latestTrades, niceScale, placeMarkers } from "@/lib/portfolio";
import { monthShort } from "@/lib/plan";
import type { HoldingDetail, HoldingRange } from "@/lib/finance-types";

// The chart library loads right after first paint, in its own chunk (the skeleton keeps the height).
const HoldingChart = dynamic(() => import("./holding-chart"), {
  ssr: false,
  loading: () => <ChartSkeleton chartClassName="h-[220px] aspect-auto md:h-[250px]" />,
});

const KIND_WORD: Record<string, string> = { buy: "Buy", sell: "Sell", dividend: "Dividend" };

const RANGES = [
  { value: "1D", label: "1D" },
  { value: "1W", label: "1W" },
  { value: "1M", label: "1M" },
  { value: "1Y", label: "1Y" },
  { value: "ALL", label: "All" },
] as const;

function MarkerLegend({ avg }: { avg: boolean }) {
  return (
    <ul className="type-caption flex flex-wrap items-center gap-x-4 gap-y-1 text-muted-foreground" aria-label="Chart legend">
      <li className="flex items-center gap-1.5">
        <span className="grid size-[17px] place-items-center rounded-full bg-foreground text-card">
          <ChevronUp className="size-3" aria-hidden="true" />
        </span>
        Buy
      </li>
      <li className="flex items-center gap-1.5">
        <span className="grid size-[17px] place-items-center rounded-full border-[1.5px] border-foreground bg-card text-foreground">
          <ChevronDown className="size-3" aria-hidden="true" />
        </span>
        Sell
      </li>
      <li className="flex items-center gap-1.5">
        <span className="grid size-4 place-items-center rounded-[4px] border-[1.5px] border-foreground bg-card text-[9px] font-bold text-foreground">D</span>
        Dividend
      </li>
      {avg && (
        <li className="flex items-center gap-1.5">
          <span className="w-4 border-t-[1.5px] border-dashed border-foreground/60" aria-hidden="true" />
          Your average cost
        </li>
      )}
    </ul>
  );
}

export interface HoldingCardProps {
  detail: HoldingDetail | undefined;
  loading: boolean;
  failed: boolean;
  onRetry: () => void;
  range: HoldingRange;
  onRangeChange: (r: HoldingRange) => void;
  /** Live price of this symbol, when a quote is on hand. */
  livePrice?: number;
  onTrade: (symbol: string, side: "buy" | "sell") => void;
}

export function HoldingCardSkeleton() {
  return (
    <Card aria-hidden="true">
      <CardContent className="flex flex-col gap-4">
        <div className="flex items-center gap-3">
          <Skeleton className="size-9 rounded-[11px]" />
          <Skeleton className="h-4 w-40" />
        </div>
        <Skeleton className="h-9 w-32" />
        <Skeleton className="h-[220px] w-full" />
        <Skeleton className="h-16 w-full" />
      </CardContent>
    </Card>
  );
}

/** The selected holding: price and today, its own chart in the holding colour with your buys, sells and
 *  dividends in ink and your average cost dashed, the three position figures, the latest trades. */
export function HoldingCard({ detail, loading, failed, onRetry, range, onRangeChange, livePrice, onTrade }: HoldingCardProps) {
  const points = useMemo(() => (detail ? detail.series.points.map((p) => ({ date: p.date, close: p.close })) : []), [detail]);
  const markers = useMemo(() => (detail ? placeMarkers(points, detail.trades) : []), [detail, points]);
  const avg = detail?.avg_cost ?? null;
  const scale = useMemo(() => {
    const vals = points.map((p) => p.close);
    if (avg != null && vals.length) {
      const lo = Math.min(...vals);
      const hi = Math.max(...vals);
      if (avg >= lo * 0.7 && avg <= hi * 1.3) vals.push(avg);
    }
    return niceScale(vals);
  }, [points, avg]);

  if (loading && !detail) return <HoldingCardSkeleton />;
  if (failed && !detail) {
    return (
      <Card>
        <CardContent>
          <ErrorState title="This holding could not be loaded" message="Select it again or try once more." onRetry={onRetry} />
        </CardContent>
      </Card>
    );
  }
  if (!detail) {
    return (
      <Card>
        <CardContent>
          <p className="type-meta text-muted-foreground">Select a holding to see its chart and trades.</p>
        </CardContent>
      </Card>
    );
  }

    const price = livePrice ?? detail.last_price;
  const unit = detail.currency;
  const fx = fxLine(detail, zurichDay(new Date()));
  const recent = latestTrades(detail.trades, 2);

  return (
    <Card aria-live="polite" className="h-full">
      <div className="flex items-center gap-3 px-(--card-spacing)">
        <HoldingChip symbol={detail.symbol} tone={detail.color_index} />
        <div className="flex min-w-0 flex-1 flex-col">
          <h2 className="type-card-title truncate" translate="no">
            {detail.name}
          </h2>
          <span className="type-meta text-muted-foreground">
            <span className="mono">{detail.symbol}</span>, {unit}
          </span>
        </div>
        <Link href="#trades" className="type-meta font-semibold text-accent-foreground underline-offset-4 hover:underline md:hidden">
          Details
        </Link>
      </div>
      <CardContent className="flex flex-col gap-4">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <span className="type-figure-lg" aria-label={price != null ? `${amount(price)} ${unit}` : "No price"}>
            {price != null ? amount(price) : "–"}
          </span>
          {!detail.fx_unavailable && <ChangePill fraction={detail.today_change_pct / 100} suffix="today" />}
          {detail.price_stale && <span className="type-caption text-warning">Price may be out of date</span>}
        </div>

        <SegmentedControl aria-label="Price range" value={range} onValueChange={onRangeChange} options={RANGES} size="sm" className="w-full [&>*]:flex-1" />

        {points.length < 2 ? (
          <div className="flex h-[200px] items-center justify-center rounded-xl bg-muted/40 px-4 text-center">
            <p className="type-meta text-muted-foreground">{detail.series.note ?? "No price history for this range yet."}</p>
          </div>
        ) : (
          <HoldingChart detail={detail} points={points} markers={markers} avg={avg} scale={scale} range={range} />
        )}
        {detail.series.sparse && detail.series.note && points.length >= 2 && (
          <p className="type-caption text-muted-foreground">{detail.series.note}</p>
        )}
        {points.length >= 2 && <MarkerLegend avg={avg != null} />}

        <dl className="grid grid-cols-3 divide-x divide-border rounded-2xl border border-border">
          <div className="flex flex-col gap-1 p-3">
            <dt className="type-caption text-muted-foreground">Value ({detail.base_currency})</dt>
            <dd className="flex flex-col">
              <span className="text-[15px] font-[640] tabular-nums">{detail.fx_unavailable ? "No rate" : amount(detail.value)}</span>
              <span className="type-caption text-muted-foreground tabular-nums">{detail.units} units</span>
              {fx && (
                <span className={`type-caption tabular-nums ${fx.lastKnown ? "text-warning" : "text-muted-foreground"}`} data-testid="fx-line">
                  {fx.lastKnown && <AlertTriangle className="mr-1 inline size-3 align-[-1px]" aria-hidden="true" />}
                  {fx.text}
                </span>
              )}
            </dd>
          </div>
          <div className="flex flex-col gap-1 p-3">
            <dt className="type-caption text-muted-foreground">Cost ({detail.base_currency})</dt>
            <dd className="flex flex-col">
              <span className="text-[15px] font-[640] tabular-nums">{amount(detail.cost_basis)}</span>
              <span className="type-caption text-muted-foreground tabular-nums">{avg != null ? `avg ${amount(avg)} ${unit}` : "no average"}</span>
            </dd>
          </div>
          <div className="flex flex-col gap-1 p-3">
            <dt className="type-caption text-muted-foreground">Profit and loss ({detail.base_currency})</dt>
            <dd className="flex flex-col">
              <span className={`text-[15px] font-[640] tabular-nums ${detail.pnl > 0 ? "text-gain" : detail.pnl < 0 ? "text-loss" : ""}`}>
                {detail.fx_unavailable ? "–" : signed(detail.pnl)}
              </span>
              <span className="type-caption text-muted-foreground tabular-nums">{detail.fx_unavailable ? "" : pctPoints(detail.pnl_pct)}</span>
              {!detail.fx_unavailable && detail.price_effect != null && detail.currency_effect != null && (
                <span className="type-caption text-muted-foreground tabular-nums">
                  Price effect {signed(detail.price_effect)}, currency effect {signed(detail.currency_effect)}
                </span>
              )}
            </dd>
          </div>
        </dl>

        <div className="flex flex-col gap-1">
          <h3 className="text-[13px] font-[650]">Latest trades</h3>
          {recent.length === 0 ? (
            <p className="type-meta text-muted-foreground">No trades in this holding yet.</p>
          ) : (
            <ul className="flex flex-col">
              {recent.map((t) => (
                <li key={t.id} className="flex min-h-[48px] items-center gap-3 border-t border-border/60 py-2 first:border-t-0">
                  <span className="tone-chip size-8 rounded-[10px]" aria-hidden="true">
                    {t.type === "dividend" ? <ArrowDownToLine className="size-4" /> : t.type === "buy" ? <Plus className="size-4" /> : <ChevronDown className="size-4" />}
                  </span>
                  <span className="flex min-w-0 flex-1 flex-col">
                    <span className="text-[13.5px] font-semibold">{KIND_WORD[t.type]}</span>
                    <span className="type-caption text-muted-foreground tabular-nums">
                      {fullDate(t.date)}
                      {t.type === "dividend" ? "" : `, ${t.units} × ${amount(t.price)}`}
                    </span>
                  </span>
                  <Money
                    value={t.type === "buy" ? -t.amount : t.amount}
                    size="row"
                    state={t.type === "dividend" ? "income" : "booked"}
                  />
                </li>
              ))}
            </ul>
          )}
        </div>

        {!detail.closed && (
          <div className="flex items-center justify-between gap-2">
            <Button variant="outline" size="sm" onClick={() => onTrade(detail.symbol, "sell")}>
              Sell
            </Button>
            <Button variant="outline" size="sm" onClick={() => onTrade(detail.symbol, "buy")}>
              <Plus data-icon="inline-start" aria-hidden="true" />
              Buy more
            </Button>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
