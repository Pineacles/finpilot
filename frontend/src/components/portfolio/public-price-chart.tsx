"use client";

import { AreaChart, Area } from "recharts";
import { AreaGradient, CartesianGrid, ChartFrame, MoneyTooltip, XAxis, YAxis, chartTheme, chartMotion } from "@/components/fp/chart";
import { amount, dayMonth } from "@/lib/format";
import { monthShort } from "@/lib/plan";

export interface PublicPriceChartProps {
  points: { date: string; close: number }[];
  scale: { domain: [number, number]; ticks: number[] };
  stroke: string;
  name: string;
  currency: string;
  long: boolean;
}

/** The public page's price line. Loaded on demand. */
export default function PublicPriceChart({ points, scale, stroke, name, currency, long }: PublicPriceChartProps) {
  return (
    <ChartFrame
      config={{ close: { label: name, color: stroke } }}
      label={`${name} price from ${dayMonth(points[0].date)} to ${dayMonth(points[points.length - 1].date)}.`}
      rows={points}
      columns={[
        { key: "date", label: "Date", format: (v) => dayMonth(String(v)) },
        { key: "close", label: `Price (${currency})`, numeric: true, format: (v) => amount(Number(v)) },
      ]}
      chartClassName="h-[220px] aspect-auto"
    >
      <AreaChart data={points} margin={chartTheme.margin} accessibilityLayer>
        <AreaGradient id="pub-price" color={stroke} />
        <CartesianGrid {...chartTheme.grid} />
        <XAxis dataKey="date" {...chartTheme.xAxis} minTickGap={36} tickFormatter={(d: string) => (long ? monthShort(d.slice(0, 7)) : dayMonth(d))} />
        <YAxis {...chartTheme.yAxis} domain={scale.domain} ticks={scale.ticks} />
        <MoneyTooltip data={points} dataKey="close" xKey="date" currency={currency} formatLabel={(d) => dayMonth(String(d))} />
        <Area dataKey="close" type={chartTheme.line.type} stroke={stroke} strokeWidth={chartTheme.line.strokeWidth} fill="url(#pub-price)" dot={false} activeDot={{ ...chartTheme.activeDot, fill: stroke }} {...chartMotion()} />
      </AreaChart>
    </ChartFrame>
  );
}
