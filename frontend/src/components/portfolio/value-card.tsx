"use client";

import { useEffect, useMemo, useState } from "react";
import { AreaChart, Area } from "recharts";
import { TrendingUp } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { CardHeading } from "@/components/fp/card-heading";
import { ChangePill } from "@/components/fp/change-pill";
import { Money } from "@/components/fp/money";
import { SegmentedControl } from "@/components/fp/segmented-control";
import {
  AreaGradient, CartesianGrid, ChartFrame, MoneyTooltip, XAxis, YAxis, ZoomControls, useZoom, chartTheme, lastPointDot, trendStroke, chartMotion,
} from "@/components/fp/chart";
import { amount, amountInt, dayMonth, pct, signed } from "@/lib/format";
import { closeLine, inRange, niceScale, rangeTrend, type ValueRange } from "@/lib/portfolio";
import { monthShort } from "@/lib/plan";
import { monthTicks } from "@/lib/dashboard";
import type { ValueTimelinePoint } from "@/lib/types";


const RANGES = [
  { value: "1M", label: "1M" },
  { value: "6M", label: "6M" },
  { value: "1Y", label: "1Y" },
  { value: "ALL", label: "All" },
] as const;


export interface ValueCardProps {
  value: number;
  currency: string;
  timeline: ValueTimelinePoint[];
  /** The history is still loading: hold the chart's space instead of saying there is none. */
  timelineLoading?: boolean;
  /** Today's change in money and as a fraction. */
  day: { amount: number; fraction: number };
  /** Total return in money and as a fraction, and what it is measured against. */
  total: { amount: number; fraction: number; basis: "deposits" | "cost" };
  today: string;
}

/** The loud figure on this page: portfolio value, one area line (green up, red down over the range), a range switch. */
export function PortfolioValueCard({ value, currency, timeline, timelineLoading = false, day, total, today }: ValueCardProps) {
  const [range, setRange] = useState<ValueRange>("1Y");

  const all = useMemo(() => {
    // the live value closes the line on today, so the line ends on the figure above it
    return inRange(closeLine(timeline, value, today), range, today);
  }, [timeline, value, range, today]);
  // The long ranges can be zoomed; a new range or a different first day starts unzoomed again.
  const zoom = useZoom(all.length);
  const { reset } = zoom;
  const firstDay = all[0]?.date;
  useEffect(() => reset(), [range, firstDay, reset]);
  const rows = useMemo(() => (zoom.enabled && (range === "1Y" || range === "ALL") ? all.slice(zoom.start, zoom.end + 1) : all), [all, zoom.enabled, zoom.start, zoom.end, range]);

  const scale = useMemo(() => niceScale(rows.map((r) => r.value)), [rows]);
  // Green when the range ends higher than it started, red when lower.
  const stroke = trendStroke(rangeTrend(rows.map((r) => r.value)));
  const longRange = range === "1Y" || range === "ALL";
  const tickDate = (d: string) => (longRange ? monthShort(d.slice(0, 7)) : dayMonth(d));
  const summary = rows.length
    ? `Portfolio value from ${dayMonth(rows[0].date)} to ${dayMonth(rows[rows.length - 1].date)}, from ${amountInt(rows[0].value)} to ${amountInt(rows[rows.length - 1].value)} ${currency}.`
    : "No portfolio history yet.";

  return (
    <Card>
      <CardHeading
        icon={TrendingUp}
        kind="invest"
        title="Portfolio value"
        action={<SegmentedControl aria-label="Value range" value={range} onValueChange={setRange} options={RANGES} size="sm" />}
      />
      <CardContent className="flex flex-col gap-3">
        <div className="flex flex-col gap-2">
          <Money value={value} size="hero" currency={currency} />
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
            <ChangePill fraction={day.fraction} suffix="today" />
            <span className="type-meta text-muted-foreground">
              {total.basis === "deposits" ? "Total return" : "Return on cost"}{" "}
              <span className={total.amount > 0 ? "font-semibold text-gain" : total.amount < 0 ? "font-semibold text-loss" : "font-semibold"}>
                {signed(total.amount)} ({pct(total.fraction)})
              </span>
            </span>
          </div>
          <span className="sr-only">Today {signed(day.amount)} {currency}</span>
        </div>
        {timelineLoading ? (
          <Skeleton className="h-[244px] w-full rounded-lg md:h-[274px]" />
        ) : rows.length < 2 ? (
          <p className="type-meta flex h-[200px] items-center justify-center text-center text-muted-foreground">
            The line appears once the portfolio has two days of history.
          </p>
        ) : (
          <ChartFrame
            config={{ value: { label: "Portfolio value", color: stroke } }}
            label={summary}
            rows={rows}
            columns={[
              { key: "date", label: "Date", format: (v) => dayMonth(String(v)) },
              { key: "value", label: `Value (${currency})`, numeric: true, format: (v) => amount(Number(v)) },
            ]}
            chartClassName="h-[200px] aspect-auto md:h-[230px]"
            onDoubleClick={zoom.reset}
          >
            <AreaChart data={rows} margin={chartTheme.margin} accessibilityLayer>
              <AreaGradient id="pf-value" color={stroke} />
              <CartesianGrid {...chartTheme.grid} />
              <XAxis dataKey="date" {...chartTheme.xAxis} tickFormatter={tickDate} minTickGap={36} ticks={longRange ? monthTicks(rows.map((r) => r.date)) : undefined} />
              <YAxis {...chartTheme.yAxis} domain={scale.domain} ticks={scale.ticks} />
              <MoneyTooltip data={rows} dataKey="value" xKey="date" formatLabel={(d) => dayMonth(String(d))} currency={currency} />
              <Area
                dataKey="value"
                type={chartTheme.line.type}
                stroke={stroke}
                strokeWidth={chartTheme.line.strokeWidth}
                fill="url(#pf-value)"
                dot={lastPointDot(rows.length - 1, stroke)}
                activeDot={{ ...chartTheme.activeDot, fill: stroke }}
                {...chartMotion()}
              />
            </AreaChart>
          </ChartFrame>
        )}
        {longRange && rows.length >= 2 && <ZoomControls zoom={zoom} count={all.length} label={(i) => dayMonth(all[i]?.date ?? "")} />}
      </CardContent>
    </Card>
  );
}
