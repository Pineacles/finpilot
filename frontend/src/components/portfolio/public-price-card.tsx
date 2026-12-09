"use client";

import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AreaChart, Area } from "recharts";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { ChangePill } from "@/components/fp/change-pill";
import { SegmentedControl } from "@/components/fp/segmented-control";
import { AreaGradient, CartesianGrid, ChartFrame, MoneyTooltip, XAxis, YAxis, chartTheme, chartMotion, trendStroke } from "@/components/fp/chart";
import { HoldingChip } from "@/components/portfolio/holdings-list";
import { amount, dayMonth } from "@/lib/format";
import { niceScale, rangeTrend } from "@/lib/portfolio";
import { monthShort } from "@/lib/plan";
import type { ColoredPosition } from "@/lib/finance-types";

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
          <Skeleton className="h-[264px] w-full rounded-lg" />
        ) : q.isError || points.length < 2 ? (
          <div className="flex h-[264px] items-center justify-center rounded-xl bg-muted/40 px-4 text-center">
            <p className="type-meta text-muted-foreground">No price history for this range.</p>
          </div>
        ) : (
          <ChartFrame
            config={{ close: { label: position.name || position.symbol, color: stroke } }}
            label={`${position.name || position.symbol} price from ${dayMonth(points[0].date)} to ${dayMonth(points[points.length - 1].date)}.`}
            rows={points}
            columns={[
              { key: "date", label: "Date", format: (v) => dayMonth(String(v)) },
              { key: "close", label: `Price (${position.currency})`, numeric: true, format: (v) => amount(Number(v)) },
            ]}
            chartClassName="h-[220px] aspect-auto"
          >
            <AreaChart data={points} margin={chartTheme.margin} accessibilityLayer>
              <AreaGradient id="pub-price" color={stroke} />
              <CartesianGrid {...chartTheme.grid} />
              <XAxis dataKey="date" {...chartTheme.xAxis} minTickGap={36} tickFormatter={(d: string) => (long ? monthShort(d.slice(0, 7)) : dayMonth(d))} />
              <YAxis {...chartTheme.yAxis} domain={scale.domain} ticks={scale.ticks} />
              <MoneyTooltip data={points} dataKey="close" xKey="date" currency={position.currency} formatLabel={(d) => dayMonth(String(d))} />
              <Area dataKey="close" type={chartTheme.line.type} stroke={stroke} strokeWidth={chartTheme.line.strokeWidth} fill="url(#pub-price)" dot={false} activeDot={{ ...chartTheme.activeDot, fill: stroke }} {...chartMotion()} />
            </AreaChart>
          </ChartFrame>
        )}
      </CardContent>
    </Card>
  );
}
