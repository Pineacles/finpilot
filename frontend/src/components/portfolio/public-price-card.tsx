"use client";

import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { ChangePill } from "@/components/fp/change-pill";
import { SegmentedControl } from "@/components/fp/segmented-control";
import { trendStroke } from "@/components/fp/chart-utils";
import { ChartSkeleton } from "@/components/fp/lazy-chart";
import { HoldingChip } from "@/components/portfolio/holdings-list";
import { amount } from "@/lib/format";
import { niceScale, rangeTrend } from "@/lib/portfolio";
import type { ColoredPosition } from "@/lib/finance-types";

const PRICE_CHART_CLASS = "h-[220px] aspect-auto";
const PublicPriceChart = dynamic(() => import("./public-price-chart"), {
  ssr: false,
  loading: () => <ChartSkeleton chartClassName={PRICE_CHART_CLASS} />,
});

const RANGES = [
  { value: "1mo", label: "1M" },
  { value: "6mo", label: "6M" },
  { value: "1y", label: "1Y" },
  { value: "5y", label: "5Y" },
] as const;
type Range = (typeof RANGES)[number]["value"];

/** Read-only price card for the public page: the selected holding's price over a range, the line
 *  green or red by the range's direction. */
export function PublicPriceCard({
  position,
  livePrice,
  fetchChart,
}: {
  position: ColoredPosition | undefined;
  livePrice?: number;
  fetchChart: (ticker: string, range: string) => Promise<{ date: string; close: number }[]>;
}) {
  const [range, setRange] = useState<Range>("1y");
  const symbol = position?.symbol ?? null;
  const q = useQuery({
    queryKey: ["public-chart", symbol, range],
    queryFn: () => fetchChart(symbol as string, range),
    enabled: !!symbol,
    retry: 1,
  });
  const points = useMemo(() => (q.data ?? []).map((p) => ({ date: p.date.slice(0, 10), close: p.close })), [q.data]);
  const scale = useMemo(() => niceScale(points.map((p) => p.close)), [points]);
  const stroke = trendStroke(rangeTrend(points.map((p) => p.close)));
  const long = range === "1y" || range === "5y";
  const price = livePrice ?? position?.last_price ?? null;

  if (!position) return null;
  return (
    <Card className="h-full">
      <div className="flex items-center gap-3 px-(--card-spacing)">
        <HoldingChip symbol={position.symbol} tone={position.color_index} />
        <div className="flex min-w-0 flex-1 flex-col">
          <h2 className="type-card-title truncate" translate="no">{position.name || position.symbol}</h2>
          <span className="type-meta text-muted-foreground"><span className="mono">{position.symbol}</span>, {position.currency}</span>
        </div>
      </div>
      <CardContent className="flex flex-col gap-4">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <span className="type-figure-lg">{price != null ? amount(price) : "–"}</span>
          <ChangePill fraction={position.change_pct / 100} suffix="today" />
        </div>
        <SegmentedControl aria-label="Price range" value={range} onValueChange={setRange} options={RANGES} size="sm" className="w-full [&>*]:flex-1" />
        {q.isLoading ? (
          <ChartSkeleton chartClassName={PRICE_CHART_CLASS} />
        ) : q.isError || points.length < 2 ? (
          <div className="flex h-[264px] items-center justify-center rounded-xl bg-muted/40 px-4 text-center">
            <p className="type-meta text-muted-foreground">No price history for this range.</p>
          </div>
        ) : (
          <PublicPriceChart points={points} scale={scale} stroke={stroke} name={position.name || position.symbol} currency={position.currency} long={long} />
        )}
      </CardContent>
    </Card>
  );
}
